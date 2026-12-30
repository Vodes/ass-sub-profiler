from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise
from typing import Any

import pyzed as pz

from ..model import Frame, ProfileResult, format_timecode

__all__ = ["METRICS", "Chart", "Metric", "columns", "nice_ticks", "time_step"]

LEFT = 64
RIGHT = 12
TOP = 10
BOTTOM = 24
LEGEND = 20

TIME_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800)


@dataclass(frozen=True)
class Split:
    """Divides the bars of a metric in two, if the bitmaps were analyzed."""

    title: str
    rest_title: str
    value: Callable[[Frame], float | None]
    rest_light: str
    rest_dark: str


@dataclass(frozen=True)
class Metric:
    title: str
    value: Callable[[Frame], float]
    format: Callable[[float, float], str]
    """Gets the value and the highest one on the axis, so that all labels have the same unit."""
    light: str
    dark: str
    split: Split | None = None


def _format_area(pixels: float, highest: float) -> str:
    return f"{pixels / 1_000_000:g} MP" if highest >= 1_000_000 else f"{pixels / 1000:g} kP"


METRICS = {
    "time": Metric("Render time", lambda frame: frame.seconds * 1000, lambda value, _: f"{value:g} ms", "#257de0", "#338ced"),
    "total": Metric(
        "Total area",
        lambda frame: frame.total_area,
        _format_area,
        "#00a383",
        "#00a888",
        Split("Visible", "Invisible", lambda frame: frame.visible_area, "#e3a3a3", "#7d3a3f"),
    ),
    "largest": Metric("Largest bitmap", lambda frame: frame.largest_area, _format_area, "#6a4ce2", "#9887ef"),
    "count": Metric(
        "Bitmaps",
        lambda frame: frame.bitmap_count,
        lambda value, _: f"{value:g}",
        "#d28e05",
        "#d28e05",
        Split("New", "Reused", lambda frame: None if frame.reused_count is None else frame.bitmap_count - frame.reused_count, "#a9c1e8", "#3b5480"),
    ),
}


