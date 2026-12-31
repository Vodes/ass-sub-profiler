from __future__ import annotations

import codecs
import re
from collections.abc import Callable, Iterable
from fractions import Fraction
from pathlib import Path
from statistics import median

from . import _native
from .model import Cancelled, Frame, LineCost, ProfileResult, Settings, Stages

__all__ = ["frame_times", "profile"]

FONT_SUFFIXES = {".ttf", ".otf", ".ttc", ".otc"}
# Small enough to react quickly when cancelled, even if every frame is slow.
BATCH_SIZE = 8

MISSING_FONT = re.compile(r"fontselect: Using default font(?: family)?: \((?P<name>.*), -?\d+, -?\d+\) -> ")


def profile(
    path: Path,
    settings: Settings | None = None,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ProfileResult:
    """Renders every frame of a script and measures how long that takes.

    `progress` is called with the number of finished and total frames.
    Raises `Cancelled` soon after `cancelled` starts to return true.
    """
    settings = settings or Settings()
    script = read_script(path)
    profiler = _native.Profiler(
        script,
        load_fonts(font_dirs(path, settings)),
        width=settings.width or 0,
        height=settings.height or 0,
        system_fonts=settings.system_fonts,
    )

    end = profiler.duration if settings.end is None else min(settings.end, profiler.duration)
    times = frame_times(settings.fps, settings.start, end)
    if not times:
        raise ValueError("there are no lines in the given time range" if profiler.event_count else "the script has no lines")

    def check_cancelled() -> None:
        if cancelled and cancelled():
            raise Cancelled

    total = (settings.passes + settings.bitmaps) * len(times)

    def run_pass[T](render: Callable[[list[int]], list[T]], index: int) -> list[T]:
        if index:
            profiler.reset()
        stats: list[T] = []
        for offset in range(0, len(times), BATCH_SIZE):
            check_cancelled()
            stats += render(times[offset : offset + BATCH_SIZE])
            if progress:
                progress(index * len(times) + len(stats), total)
        return stats

    passes = [run_pass(profiler.render_batch, index) for index in range(settings.passes)]
    bitmaps = run_pass(profiler.analyze_batch, settings.passes) if settings.bitmaps else None

    # Only the time differs between passes, the bitmaps are always the same.
    seconds = [median(run[i].seconds for run in passes) for i in range(len(times))]
    frames = tuple(
        Frame(
            time=time,
            seconds=seconds[i],
            total_area=stat.total_area,
            largest_area=stat.largest_area,
            bitmap_count=stat.bitmap_count,
            visible_area=bitmaps[i].visible_area if bitmaps else None,
            reused_count=bitmaps[i].reused_count if bitmaps else None,
            # From a single pass, since medians of the stages would not add up.
            stages=to_stages(min((run[i] for run in passes), key=lambda run: abs(run.seconds - seconds[i]))),
        )
        for i, (time, stat) in enumerate(zip(times, passes[0], strict=True))
    )

    lines: tuple[LineCost, ...] = ()
    if settings.lines and settings.slowest:
        slowest = sorted(range(len(frames)), key=lambda i: frames[i].seconds, reverse=True)[: settings.slowest]
        lines = measure_lines(profiler, [(times[i - 1] if i else -1, times[i]) for i in slowest], line_numbers(script), check_cancelled)

    missing_fonts, warnings = split_messages(profiler.messages())
    return ProfileResult(
        path=path,
        settings=settings,
        width=profiler.width,
        height=profiler.height,
        libass_version=_native.libass_version(),
        simd=tuple(_native.simd()),
        frames=frames,
        lines=lines,
        missing_fonts=missing_fonts,
        warnings=warnings,
    )


def frame_times(fps: Fraction, start: int, end: int) -> list[int]:
    """Timestamps in milliseconds of all frames in the range.

    Always calculated from the frame number: adding up a rounded frame duration
    drifts away from the video by several seconds per episode.
    """
    first = -(-start * fps.numerator // (1000 * fps.denominator))
    times: list[int] = []
    number = first
    while (time := number * 1000 * fps.denominator // fps.numerator) < end:
        times.append(time)
        number += 1
    return times


def measure_lines(
    profiler: _native.Profiler,
    frames: Iterable[tuple[int, int]],
    numbers: list[int],
    check_cancelled: Callable[[], None],
) -> tuple[LineCost, ...]:
    """Times the single lines of the given (previous, current) frames.

    The costs of a frame add up to roughly its render time. If lines share a
    bitmap, like the strips of a gradient, the first one gets all of its cost.
    """
    worst: dict[int, tuple[int, _native.FrameStats]] = {}
    for previous, time in frames:
        check_cancelled()
        for index, stats in profiler.render_lines(previous, time):
            if index not in worst or stats.seconds > worst[index][1].seconds:
                worst[index] = (time, stats)

    # libass may skip broken lines, then it is unknown which ones are left.
    known = len(numbers) == profiler.event_count
    costs: list[LineCost] = []
    for index, (time, stats) in worst.items():
        event = profiler.event(index)
        costs.append(
            LineCost(
                line_number=numbers[index] if known else None,
                start=event.start,
                end=event.start + event.duration,
                layer=event.layer,
                style=event.style,
                text=event.text,
                seconds=stats.seconds,
                time=time,
                total_area=stats.total_area,
                stages=to_stages(stats),
            )
        )
    return tuple(sorted(costs, key=lambda cost: cost.seconds, reverse=True))


def to_stages(stats: _native.FrameStats) -> Stages:
    stages = stats.stages
    return Stages(
        shaping=stages.shaping,
        glyphs=stages.glyphs,
        border=stages.border,
        rasterizing=stages.rasterizing,
        blur=stages.blur,
    )


def read_script(path: Path) -> bytes:
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16").encode()
    return data


def line_numbers(script: bytes) -> list[int]:
    """Where in the file the dialogue lines are."""
    return [number for number, line in enumerate(script.splitlines(), start=1) if line.lstrip().startswith(b"Dialogue:")]


def font_dirs(path: Path, settings: Settings) -> list[Path]:
    """The given directories and the `fonts` directory next to the script."""
    for directory in settings.font_dirs:
        if not directory.is_dir():
            raise NotADirectoryError(f"font directory not found: {directory}")
    directories = [*settings.font_dirs, path.parent / "fonts"]
    return [directory for directory in dict.fromkeys(directories) if directory.is_dir()]


def load_fonts(directories: Iterable[Path]) -> list[tuple[str, bytes]]:
    return [
        (file.name, file.read_bytes())
        for directory in directories
        for file in sorted(directory.iterdir())
        if file.is_file() and file.suffix.lower() in FONT_SUFFIXES
    ]


def split_messages(messages: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Separates the names of missing fonts from all other warnings."""
    fonts: dict[str, None] = {}
    warnings: list[str] = []
    for message in messages:
        if match := MISSING_FONT.match(message):
            fonts[match["name"]] = None
        else:
            warnings.append(message)
    return tuple(fonts), tuple(warnings)
