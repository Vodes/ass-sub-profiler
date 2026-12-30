from __future__ import annotations

from pathlib import Path
from typing import Any

import pyzed as pz
from pyzed import _core, ui

from ..model import ProfileResult
from .chart import METRICS, Chart
from .theme import LIGHT, use_system_font

__all__ = ["write_png"]


class Report(pz.App):
    theme = LIGHT

    def __init__(self, result: ProfileResult) -> None:
        super().__init__()
        self.result = result

    def view(self) -> Any:
        theme = pz.theme.current()
        parts = [ui.label(self.result.path.name, size="lg")]
        for key, metric in METRICS.items():
            chart = Chart(self.result, key, None, lambda _: None, lambda _: None)
            parts.append(ui.label(metric.title))
            parts.append(pz.container(chart.view(theme), width="fill", height="fill"))
        return pz.container(pz.column(parts, spacing=8, width="fill", height="fill"), padding=16, width="fill", height="fill", bg=theme.elevated)


def write_png(result: ProfileResult, path: Path) -> None:
    """Draws all metrics below each other, does not need a display."""
    use_system_font()
    # Always the CPU, so that the result does not depend on graphics drivers. `App.screenshot` can't choose.
    # The bars are one unit wide and get blurry if the scale is not a whole number.
    _core.screenshot(Report(result), str(path), size=(1120, 800), scale=2, renderer="cpu")
