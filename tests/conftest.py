from collections.abc import Callable
from pathlib import Path

import pytest

HEADER = r"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Sans,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

type ScriptFactory = Callable[..., Path]


def dialogue(text: str, start: str = "0:00:00.00", end: str = "0:00:01.00", layer: int = 0) -> str:
    return f"Dialogue: {layer},{start},{end},Default,,0,0,0,,{text}\n"


def rectangle(width: int, height: int, tags: str = "") -> str:
    # Drawings don't depend on which fonts are installed.
    return rf"{{\pos(0,0){tags}\p1}}m 0 0 l {width} 0 {width} {height} 0 {height}"


@pytest.fixture
def make_script(tmp_path: Path) -> ScriptFactory:
    def make(*lines: str, name: str = "script.ass") -> Path:
        path = tmp_path / name
        path.write_text(HEADER + "".join(lines), encoding="utf-8")
        return path

    return make
