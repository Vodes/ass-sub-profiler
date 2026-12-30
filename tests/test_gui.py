from pathlib import Path

import pytest
import pyzed as pz
from conftest import ScriptFactory, dialogue, rectangle

from ass_profiler.export import write_json
from ass_profiler.gui.app import ProfilerApp
from ass_profiler.gui.chart import METRICS, Chart, columns, nice_ticks
from ass_profiler.model import Frame, ProfileResult, Settings


def make_result(times: list[float]) -> ProfileResult:
    frames = tuple(Frame(i * 40, seconds, 0, 0, 0) for i, seconds in enumerate(times))
    return ProfileResult(Path("a.ass"), Settings(), 1920, 1080, "0.17.5", (), frames)


def finish(app: ProfilerApp) -> None:
    """Runs the queue like the event loop would."""
    while app.running:
        job = app.running
        result = app.worker.wait(timeout=30)
        if app.running is job:
            app.on_done(result)


@pytest.fixture
def app() -> ProfilerApp:
    app = ProfilerApp()
    # Handlers would run on the thread of the worker without an event loop.
    for event in app.worker.events:
        app.worker.on(event, None)
    return app


def test_columns_keep_spikes() -> None:
    times = [0.001] * 10_000
    times[6_543] = 0.5
    values = [frame.seconds for frame in columns(make_result(times), "time", 100)]
    assert max(values) == values[65] == 0.5
    # Fewer frames than columns must not leave gaps.
    assert [frame.seconds for frame in columns(make_result([0.001, 0.002]), "time", 4)] == [0.001, 0.001, 0.002, 0.002]


def test_ticks() -> None:
    assert nice_ticks(50) == [0, 10, 20, 30, 40, 50]
    assert nice_ticks(0) == [0, 1]
    for maximum in (0.0003, 0.7, 18.5, 8_720_174):
        ticks = nice_ticks(maximum)
        assert ticks[-1] >= maximum > ticks[-2]
        assert len(ticks) <= 7


def test_area_labels_share_a_unit() -> None:
    label = METRICS["total"].format
    assert [label(value, 125_000) for value in (0, 75_000, 125_000)] == ["0 kP", "75 kP", "125 kP"]
    assert [label(value, 1_500_000) for value in (0, 500_000, 1_500_000)] == ["0 MP", "0.5 MP", "1.5 MP"]


def test_chart_positions() -> None:
    chart = Chart(make_result([0.001] * 100), "time", None, lambda _: None, lambda _: None)
    assert chart.frame_at(0, 1000) == 0
    assert chart.frame_at(5000, 1000) == 99
    assert chart.frame_at(64 + (1000 - 64 - 12) / 2, 1000) == 50


@pytest.mark.parametrize("metric", METRICS)
def test_chart_draws(metric: str) -> None:
    # Pyzed calls this while drawing and hides its errors, even in screenshots.
    chart = Chart(make_result([0.001, 0.1]), metric, 1, lambda _: None, lambda _: None)
    assert chart._shapes(pz.theme.current(), 800, 300)


@pytest.mark.parametrize(("metric", "title"), [("total", "Invisible"), ("count", "Reused")])
def test_chart_splits_analyzed_bitmaps(metric: str, title: str) -> None:
    frames = (Frame(0, 0.001, 1000, 1000, 4, 250, 3), Frame(40, 0.001, 0, 0, 0, 0, 0))
    result = ProfileResult(Path("a.ass"), Settings(bitmaps=True), 1920, 1080, "0.17.5", (), frames)
    shapes = Chart(result, metric, None, lambda _: None, lambda _: None)._shapes(pz.theme.current(), 800, 300)
    assert title in [shape.get("content") for shape in shapes]
    whole, part = [shape["rects"] for shape in shapes if shape["type"] == "rects" and len(shape["rects"]) > 1]
    assert part[0][3] == pytest.approx(whole[0][3] / 4)


def test_dropped_files_are_profiled_in_order(app: ProfilerApp, make_script: ScriptFactory) -> None:
    scripts = [make_script(dialogue(rectangle(50, 50)), name=f"{name}.ass") for name in "ab"]
    for script in scripts:
        app.on_file_drop(str(script))
    assert app.running is app.entries[0]
    assert app.entries[1].queued
    finish(app)
    assert [entry.path for entry in app.entries] == scripts
    assert all(entry.result for entry in app.entries)


def test_other_files_are_rejected(app: ProfilerApp, tmp_path: Path) -> None:
    app.on_file_drop(str(tmp_path / "video.mkv"))
    assert not app.entries
    assert app.notice and "video.mkv" in app.notice


def test_opens_saved_profiles(app: ProfilerApp, tmp_path: Path) -> None:
    result = make_result([0.001, 0.002])
    write_json(result, tmp_path / "saved.json")
    app.add_files([tmp_path / "saved.json"])
    assert app.current and app.current.result == result
    assert app.running is None


def test_closing_a_running_file_leaves_the_others(app: ProfilerApp, make_script: ScriptFactory) -> None:
    first, second = (make_script(dialogue("x", end="0:05:00.00"), name=f"{name}.ass") for name in "ab")
    app.add_files([first, second])
    app.remove(app.entries[0])
    finish(app)
    assert [entry.path for entry in app.entries] == [second]
    assert app.entries[0].result


def test_running_again_with_fewer_frames(app: ProfilerApp, make_script: ScriptFactory) -> None:
    app.fps = "60"
    app.add_files([make_script(dialogue("x"))])
    finish(app)
    assert app.current and app.current.result
    app.selected = app.hovered = len(app.current.result.frames) - 1
    app.fps = "24"
    app.run_again()
    finish(app)
    assert app.selected is None and app.hovered is None
    app.view()


def test_every_state_renders(app: ProfilerApp, make_script: ScriptFactory, tmp_path: Path) -> None:
    def check(name: str) -> None:
        app.screenshot(tmp_path / f"{name}.png", size=(900, 600), scale=1)
        assert (tmp_path / f"{name}.png").stat().st_size > 1000

    # Pyzed shows errors in the window instead of raising them.
    app.bitmaps = True
    app.view()
    check("empty")
    app.add_files([make_script(dialogue(r"{\fnMissing}text"))])
    app.view()
    check("running")
    finish(app)
    for app.table in ("frames", "lines"):
        for app.metric in ("time", "total", "largest", "count"):
            app.view()
            check(f"{app.table}-{app.metric}")
