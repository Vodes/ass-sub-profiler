import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from conftest import ScriptFactory, dialogue, rectangle

from ass_profiler.cli import console, expand, main, parse_fps, parse_resolution, parse_time, print_result, run
from ass_profiler.export import load_json, write_csv, write_json
from ass_profiler.model import Settings, format_timecode
from ass_profiler.profile import profile


def test_csv_has_the_assytics_format(make_script: ScriptFactory, tmp_path: Path) -> None:
    result = profile(make_script(dialogue(rectangle(100, 100))), Settings(lines=False))
    write_csv(result, tmp_path / "out.csv")
    lines = (tmp_path / "out.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0].strip('"') == str(result.path)
    assert lines[1] == "time,total_image_size,largest_image_size,image_count,time_benchmark"
    assert len(lines) == 2 + len(result.frames)
    assert re.fullmatch(r"0:00:00\.04,\d+,\d+,1,\d+\.\d{6}", lines[3])


def test_csv_with_analyzed_bitmaps(make_script: ScriptFactory, tmp_path: Path) -> None:
    result = profile(make_script(dialogue(rectangle(100, 100))), Settings(lines=False, bitmaps=True))
    write_csv(result, tmp_path / "out.csv")
    lines = (tmp_path / "out.csv").read_text(encoding="utf-8").splitlines()
    assert lines[1].endswith(",time_benchmark,visible_image_size,reused_image_count")
    assert lines[3].endswith(f",{result.frames[1].visible_area},1")


def test_json_round_trip(make_script: ScriptFactory, tmp_path: Path) -> None:
    settings = Settings(width=640, height=360, fps=Fraction(25), passes=2, slowest=3, bitmaps=True, font_dirs=(tmp_path,))
    result = profile(make_script(dialogue(r"{\fnMissing}ü")), settings)
    write_json(result, tmp_path / "out.json")
    assert load_json(tmp_path / "out.json") == result


def test_json_from_before_bitmaps_were_analyzed(make_script: ScriptFactory, tmp_path: Path) -> None:
    result = profile(make_script(dialogue(rectangle(50, 50))))
    write_json(result, tmp_path / "out.json")
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    del data["settings"]["bitmaps"]
    for frame in data["frames"]:
        del frame["visible_area"], frame["reused_count"]
    (tmp_path / "out.json").write_text(json.dumps(data), encoding="utf-8")
    assert load_json(tmp_path / "out.json") == result


def test_json_from_before_stages_were_timed(make_script: ScriptFactory, tmp_path: Path) -> None:
    write_json(profile(make_script(dialogue(rectangle(50, 50)))), tmp_path / "out.json")
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    for item in (*data["frames"], *data["lines"]):
        del item["stages"]
    (tmp_path / "out.json").write_text(json.dumps(data), encoding="utf-8")
    result = load_json(tmp_path / "out.json")
    assert result.frames[0].stages is None and result.lines[0].stages is None
    assert result.stage_shares() == {}
    print_result(result)


def test_json_rejects_other_files(tmp_path: Path) -> None:
    (tmp_path / "other.json").write_text("[]")
    with pytest.raises(ValueError, match="not a profile"):
        load_json(tmp_path / "other.json")


def test_timecode() -> None:
    assert format_timecode(3_723_456) == "1:02:03.45"


def test_parsing() -> None:
    assert parse_fps("23.976") == parse_fps("24000/1001") == Fraction(24000, 1001)
    assert parse_fps("59.94") == Fraction(60000, 1001)
    assert parse_fps("24") == 24
    assert parse_time("90.5") == parse_time("1:30.5") == parse_time("0:01:30.50") == 90_500
    assert parse_resolution("1920x1080") == (1920, 1080)
    for parse, text in ((parse_fps, "fast"), (parse_fps, "1/0"), (parse_time, "1:2:3:4"), (parse_resolution, "1080p"), (parse_resolution, "0x5")):
        with pytest.raises(ValueError):
            parse(text)


def test_cli(make_script: ScriptFactory, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = make_script(dialogue("[red]text[/red]"), name="good.ass")
    missing = tmp_path / "missing.ass"
    # One broken file must not stop the others.
    assert run([missing, good], output=tmp_path / "out", csv=True, json=True, png=True, bitmaps=True) == 1
    captured = capsys.readouterr()
    assert "missing.ass" in captured.err
    assert "[red]text[/red]" in captured.out
    assert {file.name for file in (tmp_path / "out").iterdir()} == {"good.csv", "good.json", "good.png"}
    assert run([good], fps="0") == 2


def test_wildcards(tmp_path: Path) -> None:
    for name in ("[Group] a.ass", "[Group] b.ass", "G.ass"):
        (tmp_path / name).touch()
    assert expand([tmp_path / "[Group]*.ass"]) == [tmp_path / "[Group] a.ass", tmp_path / "[Group] b.ass"]
    assert expand([tmp_path / "G.ass", tmp_path / "?.ass"]) == [tmp_path / "G.ass"]
    assert expand([tmp_path / "*.ssa"]) == [tmp_path / "*.ssa"]


def test_exports_do_not_overwrite_each_other(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run([tmp_path / "a" / "ep.ass", tmp_path / "b" / "ep.ass"], output=tmp_path / "out", csv=True) == 2
    assert "same file" in capsys.readouterr().err.replace("\n", " ")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("desktop", [True, False])
def test_no_arguments(desktop: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    launched: list[list[Path]] = []
    monkeypatch.setattr("ass_profiler.gui.app.launch", launched.append)
    monkeypatch.setattr("ass_profiler.cli.has_desktop", lambda: desktop)
    monkeypatch.setattr(sys, "argv", ["assprof"])
    with pytest.raises(SystemExit) as exit:
        main()
    assert not exit.value.code
    assert launched == ([[]] if desktop else [])
    assert ("Usage" in capsys.readouterr().out) is not desktop


def test_long_lines_leave_room_for_the_numbers(make_script: ScriptFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    result = profile(make_script(dialogue(rectangle(50, 50, r"\c&HFFFFFF&" * 50))))
    monkeypatch.setattr(console, "_width", 80)
    with console.capture() as capture:
        print_result(result)
    header, row = capture.get().split("Most expensive lines")[1].splitlines()[1:3]
    assert header.split() == ["Line", "Render", "Mostly", "At", "Layer", "Style", "Text"]
    assert re.match(r"\s*\d+  \d+\.\d\d ms  [a-z]+ \d+%\s+0:00:0\d", row)


def test_stub_is_current(tmp_path: Path) -> None:
    generated = tmp_path / "_native.pyi"
    subprocess.run([sys.executable, "-m", "nanobind.stubgen", "-q", "-m", "ass_profiler._native", "-o", str(generated)], check=True)
    committed = Path(__file__).parents[1] / "src" / "ass_profiler" / "_native.pyi"
    # ruff formats the committed one.
    assert re.sub(r"\s|,(?=\s*\))", "", generated.read_text()) == re.sub(r"\s|,(?=\s*\))", "", committed.read_text())
