from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import pyzed as pz
from pyzed import ui

from ..export import load_json, write_csv, write_json
from ..model import DEFAULT_FPS, Cancelled, Frame, LineCost, ProfileResult, Settings, format_mostly, format_shares, format_timecode
from ..profile import profile
from .chart import METRICS, Chart, Zoom
from .dpi import follow_suggested_position
from .report import write_png
from .theme import THEME, use_system_font

__all__ = ["ProfilerApp", "launch"]

RESOLUTIONS: dict[str, tuple[int, int] | None] = {
    "From script": None,
    "1280x720": (1280, 720),
    "1920x1080": (1920, 1080),
    "2560x1440": (2560, 1440),
    "3840x2160": (3840, 2160),
}
FRAME_RATES = {
    "23.976": DEFAULT_FPS,
    "24": Fraction(24),
    "25": Fraction(25),
    "29.97": Fraction(30000, 1001),
    "30": Fraction(30),
    "50": Fraction(50),
    "59.94": Fraction(60000, 1001),
    "60": Fraction(60),
}
WRITERS: dict[str, Callable[[ProfileResult, Path], None]] = {"csv": write_csv, "json": write_json, "png": write_png}
SUFFIXES = {".ass", ".ssa", ".json"}
CANCELLED = "Cancelled"


@dataclass(eq=False)
class Entry:
    path: Path
    result: ProfileResult | None = None
    error: str | None = None
    queued: bool = False


