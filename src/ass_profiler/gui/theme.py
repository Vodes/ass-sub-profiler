from __future__ import annotations

import sys

import pyzed as pz
from pyzed import _core

__all__ = ["DARK", "LIGHT", "THEME", "use_system_font"]


def use_system_font() -> None:
    if sys.platform == "win32":
        # Sharper than the bundled font at small sizes. Not `App.style`, which skips bold text and the chart.
        _core.set_fonts(ui="Segoe UI")


def _derive(
    base: str,
    *,
    accent: str,
    error: str,
    warning: str,
    background: str,
    raised: str,
    control: str,
    hover: str,
    border: str,
    text: str,
    muted: str,
) -> pz.Theme:
    """Slightly blue greys, one accent for what is active, red and amber only for problems."""
    selected = pz.theme.mix(raised, accent, 0.28)
    return (
        pz.themes.get(base)
        .with_accent(accent)
        .derive(
            name=f"ASS Profiler {base}",
            background=background,
            surface=raised,
            panel=raised,
            elevated=raised,
            editor=background,
            border=border,
            border_variant=border,
            element=control,
            element_hover=hover,
            element_active=hover,
            element_selected=selected,
            ghost_hover=control,
            ghost_active=hover,
            ghost_selected=selected,
            text=text,
            text_muted=muted,
            icon=text,
            icon_muted=muted,
            on_accent="#ffffff",
            error=error,
            warning=warning,
            radius=6.0,
            radius_sm=4.0,
        )
    )


LIGHT = _derive(
    "Pyzed Light",
    accent="#2370cd",
    error="#c93636",
    warning="#d98a00",
    background="#f3f5f9",
    raised="#ffffff",
    control="#e8ecf3",
    hover="#d9e0eb",
    border="#cfd6e2",
    text="#1a1f29",
    muted="#586274",
)
# Pyzed draws thin strokes softly, so the muted text needs more contrast than usual.
DARK = _derive(
    "Pyzed Dark",
    accent="#2f7fdb",
    error="#f56a62",
    warning="#e5b04a",
    background="#171a21",
    raised="#1e222b",
    control="#2a303c",
    hover="#353d4c",
    border="#343b49",
    text="#eef1f6",
    muted="#aab3c2",
)

THEME = pz.themes.auto(LIGHT, DARK)
