from fractions import Fraction
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import ScriptFactory, dialogue, rectangle

from ass_profiler import _native
from ass_profiler.model import Cancelled, Settings
from ass_profiler.profile import frame_times, profile

NTSC = Fraction(24000, 1001)


def test_frame_times_do_not_drift() -> None:
    hour = 60 * 60 * 1000
    times = frame_times(NTSC, 0, hour)
    assert len(times) == 86314
    # Adding up int(1000 / fps) would be 61 seconds off by now.
    assert times[-1] == 86313 * 1001 // 24
    assert {b - a for a, b in pairwise(times)} == {41, 42}


def test_frame_times_in_range() -> None:
    everything = frame_times(NTSC, 0, 10_000)
    assert frame_times(NTSC, 2_000, 5_000) == [time for time in everything if 2_000 <= time < 5_000]
    assert frame_times(Fraction(25), 40, 120) == [40, 80]


def test_measures_area(make_script: ScriptFactory) -> None:
    result = profile(make_script(dialogue(rectangle(200, 100))), Settings(lines=False))
    assert (result.width, result.height) == (1280, 720)
    assert len(result.frames) == 24
    frame = result.frames[0]
    assert frame.bitmap_count == 1
    assert frame.seconds > 0
    # libass may pad bitmaps a little.
    assert 200 * 100 <= frame.total_area < 200 * 100 * 1.4


def test_clipped_bitmaps_do_not_count_their_stride(make_script: ScriptFactory) -> None:
    # A common way to build gradients: the same shape cut into thin strips.
    strips = [dialogue(rectangle(1000, 100, rf"\clip({x},0,{x + 10},100)")) for x in range(0, 1000, 10)]
    frame = profile(make_script(*strips), Settings(lines=False)).frames[0]
    assert frame.bitmap_count == 100
    assert frame.total_area == 1000 * 100
    assert frame.largest_area == 10 * 100


def test_resolution_scales_bitmaps(make_script: ScriptFactory) -> None:
    script = make_script(dialogue(rectangle(400, 200)))
    small = profile(script, Settings(lines=False))
    large = profile(script, Settings(width=2560, height=1440, lines=False))
    assert (large.width, large.height) == (2560, 1440)
    assert large.frames[0].total_area == pytest.approx(small.frames[0].total_area * 4, rel=0.15)


def test_expensive_line_is_ranked_first(make_script: ScriptFactory) -> None:
    script = make_script(
        dialogue(rectangle(20, 20)),
        dialogue(rectangle(900, 600, r"\bord20\blur30\t(\frz90)")),
        dialogue(rectangle(30, 30)),
    )
    lines = profile(script, Settings(slowest=5)).lines
    assert len(lines) == 3
    assert lines[0].line_number == len(script.read_text().splitlines()) - 1
    assert r"\blur30" in lines[0].text
    assert lines[0].seconds > 5 * lines[1].seconds


def test_line_measurement_leaves_the_track_intact(make_script: ScriptFactory) -> None:
    script = make_script(*(dialogue(rectangle(50, 50)) for _ in range(3)))
    profiler = _native.Profiler(script.read_bytes(), [])
    before = profiler.render_batch([0])[0].bitmap_count
    assert [(index, stats.bitmap_count) for index, stats in profiler.render_lines(-1, 0)] == [(0, 1), (1, 1), (2, 1)]
    assert profiler.event_count == 3
    assert profiler.render_batch([0])[0].bitmap_count == before == 3
    with pytest.raises(IndexError):
        profiler.event(3)


def test_shared_bitmaps_only_count_once(make_script: ScriptFactory) -> None:
    # Every strip needs the same blurred shape, which libass only renders once.
    strips = [dialogue(rectangle(1000, 600, rf"\blur20\clip({x},0,{x + 10},600)")) for x in range(0, 1000, 10)]
    result = profile(make_script(*strips), Settings(slowest=1))
    costs = [line.seconds for line in result.lines]
    assert len(costs) == 100
    assert costs[0] > 10 * costs[1]
    assert sum(costs) < 3 * result.frames[0].seconds


