from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

__all__ = ["DEFAULT_FPS", "Cancelled", "Frame", "LineCost", "ProfileResult", "Settings", "Summary", "format_timecode"]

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


def format_timecode(milliseconds: int) -> str:
    """The format used in ASS files, e.g. 0:01:23.45."""
    centiseconds = milliseconds // 10
    seconds, centiseconds = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{centiseconds:02}"