class ProfilerApp(pz.App):
    title = "ASS Profiler"
    size = (1100, 760)
    min_size = (1020, 560)
    theme = THEME

    def __init__(self, files: Iterable[Path] = ()) -> None:
        super().__init__()
        self.resolution = "From script"
        self.fps = "23.976"
        self.passes = 1
        self.font_dir: str | None = None
        self.system_fonts = True
        self.bitmaps = False

        self.entries: list[Entry] = []
        self.current: Entry | None = None
        self.running: Entry | None = None
        self.progress = 0.0

        self.metric = "time"
        self.table = "frames"
        self.selected: int | None = None
        self.selected_line: LineCost | None = None
        self.hovered: int | None = None
        self.zoom = Zoom()
        self.dragging = False
        self.notice: str | None = None

        self.worker = pz.Worker(self.work, on_progress=self.on_progress, on_done=self.on_done, on_failed=self.on_failed)
        self.initial_files = list(files)

    # Files

    def on_start(self) -> None:
        self.add_files(self.initial_files)

    def on_open(self) -> None:
        follow_suggested_position(self.title)

    def on_file_hover(self, path: str) -> None:
        self.dragging = True

    def on_file_leave(self) -> None:
        self.dragging = False

    def on_file_drop(self, path: str) -> None:
        self.dragging = False
        self.add_files([Path(path)])

    def open_files(self) -> Any:
        dialog = pz.FileDialog(
            "open_many",
            filters={"Subtitles and saved profiles": "ass ssa json"},
            on_chosen=lambda paths: self.add_files(Path(path) for path in paths),
        )
        return dialog.show()

    def add_files(self, paths: Iterable[Path]) -> None:
        self.notice = None
        for path in paths:
            if path.suffix.lower() not in SUFFIXES:
                self.notice = f"{path.name} is not an ASS file"
                continue
            entry = next((entry for entry in self.entries if entry.path == path), None)
            if entry is None:
                entry = Entry(path)
                self.entries.append(entry)
            if path.suffix.lower() == ".json":
                try:
                    entry.result, entry.error = load_json(path), None
                except (OSError, ValueError, KeyError, TypeError) as error:
                    entry.error = str(error)
            elif entry is not self.running:
                entry.queued = True
            self.show(entry)
        self.start_next()

    def show(self, entry: Entry) -> None:
        self.current = entry
        self.selected = self.hovered = None
        self.zoom = Zoom()

    def remove(self, entry: Entry) -> None:
        if entry is self.running:
            self.worker.cancel()
        index = self.entries.index(entry)
        self.entries.remove(entry)
        if entry is self.current:
            self.current = None
            if self.entries:
                self.show(self.entries[min(index, len(self.entries) - 1)])

    # Profiling

    def settings(self) -> Settings:
        width, height = RESOLUTIONS[self.resolution] or (None, None)
        return Settings(
            width=width,
            height=height,
            fps=FRAME_RATES[self.fps],
            passes=self.passes,
            slowest=50,
            bitmaps=self.bitmaps,
            font_dirs=(Path(self.font_dir),) if self.font_dir else (),
            system_fonts=self.system_fonts,
        )

    def run_again(self) -> None:
        if self.current and self.current is not self.running and self.current.path.suffix.lower() != ".json":
            self.current.queued = True
            self.start_next()

    def start_next(self) -> None:
        if self.running:
            return
        entry = next((entry for entry in self.entries if entry.queued), None)
        if entry is None:
            return
        entry.queued = False
        entry.result = entry.error = None
        self.running = entry
        self.progress = 0.0
        if entry is self.current:
            # The new result can have fewer frames.
            self.show(entry)
        self.worker.run((entry.path, self.settings()))

    def work(self, job: tuple[Path, Settings]) -> ProfileResult | None:
        """Runs on a background thread, must not touch any state."""
        path, settings = job
        reported = -1

        def report(done: int, total: int) -> None:
            nonlocal reported
            if (percent := done * 100 // total) != reported:
                reported = percent
                self.worker.report(percent / 100)

        try:
            return profile(path, settings, progress=report, cancelled=lambda: self.worker.cancelled)
        except Cancelled:
            return None

    def on_progress(self, progress: float) -> None:
        self.progress = progress

    def on_done(self, result: ProfileResult | None) -> None:
        if self.running:
            self.running.result = result
            self.running.error = None if result else CANCELLED
        self.running = None
        self.start_next()

    def on_failed(self, error: Exception) -> None:
        if self.running:
            self.running.error = str(error) or type(error).__name__
        self.running = None
        self.start_next()

    def export(self, result: ProfileResult, kind: str) -> Any:
        def save(path: str) -> None:
            try:
                WRITERS[kind](result, Path(path))
                self.notice = f"Saved {path}"
            except (OSError, RuntimeError) as error:
                self.notice = str(error)

        return pz.FileDialog(
            "save", filters={kind.upper(): kind}, directory=result.path.parent, file_name=f"{result.path.stem}.{kind}", on_chosen=save
        ).show()

    # Selection

    def set_value(self, name: str) -> Callable[[Any], None]:
        return lambda value: setattr(self, name, value)

    def set_passes(self, value: float) -> None:
        self.passes = int(value)

    def select_time(self, result: ProfileResult, time: int) -> None:
        self.selected = next((index for index, frame in enumerate(result.frames) if frame.time == time), None)
        if self.selected is not None:
            self.zoom.reveal(self.selected, len(result.frames))

    # View

    def view(self) -> Any:
        theme = pz.theme.current()
        return pz.container(
            pz.column(
                [
                    self.view_options(),
                    ui.divider(),
                    pz.row(
                        [
                            self.view_files() if len(self.entries) > 1 else None,
                            ui.divider(vertical=True) if len(self.entries) > 1 else None,
                            pz.container(self.view_content(theme), width="fill", height="fill", padding=16),
                        ],
                        width="fill",
                        height="fill",
                    ),
                    ui.divider() if self.notice else None,
                    pz.container(ui.label(self.notice, size="sm", color="text_muted"), padding=(6, 16)) if self.notice else None,
                ],
                width="fill",
                height="fill",
            ),
            width="fill",
            height="fill",
            bg=theme.background,
            border_color=theme.accent if self.dragging else None,
            border_width=2 if self.dragging else 0,
        )

    def view_options(self) -> Any:
        def option(title: str, control: Any) -> Any:
            return pz.row([ui.label(title, size="sm", color="text_muted", wrap=False), control], spacing=6, align="center")

        can_run = self.current is not None and self.current is not self.running and self.current.path.suffix.lower() != ".json"
        return pz.container(
            pz.row(
                [
                    ui.button("Open", self.open_files),
                    option("Resolution", ui.select(list(RESOLUTIONS), self.resolution, self.set_value("resolution"), width=120)),
                    option("FPS", ui.select(list(FRAME_RATES), self.fps, self.set_value("fps"), width=84)),
                    option("Passes", ui.number_field(self.passes, self.set_passes, min=1, max=20, width=84)),
                    option(
                        "Fonts",
                        ui.path_input(self.font_dir or "", self.set_value("font_dir"), folder=True, placeholder="Next to the script", mono=False),
                    ),
                    ui.checkbox(self.system_fonts, self.set_value("system_fonts"), label="System fonts"),
                    ui.checkbox(self.bitmaps, self.set_value("bitmaps"), label="Analyze bitmaps"),
                    ui.button("Cancel", self.worker.cancel)
                    if self.running
                    else ui.button("Run again", self.run_again, variant="solid" if can_run else "filled", disabled=not can_run),
                ],
                spacing=14,
                align="center",
                width="fill",
            ),
            padding=(10, 16),
            width="fill",
            bg=pz.theme.current().panel,
        )

    def view_files(self) -> Any:
        def status(entry: Entry) -> tuple[str, str]:
            if entry is self.running:
                return f"{self.progress:.0%}", "text_muted"
            if entry.queued:
                return "Waiting", "text_muted"
            if entry.error == CANCELLED:
                return CANCELLED, "text_muted"
            if entry.error or entry.result is None:
                return "Failed", "error"
            maximum = entry.result.summary().maximum
            return f"{maximum * 1000:.1f} ms", "error" if maximum > entry.result.budget else "text_muted"

        rows = []
        for entry in self.entries:
            text, color = status(entry)
            content = pz.row(
                [
                    pz.container(ui.label(entry.path.name, size="sm", wrap=False), width="fill", clip=True),
                    ui.label(text, size="sm", color=color, wrap=False),
                ],
                spacing=8,
                width="fill",
            )
            rows.append(ui.button(content, lambda entry=entry: self.show(entry), variant="ghost", selected=entry is self.current, full_width=True))
        files = pz.scrollable(pz.column(rows, spacing=2, width="fill"), height="fill")
        return pz.container(files, width=260, height="fill", padding=8, bg=pz.theme.current().panel)

    def view_content(self, theme: pz.Theme) -> Any:
        entry = self.current
        if entry is None:
            return self.view_empty(theme)
        if entry is self.running:
            measuring = self.progress >= 1
            return self.view_message(
                entry.path.name,
                "Measuring lines in the slowest frames" if measuring else f"Rendering, {self.progress:.0%}",
                ui.progress(None if measuring else self.progress, width=360),
            )
        if entry.queued:
            return self.view_message(entry.path.name, "Waiting for the other files")
        if entry.result is None:
            return self.view_message(entry.path.name, entry.error or "Not profiled yet")
        return self.view_result(entry.result, theme)

    def view_empty(self, theme: pz.Theme) -> Any:
        return pz.container(
            pz.column(
                [
                    ui.label("Drop ASS files here", size="lg"),
                    ui.label("They are rendered right away with the options above.", size="sm", color="text_muted"),
                    pz.space(height=6),
                    ui.button("Open", self.open_files, variant="solid"),
                ],
                spacing=6,
                align="center",
            ),
            width="fill",
            height="fill",
            center=True,
            bg=theme.elevated,
            border_width=1,
            border_color=theme.border,
            radius=theme.radius,
        )

    def view_message(self, title: str, text: str, extra: Any = None) -> Any:
        return pz.container(
            pz.column([ui.label(title), ui.label(text, size="sm", color="text_muted"), extra], spacing=8, align="center"),
            width="fill",
            height="fill",
            center=True,
        )

    def view_result(self, result: ProfileResult, theme: pz.Theme) -> Any:
        chart = Chart(result, self.metric, self.selected, self.set_value("hovered"), self.set_value("selected"), self.zoom)
        return pz.column(
            [
                self.view_header(result),
                self.view_summary(result),
                self.view_problems(result),
                pz.row(
                    [
                        ui.segmented([(key, metric.title) for key, metric in METRICS.items()], self.metric, self.set_value("metric")),
                        pz.space(width="fill"),
                        self.view_readout(result),
                        ui.button("Reset zoom", chart.reset, size="sm") if self.zoom.span else None,
                    ],
                    spacing=8,
                    align="center",
                    width="fill",
                ),
                pz.container(
                    chart.view(theme),
                    width="fill",
                    height="fill:3",
                    bg=theme.elevated,
                    border_color=theme.border,
                    border_width=1,
                    radius=theme.radius,
                ),
                pz.row(
                    [
                        ui.segmented([("frames", "Slowest frames"), ("lines", "Expensive lines")], self.table, self.set_value("table")),
                        pz.space(width="fill"),
                        self.view_stages(result),
                    ],
                    spacing=8,
                    align="center",
                    width="fill",
                ),
                pz.container(self.view_table(result), width="fill", height="fill:4", bg=theme.elevated, radius=theme.radius),
            ],
            spacing=12,
            width="fill",
            height="fill",
        )

    def view_header(self, result: ProfileResult) -> Any:
        details = f"{result.width}x{result.height}, {float(result.settings.fps):.3f} fps, libass {result.libass_version}"
        return pz.row(
            [
                ui.label(result.path.name, weight="bold", wrap=False),
                ui.label(details, size="sm", color="text_muted", wrap=False),
                pz.space(width="fill"),
                *(ui.button(kind.upper(), lambda kind=kind: self.export(result, kind), size="sm", tooltip="Export") for kind in WRITERS),
                ui.button("Close", lambda: self.current and self.remove(self.current), variant="ghost", size="sm"),
            ],
            spacing=8,
            align="center",
            width="fill",
        )

    def view_summary(self, result: ProfileResult) -> Any:
        summary = result.summary()

        def value(title: str, text: str, slow: bool = False) -> Any:
            return pz.column(
                [ui.label(title, size="sm", color="text_muted", wrap=False), ui.label(text, color="error" if slow else "text", wrap=False)], spacing=2
            )

        def time(title: str, seconds: float) -> Any:
            return value(title, f"{seconds * 1000:.2f} ms", seconds > summary.budget)

        theme = pz.theme.current()
        values = pz.row(
            [
                time("Median", summary.median),
                time("95%", summary.p95),
                time("99%", summary.p99),
                time("Maximum", summary.maximum),
                value(f"Over {summary.budget * 1000:.1f} ms", f"{summary.over_budget} of {len(result.frames)}", summary.over_budget > 0),
                value("Largest total area", f"{summary.max_total_area / 1_000_000:.2f} MP"),
                value("Most bitmaps", str(summary.max_bitmap_count)),
            ],
            spacing=28,
        )
        return pz.container(values, width="fill", padding=(10, 14), bg=theme.elevated, border_color=theme.border, border_width=1, radius=theme.radius)

    def view_problems(self, result: ProfileResult) -> Any:
        lines = []
        if result.missing_fonts:
            lines.append(f"Missing fonts: {', '.join(result.missing_fonts)}")
        if result.warnings:
            more = f" (and {len(result.warnings) - 1} more)" if len(result.warnings) > 1 else ""
            lines.append(f"libass: {result.warnings[0]}{more}")
        return ui.callout(pz.column([ui.label(line, size="sm") for line in lines], spacing=2), tint="warning") if lines else None

    def view_readout(self, result: ProfileResult) -> Any:
        index = self.hovered if self.hovered is not None else self.selected
        if index is None:
            return ui.label("Drag or scroll to zoom, Shift+drag to move", size="sm", color="text_muted", wrap=False)
        frame = result.frames[index]
        area = f"{frame.total_area / 1_000_000:.2f} MP"
        if frame.visible_area is not None and frame.total_area:
            area += f" ({frame.visible_area / frame.total_area:.0%} visible)"
        count = f"{frame.bitmap_count} bitmaps"
        if frame.reused_count is not None:
            count += f" ({frame.reused_count} reused)"
        text = f"{format_timecode(frame.time)}   {frame.seconds * 1000:.2f} ms   {area}   {count}"
        return ui.label(text, size="sm", color="text_muted", wrap=False)

    def view_stages(self, result: ProfileResult) -> Any:
        """Where the time went in the selected line or frame, otherwise in all frames."""
        title, shares = "All frames", result.stage_shares()
        if self.selected is not None:
            frame, line = result.frames[self.selected], self.selected_line
            item: Frame | LineCost = frame
            title = "Selected frame"
            # Selecting another frame in the graph does not reset the line.
            if self.table == "lines" and line in result.lines and line and line.time == frame.time:
                item = line
                title = "Selected line"
            shares = item.stages.shares(item.seconds) if item.stages else {}
        return ui.label(f"{title}: {format_shares(shares)}", size="sm", color="text_muted", wrap=False) if shares else None

    def view_table(self, result: ProfileResult) -> Any:
        def milliseconds(seconds: float) -> Any:
            return ui.label(f"{seconds * 1000:.2f} ms", size=13, color="error" if seconds > result.budget else "text", wrap=False)

        def megapixels(area: int) -> str:
            return f"{area / 1_000_000:.2f} MP"

        time = ui.Column("Time", lambda row: format_timecode(row.time), width=90)
        render = ui.Column("Render", "seconds", width=90, align="end", render=milliseconds)
        mostly = ui.Column("Mostly", format_mostly, width=130)
        area = ui.Column("Total area", lambda row: megapixels(row.total_area), width=84, align="end")
        selected = result.frames[self.selected].time if self.selected is not None else None
        rows: list[Any]
        if self.table == "frames":
            rows = result.slowest_frames()
            shown = [
                time,
                render,
                mostly,
                area,
                ui.Column("Largest", lambda row: megapixels(row.largest_area), width=84, align="end"),
                ui.Column("Bitmaps", "bitmap_count", width=80, align="end"),
            ]
            if result.settings.bitmaps:
                shown.append(ui.Column("Visible", lambda row: megapixels(row.visible_area), width=84, align="end"))
                shown.append(ui.Column("Reused", "reused_count", width=74, align="end"))
            shown.append(ui.Column("", lambda row: "", width="fill"))
        else:
            rows = list(result.lines)
            shown = [
                ui.Column("Line", lambda row: str(row.line_number or "?"), width=64, align="end"),
                render,
                mostly,
                time,
                area,
                ui.Column("Style", "style", width=130),
                ui.Column("Text", lambda row: row.text[:300], width="fill"),
            ]

        def press(row: Frame | LineCost) -> None:
            self.select_time(result, row.time)
            self.selected_line = row if isinstance(row, LineCost) else None

        return ui.table(
            shown,
            rows,
            on_row_press=press,
            # Several lines can have their worst time in the same frame.
            selected=[row for row in rows if row.time == selected and (isinstance(row, Frame) or row is self.selected_line)],
            row_height=26,
            height="fill",
            empty="Nothing was measured",
        )


def launch(files: Iterable[Path] = ()) -> None:
    # In WSL, Pyzed would run this with the Python of Windows, which can't load our native module.
    os.environ["PYZED_WINDOWS"] = "0"
    use_system_font()
    pz.run(ProfilerApp(files))