def test_stages(make_script: ScriptFactory) -> None:
    def shares(tags: str) -> dict[str, float]:
        result = profile(make_script(dialogue(rectangle(900, 600, tags))), Settings(passes=3))
        for item in (*result.frames, *result.lines):
            assert item.stages
            assert sum(item.stages.shares(item.seconds).values()) == pytest.approx(1)
        return result.stage_shares()

    blurred = shares(r"\blur30\t(\frz90)")
    assert next(iter(blurred)) == "blur"
    assert blurred["rasterizing"] > 0
    assert blurred["border"] == 0
    # Outlines are cached, so the border has to change.
    assert shares(r"\bord1\t(\bord50)")["border"] > 0


def test_stages_are_empty_when_everything_is_cached(make_script: ScriptFactory) -> None:
    frames = profile(make_script(dialogue(rectangle(900, 600, r"\blur30"))), Settings(lines=False)).frames
    assert frames[0].stages and frames[0].stages.blur > 0
    assert frames[1].stages and frames[1].stages.blur == frames[1].stages.rasterizing == 0


def test_visible_area(make_script: ScriptFactory) -> None:
    # Two small squares in opposite corners of one large bitmap.
    corners = r"{\pos(0,0)\p1}m 0 0 l 100 0 100 100 0 100 m 900 500 l 1000 500 1000 600 900 600"
    result = profile(make_script(dialogue(corners)), Settings(lines=False, bitmaps=True))
    for frame in result.frames:
        assert frame.total_area >= 1000 * 600
        # Antialiasing can add a faint edge.
        assert frame.visible_area is not None
        assert 2 * 100 * 100 <= frame.visible_area <= 2 * 102 * 102


def test_reused_bitmaps(make_script: ScriptFactory) -> None:
    script = make_script(
        dialogue(rectangle(50, 50)),
        dialogue(rectangle(200, 100, r"\t(\frz90)")),
        dialogue(rectangle(80, 80), start="0:00:00.50"),
    )
    frames = profile(script, Settings(lines=False, bitmaps=True)).frames
    appears = next(i for i, frame in enumerate(frames) if frame.bitmap_count == 3)
    # Only the rotating one is new in every frame.
    assert [frame.reused_count for frame in frames] == [0] + [1] * appears + [2] * (len(frames) - appears - 1)


def test_bitmaps_are_only_analyzed_on_request(make_script: ScriptFactory) -> None:
    script = make_script(dialogue(rectangle(50, 50)))
    seen: list[tuple[int, int]] = []
    frame = profile(script, Settings(lines=False)).frames[0]
    assert frame.visible_area is None and frame.reused_count is None
    profile(script, Settings(passes=2, bitmaps=True), progress=lambda done, total: seen.append((done, total)))
    assert seen[-1] == (72, 72)


def test_passes_and_progress(make_script: ScriptFactory) -> None:
    seen: list[tuple[int, int]] = []
    result = profile(
        make_script(dialogue("test")),
        Settings(passes=3, lines=False),
        progress=lambda done, total: seen.append((done, total)),
    )
    assert len(result.frames) == 24
    assert seen[-1] == (72, 72)
    assert seen == sorted(seen)


def test_cancel(make_script: ScriptFactory) -> None:
    calls = 0

    def cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls > 2

    with pytest.raises(Cancelled):
        profile(make_script(dialogue("test", end="0:10:00.00")), cancelled=cancelled)
    assert calls == 3


def test_missing_font_is_reported(make_script: ScriptFactory) -> None:
    result = profile(make_script(dialogue(r"{\fnDoes Not Exist}test")))
    assert "Does Not Exist" in result.missing_fonts


def test_unicode_paths_and_text(make_script: ScriptFactory) -> None:
    result = profile(make_script(dialogue("日本語 ü"), name="字幕 ü.ass"))
    assert result.lines[0].text == "日本語 ü"


def test_utf16(make_script: ScriptFactory) -> None:
    script = make_script(dialogue("日本語"))
    script.write_text(script.read_text(encoding="utf-8"), encoding="utf-16")
    assert profile(script).lines[0].text == "日本語"


def test_errors(make_script: ScriptFactory, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no lines"):
        profile(make_script())
    with pytest.raises(ValueError, match="time range"):
        profile(make_script(dialogue("test")), Settings(start=5000))
    with pytest.raises(NotADirectoryError):
        profile(make_script(dialogue("test")), Settings(font_dirs=(tmp_path / "missing",)))
    with pytest.raises(ValueError):
        Settings(width=1920)
