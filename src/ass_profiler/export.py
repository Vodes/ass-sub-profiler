from __future__ import annotations

import csv
import json
from fractions import Fraction
from pathlib import Path
from typing import Any

from .model import Frame, LineCost, ProfileResult, Settings, Stages, format_timecode

__all__ = ["load_json", "write_csv", "write_json"]

JSON_FORMAT = 1


def write_csv(result: ProfileResult, path: Path) -> None:
    """Writes the same format as assytics, so its graph script can read it.

    Analyzed bitmaps add two more columns at the end.
    """
    analyzed = result.settings.bitmaps
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow([result.path])
        header = ["time", "total_image_size", "largest_image_size", "image_count", "time_benchmark"]
        writer.writerow([*header, "visible_image_size", "reused_image_count"] if analyzed else header)
        for frame in result.frames:
            row = [format_timecode(frame.time), frame.total_area, frame.largest_area, frame.bitmap_count, f"{frame.seconds:.6f}"]
            writer.writerow([*row, frame.visible_area, frame.reused_count] if analyzed else row)


def write_json(result: ProfileResult, path: Path) -> None:
    settings = result.settings
    data = {
        "format": JSON_FORMAT,
        "script": str(result.path),
        "resolution": [result.width, result.height],
        "libass": result.libass_version,
        "simd": result.simd,
        "settings": {
            **_to_dict(settings),
            "fps": str(settings.fps),
            "font_dirs": [str(directory) for directory in settings.font_dirs],
        },
        "missing_fonts": result.missing_fonts,
        "warnings": result.warnings,
        "lines": [_to_dict(line) for line in result.lines],
        "frames": [_to_dict(frame) for frame in result.frames],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def load_json(path: Path) -> ProfileResult:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != JSON_FORMAT:
        raise ValueError(f"{path.name} is not a profile this version can read")
    settings: dict[str, Any] = data["settings"]
    settings["fps"] = Fraction(settings["fps"])
    settings["font_dirs"] = tuple(Path(directory) for directory in settings["font_dirs"])
    return ProfileResult(
        path=Path(data["script"]),
        settings=Settings(**settings),
        width=data["resolution"][0],
        height=data["resolution"][1],
        libass_version=data["libass"],
        simd=tuple(data["simd"]),
        frames=tuple(Frame(**_load_stages(frame)) for frame in data["frames"]),
        lines=tuple(LineCost(**_load_stages(line)) for line in data["lines"]),
        missing_fonts=tuple(data["missing_fonts"]),
        warnings=tuple(data["warnings"]),
    )


def _load_stages(item: dict[str, Any]) -> dict[str, Any]:
    stages = item.get("stages")
    return {**item, "stages": Stages(**stages) if stages else None}


def _to_dict(item: Frame | LineCost | Settings | Stages) -> dict[str, Any]:
    # dataclasses.asdict copies recursively, which is slow for this many frames.
    values = {name: getattr(item, name) for name in item.__slots__}
    if isinstance(item, Frame | LineCost) and item.stages:
        values["stages"] = _to_dict(item.stages)
    return values
