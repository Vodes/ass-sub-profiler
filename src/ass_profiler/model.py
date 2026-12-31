from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from fractions import Fraction
from pathlib import Path

__all__ = [
    "DEFAULT_FPS",
    "Cancelled",
    "Frame",
    "LineCost",
    "ProfileResult",
    "Settings",
    "Stages",
    "Summary",
    "format_mostly",
    "format_shares",
    "format_timecode",
]

DEFAULT_FPS = Fraction(24000, 1001)


class Cancelled(Exception):
    """Raised when a running profile was cancelled."""


@dataclass(frozen=True, slots=True)
class Settings:
    width: int | None = None
    """Taken from the script if not given, same for the height."""
    height: int | None = None
    fps: Fraction = DEFAULT_FPS
    start: int = 0
    """In milliseconds."""
    end: int | None = None
    """In milliseconds, defaults to the end of the last line."""
    passes: int = 1
    """With more than one, the median of every frame is used."""
    slowest: int = 10
    """How many of the slowest frames to list and to measure single lines in."""
    lines: bool = True
    bitmaps: bool = False
    """Look for invisible pixels and reused bitmaps, which needs another pass."""
    font_dirs: tuple[Path, ...] = ()
    system_fonts: bool = True

    def __post_init__(self) -> None:
        if (self.width is None) != (self.height is None):
            raise ValueError("width and height have to be given together")
        if self.width is not None and self.height is not None and (self.width <= 0 or self.height <= 0):
            raise ValueError("the resolution has to be positive")
        if self.fps <= 0:
            raise ValueError("the frame rate has to be positive")
        if self.passes < 1:
            raise ValueError("at least one pass is needed")
        if self.slowest < 0:
            raise ValueError("the number of slowest frames can't be negative")
        if self.start < 0 or (self.end is not None and self.end <= self.start):
            raise ValueError("the end has to be after the start")


@dataclass(frozen=True, slots=True)
class Stages:
    """Seconds spent in the expensive parts of libass."""

    shaping: float
    glyphs: float
    """Loading the outlines of glyphs and parsing drawings."""
    border: float
    rasterizing: float
    blur: float

    def shares(self, seconds: float) -> dict[str, float]:
        """Fractions of the given render time, largest first. Whatever is not part of a stage is "other"."""
        times = {stage.name: getattr(self, stage.name) for stage in fields(self)}
        times["other"] = max(0.0, seconds - sum(times.values()))
        total = sum(times.values()) or 1.0
        return {name: time / total for name, time in sorted(times.items(), key=lambda item: item[1], reverse=True)}


@dataclass(frozen=True, slots=True)
class Frame:
    time: int
    """In milliseconds."""
    seconds: float
    total_area: int
    """Pixels of all bitmaps, which is also their size in bytes."""
    largest_area: int
    bitmap_count: int
    visible_area: int | None = None
    """Pixels that are not fully transparent. Only known if bitmaps were analyzed, same for the reused ones."""
    reused_count: int | None = None
    """Bitmaps that were already part of the previous frame."""
    stages: Stages | None = None
    """Unknown in profiles saved by older versions, same for lines."""


@dataclass(frozen=True, slots=True)
class LineCost:
    """An estimate of what a line costs, from rendering the lines of a frame one by one."""

    line_number: int | None
    """In the script file, starting at 1."""
    start: int
    end: int
    layer: int
    style: str
    text: str
    seconds: float
    """The highest render time in any of the measured frames."""
    time: int
    """The frame in which that happened."""
    total_area: int
    """Bitmap area in that frame."""
    stages: Stages | None = None


@dataclass(frozen=True, slots=True)
class Summary:
    median: float
    p95: float
    p99: float
    maximum: float
    budget: float
    """How long a frame is on screen."""
    over_budget: int
    max_total_area: int
    max_largest_area: int
    max_bitmap_count: int


@dataclass(frozen=True, slots=True)
class ProfileResult:
    path: Path
    settings: Settings
    width: int
    height: int
    libass_version: str
    simd: tuple[str, ...]
    frames: tuple[Frame, ...]
    lines: tuple[LineCost, ...] = ()
    """Most expensive first."""
    missing_fonts: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default=())
    """Everything else libass complained about."""

    @property
    def budget(self) -> float:
        return float(1 / self.settings.fps)

    def slowest_frames(self) -> list[Frame]:
        return sorted(self.frames, key=lambda frame: frame.seconds, reverse=True)[: self.settings.slowest]

    def stage_shares(self) -> dict[str, float]:
        """Of the render time of all frames, empty if unknown."""
        known = [(frame.seconds, frame.stages) for frame in self.frames if frame.stages]
        if not known:
            return {}
        total = Stages(*(sum(getattr(stages, stage.name) for _, stages in known) for stage in fields(Stages)))
        return total.shares(sum(seconds for seconds, _ in known))

    def summary(self) -> Summary:
        times = sorted(frame.seconds for frame in self.frames)
        budget = self.budget
        return Summary(
            median=_percentile(times, 50),
            p95=_percentile(times, 95),
            p99=_percentile(times, 99),
            maximum=times[-1] if times else 0.0,
            budget=budget,
            over_budget=sum(time > budget for time in times),
            max_total_area=max((frame.total_area for frame in self.frames), default=0),
            max_largest_area=max((frame.largest_area for frame in self.frames), default=0),
            max_bitmap_count=max((frame.bitmap_count for frame in self.frames), default=0),
        )


def _percentile(ordered: Sequence[float], percent: int) -> float:
    if not ordered:
        return 0.0
    return ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)]


def format_shares(shares: dict[str, float]) -> str:
    return ", ".join(f"{name} {share:.0%}" for name, share in shares.items() if share >= 0.005)


def format_mostly(item: Frame | LineCost) -> str:
    """The most expensive stage."""
    if item.stages is None:
        return "?"
    name, share = next(iter(item.stages.shares(item.seconds).items()))
    return format_shares({name: share})


def format_timecode(milliseconds: int) -> str:
    """The format used in ASS files, e.g. 0:01:23.45."""
    centiseconds = milliseconds // 10
    seconds, centiseconds = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{centiseconds:02}"
