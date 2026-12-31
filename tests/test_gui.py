from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
import pyzed as pz
from conftest import ScriptFactory, dialogue, rectangle
from pyzed import _core

from ass_profiler.export import write_json
from ass_profiler.gui.app import ProfilerApp
from ass_profiler.gui.chart import METRICS, Chart, Zoom, columns, nice_ticks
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


def test_zoom_stays_within_the_frames() -> None:
    zoom = Zoom()
    zoom.scale(0.5, 250, 1000)
    # The frame below the cursor stays where it is.
    assert zoom.span == (125, 625)
    zoom.move(-1000, 1000)
    assert zoom.span == (0, 500)
    zoom.reveal(900, 1000)
    assert zoom.span == (500, 1000)
    zoom.scale(0.0001, 1000, 1000)
    assert zoom.span == (990, 1000)
    zoom.scale(1000, 995, 1000)
    assert zoom.span is None
    # Nothing to zoom into.
    zoom.scale(0.5, 2, 5)
    assert zoom.span is None


def test_zoomed_chart_only_shows_its_span() -> None:
    result = make_result([0.5] + [0.001] * 99)
    chart = Chart(result, "time", 0, lambda _: None, lambda _: None, Zoom((50, 60)))
    assert columns(result, "time", 10, (50, 60)) == result.frames[50:60]
    assert chart.frame_at(0, 1000) == 50
    assert chart.frame_at(5000, 1000) == 59
    labels = [shape["content"] for shape in chart._shapes(pz.theme.current(), 1000, 300) if shape["type"] == "text"]
    assert "0:00:02.20" in labels
    assert "500 ms" not in labels


def test_shift_drag_moves_the_span() -> None:
    chart = Chart(make_result([0.001] * 1000), "time", None, lambda _: None, lambda _: None, Zoom((400, 600)))
    width = 1000 + 64 + 12
    chart.start_drag(pz.Event("drag_start", x=500, shift=True), width)
    chart.drag(pz.Event("drag", x=600), width)
    # Always relative to where it started, so that rounding does not add up.
    chart.drag(pz.Event("drag", x=750), width)
    chart.zoom.finish(1000)
    assert chart.zoom == Zoom((350, 550))


def test_mouse_zooms_the_chart(app: ProfilerApp, tmp_path: Path) -> None:
    write_json(make_result([0.001] * 1000), tmp_path / "saved.json")
    app.add_files([tmp_path / "saved.json"])
    spans: list[tuple[int, int] | None] = []

    def script() -> Generator[tuple[Any, ...], Any]:
        yield ("snap",)
        yield ("move", 400, 300)
        yield ("down", "left")
        for x in (420, 500, 600):
            yield ("move", x, 300)
        yield ("snap",)
        assert app.zoom.selection and app.zoom.span is None
        yield ("up", "left")
        yield ("snap",)
        assert app.selected is None
        spans.append(app.zoom.span)
        yield ("scroll", 0.0, 1.0)
        yield ("snap",)
        spans.append(app.zoom.span)
        yield ("down", "left")
        yield ("up", "left")
        yield ("snap",)
        assert app.selected is not None
        yield ("down", "left")
        yield ("up", "left")
        yield ("snap",)
        spans.append(app.zoom.span)

    _core.record(app, script(), size=(1100, 760), scale=1, renderer="cpu")
    dragged, scrolled, reset = spans
    assert dragged and scrolled
    assert 150 < dragged[1] - dragged[0] < 250
    assert dragged[0] < scrolled[0] < scrolled[1] <= dragged[1]
    assert reset is None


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
