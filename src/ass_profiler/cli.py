from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Iterable
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from cyclopts import App, Group, Parameter
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn, TimeRemainingColumn
from rich.table import Table

from .export import write_csv, write_json
from .model import DEFAULT_FPS, ProfileResult, Settings, format_mostly, format_shares, format_timecode
from .profile import profile

__all__ = ["app", "main"]

app = App(
    name="assprof",
    version=lambda: version("ass-sub-profiler"),
    help="Profiles how expensive ASS subtitles are to render with libass. Opens the graphical interface on a desktop if run without arguments.",
)
console = Console()
errors = Console(stderr=True)

RENDERING = Group("Rendering")
OUTPUT = Group("Output")


def parse_fps(text: str) -> Fraction:
    try:
        fps = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"invalid frame rate: {text}") from None
    # 23.976 and similar are only shorthands for the NTSC rates.
    for base in (24, 30, 48, 60, 120):
        ntsc = Fraction(base * 1000, 1001)
        if abs(fps - ntsc) < Fraction(1, 200):
            return ntsc
    return fps


def parse_time(text: str) -> int:
    """Milliseconds from seconds or [h:]mm:ss[.fraction]."""
    if not re.fullmatch(r"(?:(?:\d+:)?\d{1,2}:)?\d+(?:\.\d+)?", text):
        raise ValueError(f"invalid time: {text}")
    seconds = Fraction(0)
    for part in text.split(":"):
        seconds = seconds * 60 + Fraction(part)
    return round(seconds * 1000)


def parse_resolution(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)x(\d+)", text.lower())
    if not match or "0" in (match[1], match[2]):
        raise ValueError(f"invalid resolution, expected something like 1920x1080: {text}")
    return int(match[1]), int(match[2])


def expand(files: Iterable[Path]) -> list[Path]:
    """Expands wildcards, which shells on Windows leave to the program."""
    expanded: list[Path] = []
    for file in files:
        matches: list[Path] = []
        if any(character in file.name for character in "*?") and not file.exists():
            # Names like "[Group] Episode.ass" are common, so brackets are not special.
            matches = sorted(file.parent.glob(file.name.replace("[", "[[]")))
        expanded += matches or [file]
    return list(dict.fromkeys(expanded))


@app.default
def run(
    files: Annotated[list[Path], Parameter(help="ASS files to profile, one after another.", negative=())],
    /,
    *,
    resolution: Annotated[
        str | None, Parameter(name=["--resolution", "-r"], group=RENDERING, help="Like 1920x1080, defaults to PlayRes of the script.")
    ] = None,
    fps: Annotated[str, Parameter(group=RENDERING, help="Frame rate as a number or fraction.")] = str(DEFAULT_FPS),
    font_dir: Annotated[
        list[Path] | None,
        Parameter(group=RENDERING, negative=(), help="Additional font directory. A 'fonts' directory next to the script is always used."),
    ] = None,
    system_fonts: Annotated[bool, Parameter(group=RENDERING, help="Also use fonts installed on the system.")] = True,
    start: Annotated[str, Parameter(group=RENDERING, help="Where to start, in seconds or as h:mm:ss.")] = "0",
    end: Annotated[str | None, Parameter(group=RENDERING, help="Where to stop.")] = None,
    passes: Annotated[int, Parameter(group=RENDERING, help="Render everything this often and use the median times.")] = 1,
    bitmaps: Annotated[
        bool, Parameter(negative=(), group=RENDERING, help="Also count visible pixels and reused bitmaps, which takes another pass.")
    ] = False,
    slowest: Annotated[int, Parameter(group=OUTPUT, help="How many frames and lines to list.")] = 10,
    lines: Annotated[bool, Parameter(group=OUTPUT, help="Measure single lines in the slowest frames.")] = True,
    output: Annotated[Path | None, Parameter(name=["--output", "-o"], group=OUTPUT, help="Directory for exported files.")] = None,
    csv: Annotated[bool, Parameter(negative=(), group=OUTPUT, help="Export all frames as CSV, in the format of assytics.")] = False,
    json: Annotated[bool, Parameter(negative=(), group=OUTPUT, help="Export everything as JSON.")] = False,
    png: Annotated[bool, Parameter(negative=(), group=OUTPUT, help="Export a graph as PNG.")] = False,
) -> int:
    """Render every frame of the given files and list what is slow."""
    try:
        width, height = parse_resolution(resolution) if resolution else (None, None)
        settings = Settings(
            width=width,
            height=height,
            fps=parse_fps(fps),
            start=parse_time(start),
            end=parse_time(end) if end else None,
            passes=passes,
            slowest=slowest,
            lines=lines,
            bitmaps=bitmaps,
            font_dirs=tuple(font_dir or ()),
            system_fonts=system_fonts,
        )
    except ValueError as error:
        errors.print(f"[red]{escape(str(error))}[/]")
        return 2

    files = expand(files)
    writers: dict[str, Callable[[ProfileResult, Path], None]] = {}
    if csv:
        writers[".csv"] = write_csv
    if json:
        writers[".json"] = write_json
    if png:
        # Everything else has to work where the libraries for windows are missing.
        from .gui.report import write_png

        writers[".png"] = write_png
    if writers:
        names: dict[str, Path] = {}
        for file in files:
            other = names.setdefault(os.path.normcase(file.stem), file)
            if other != file:
                errors.print(f"[red]{escape(str(other))} and {escape(str(file))} would be exported to the same file[/]", highlight=False)
                return 2

    failed = False
    for file in files:
        try:
            result = run_with_progress(file, settings)
            print_result(result)
            for suffix, write in writers.items():
                directory = output or Path()
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / f"{file.stem}{suffix}"
                write(result, target)
                console.print(f"Wrote {escape(str(target))}", highlight=False)
        except (OSError, ValueError, RuntimeError) as error:
            errors.print(f"[red]{escape(file.name)}: {escape(str(error))}[/]", highlight=False)
            failed = True
    return int(failed)