@lru_cache(maxsize=16)
def columns(result: ProfileResult, metric: str, count: int) -> tuple[Frame, ...]:
    """The frame with the highest value for each of `count` columns, so that no spike gets lost."""
    value = METRICS[metric].value
    frames = result.frames
    total = len(frames)
    if total < count:
        return tuple(frames[column * total // count] for column in range(count))
    bounds = [column * total // count for column in range(count + 1)]
    return tuple(max(frames[start:end], key=value) for start, end in pairwise(bounds))


def nice_ticks(maximum: float, count: int = 5) -> list[float]:
    """Round numbers from zero up to at least the maximum."""
    if maximum <= 0:
        return [0.0, 1.0]
    raw = maximum / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(factor * magnitude for factor in (1, 2, 2.5, 5, 10) if factor * magnitude >= raw * 0.999)
    # Rounded because of labels like 0.30000000000000004.
    return [round(step * i, 10) for i in range(math.ceil(maximum / step - 1e-9) + 1)]


def time_step(duration: float, ticks: int) -> int:
    """A distance between time labels in seconds that gives round numbers."""
    return next((step for step in TIME_STEPS if duration / step <= ticks), 3600)


@dataclass(frozen=True)
class Chart:
    result: ProfileResult
    metric: str
    selected: int | None
    """Index of the marked frame."""
    on_hover: Callable[[int | None], Any]
    on_select: Callable[[int], Any]

    def view(self, theme: pz.Theme) -> Any:
        def build(width: float, height: float) -> Any:
            canvas = pz.canvas(
                self._shapes(theme, width, height),
                width=width,
                height=height,
                on_move=lambda x, _: self.on_hover(self.frame_at(x, width)),
                on_press=lambda x, _: self.on_select(self.frame_at(x, width)),
                cursor="crosshair",
            )
            return pz.mouse_area(canvas, on_exit=lambda: self.on_hover(None))

        return pz.responsive(build)

    def frame_at(self, x: float, width: float) -> int:
        position = (x - LEFT) / max(1.0, width - LEFT - RIGHT)
        return min(len(self.result.frames) - 1, max(0, int(position * len(self.result.frames))))

    def _shapes(self, theme: pz.Theme, width: float, height: float) -> list[Any]:
        plot_width = max(1, int(width - LEFT - RIGHT))
        metric = METRICS[self.metric]
        split = metric.split if self.result.settings.bitmaps else None
        top = TOP + LEGEND if split else TOP
        plot_height = max(1.0, height - top - BOTTOM)
        bottom = top + plot_height
        frames = columns(self.result, self.metric, plot_width)
        values = [metric.value(frame) for frame in frames]
        budget = self.result.budget * 1000

        highest = max(values)
        # Far away from the budget the line would only squash the graph.
        show_budget = self.metric == "time" and highest > budget / 4
        ticks = nice_ticks(max(highest, budget) if show_budget else highest)
        scale = plot_height / ticks[-1]

        shapes: list[Any] = []
        for tick in ticks:
            y = round(bottom - tick * scale) + 0.5
            shapes.append(pz.draw.line(LEFT, y, LEFT + plot_width, y, stroke=theme.border_variant))
            shapes.append(pz.draw.text(LEFT - 8, y, metric.format(tick, ticks[-1]), color=theme.text_muted, size=11, align_x="end", align_y="center"))
        shapes += self._time_labels(theme, plot_width, bottom)

        # Below the bars, the marked frame is often a spike that is just as thin.
        if self.selected is not None:
            x = LEFT + int((self.selected + 0.5) * plot_width / len(self.result.frames)) + 0.5
            shapes.append(pz.draw.line(x, top, x, bottom, stroke=theme.text_muted, dash=[2, 3]))

        normal: list[tuple[float, float, float, float]] = []
        slow: list[tuple[float, float, float, float]] = []
        for column, value in enumerate(values):
            if value > 0:
                bar = max(1.0, value * scale)
                target = slow if self.metric == "time" and value > budget else normal
                target.append((LEFT + column, bottom - bar, 1, bar))
        color = metric.dark if theme.is_dark else metric.light
        if split:
            rest_color = split.rest_dark if theme.is_dark else split.rest_light
            shapes.append(pz.draw.rects(normal, fill=rest_color))
            parts = [(LEFT + column, (split.value(frame) or 0) * scale) for column, frame in enumerate(frames)]
            shapes.append(pz.draw.rects([(x, bottom - bar, 1, bar) for x, bar in parts if bar > 0], fill=color))
            for x, title, fill in ((LEFT, split.title, color), (LEFT + 80, split.rest_title, rest_color)):
                shapes.append(pz.draw.rects([(x, TOP, 10, 10)], fill=fill))
                shapes.append(pz.draw.text(x + 15, TOP + 5, title, color=theme.text_muted, size=11, align_y="center"))
        else:
            shapes.append(pz.draw.rects(normal, fill=color))
        shapes.append(pz.draw.rects(slow, fill=theme.error))

        if show_budget:
            y = round(bottom - budget * scale) + 0.5
            shapes.append(pz.draw.line(LEFT, y, LEFT + plot_width, y, stroke=theme.error, dash=[5, 4]))
        return shapes

    def _time_labels(self, theme: pz.Theme, plot_width: int, bottom: float) -> list[Any]:
        times = [frame.time for frame in self.result.frames]
        step = time_step((times[-1] - times[0]) / 1000, ticks=max(2, plot_width // 90)) * 1000
        shapes: list[Any] = []
        for time in range(math.ceil(times[0] / step) * step, times[-1] + 1, step):
            x = LEFT + bisect_left(times, time) * plot_width / len(times)
            shapes.append(pz.draw.line(x, bottom, x, bottom + 4, stroke=theme.border))
            # Without the fraction, all steps are whole seconds.
            shapes.append(pz.draw.text(x, bottom + 7, format_timecode(time)[:-3], color=theme.text_muted, size=11, align_x="center"))
        return shapes