@app.command
def gui(files: Annotated[list[Path] | None, Parameter(help="ASS files to open.", negative=())] = None, /) -> None:
    """Open the graphical interface."""
    from .gui.app import launch

    launch(expand(files or []))


def has_desktop() -> bool:
    if sys.platform in ("win32", "darwin"):
        return "SSH_CONNECTION" not in os.environ
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run_with_progress(file: Path, settings: Settings) -> ProfileResult:
    columns = (TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(), TimeRemainingColumn())
    with Progress(*columns, console=errors, transient=True) as bar:
        task = bar.add_task(escape(file.name))
        return profile(file, settings, progress=lambda done, total: bar.update(task, completed=done, total=total))


def print_result(result: ProfileResult) -> None:
    summary = result.summary()
    count = len(result.frames)

    console.print(f"[bold]{escape(result.path.name)}[/]", highlight=False)
    simd = " ".join(result.simd) or "no SIMD"
    details = f"{result.width}x{result.height}, {float(result.settings.fps):.3f} fps, {count} frames, libass {result.libass_version} ({simd})"
    console.print(f"[dim]{details}[/]\n", highlight=False)

    overview = Table(box=None, show_header=False, pad_edge=False)
    overview.add_column(style="dim")
    overview.add_column(justify="right")
    for name, value in (("Median", summary.median), ("95%", summary.p95), ("99%", summary.p99), ("Maximum", summary.maximum)):
        overview.add_row(name, format_ms(value, result.budget))
    overview.add_row(f"Over {summary.budget * 1000:.1f} ms", f"{summary.over_budget} ({summary.over_budget / count:.1%})")
    overview.add_row("Largest total area", format_area(summary.max_total_area))
    overview.add_row("Largest bitmap", format_area(summary.max_largest_area))
    overview.add_row("Most bitmaps", str(summary.max_bitmap_count))
    console.print(overview)
    if shares := result.stage_shares():
        console.print(f"\n[dim]Time spent on[/] {format_shares(shares)}", highlight=False)

    if frames := result.slowest_frames():
        table = Table(title="Slowest frames", title_justify="left", box=None, pad_edge=False)
        analyzed = result.settings.bitmaps
        for column in ("Time", "Render", "Mostly", "Total area", "Largest", "Bitmaps", *(("Visible", "Reused") if analyzed else ())):
            table.add_column(column, justify="left" if column in ("Time", "Mostly") else "right")
        for frame in frames:
            details = (format_area(frame.visible_area or 0), str(frame.reused_count)) if analyzed else ()
            table.add_row(
                format_timecode(frame.time),
                format_ms(frame.seconds, result.budget),
                format_mostly(frame),
                format_area(frame.total_area),
                format_area(frame.largest_area),
                str(frame.bitmap_count),
                *details,
            )
        console.print()
        console.print(table)

    if result.lines:
        table = Table(title="Most expensive lines in these frames (estimated)", title_justify="left", box=None, pad_edge=False, expand=True)
        table.add_column("Line", justify="right")
        table.add_column("Render", justify="right")
        table.add_column("Mostly", no_wrap=True)
        table.add_column("At")
        table.add_column("Layer", justify="right")
        table.add_column("Style", no_wrap=True, max_width=20)
        # Only gets what is left, otherwise long lines push the other columns out.
        table.add_column("Text", no_wrap=True, overflow="ellipsis", ratio=1)
        for line in result.lines[: result.settings.slowest]:
            table.add_row(
                str(line.line_number or "?"),
                format_ms(line.seconds, result.budget),
                format_mostly(line),
                format_timecode(line.time),
                str(line.layer),
                escape(line.style),
                escape(line.text),
            )
        console.print()
        console.print(table)

    if result.missing_fonts:
        console.print(f"\n[yellow]Missing fonts:[/] {escape(', '.join(result.missing_fonts))}", highlight=False)
    if result.warnings:
        console.print("\n[yellow]libass warnings:[/]")
        for warning in result.warnings[:10]:
            console.print(f"  {escape(warning)}", highlight=False)
        if len(result.warnings) > 10:
            console.print(f"  and {len(result.warnings) - 10} more", highlight=False)
    console.print()


def format_ms(seconds: float, budget: float) -> str:
    text = f"{seconds * 1000:.2f} ms"
    return f"[red]{text}[/]" if seconds > budget else text


def format_area(pixels: int) -> str:
    return f"{pixels / 1_000_000:.2f} MP"


def main() -> None:
    # Script text can contain anything, which legacy Windows code pages can't print.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    arguments = sys.argv[1:] or ["gui" if has_desktop() else "--help"]
    sys.exit(app(arguments))
