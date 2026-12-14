"""Multi-tabbed output console with virtualized (ImGuiListClipper) log rendering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..util import strip_ansi, truncate_text
from .theme import copy_text


@dataclass
class _ConsoleTab:
    tab_id: str
    title: str
    job_id: Optional[int] = None
    running: bool = False
    status: str = ""
    meta: str = ""
    lines: List[Tuple[str, str]] = field(default_factory=list)  # (tag, text)
    scroll_to_bottom: bool = False


class ImGuiConsolePanel:
    def __init__(
        self,
        app,
        max_lines: int = 50000,
        on_stop: Optional[Callable[[int], None]] = None,
        on_stop_all: Optional[Callable[[], None]] = None,
    ) -> None:
        self.app = app
        self.max_lines = max(1000, int(max_lines))
        self.on_stop = on_stop
        self.on_stop_all = on_stop_all
        self.autoscroll = True

        self._system = _ConsoleTab(
            tab_id="system",
            title="System",
            job_id=None,
            running=False,
            status="System log",
        )
        self._tabs: List[_ConsoleTab] = [self._system]
        self._by_job: Dict[int, _ConsoleTab] = {}
        self._select_tab_id: Optional[str] = None
        self._active_tab_id: str = "system"

    def set_max_lines(self, max_lines: int) -> None:
        self.max_lines = max(1000, int(max_lines))
        for tab in self._tabs:
            self._trim(tab)

    def _trim(self, tab: _ConsoleTab) -> None:
        excess = len(tab.lines) - self.max_lines
        if excess > 0:
            del tab.lines[:excess]

    def _append_to(self, tab: _ConsoleTab, text: str, tag: str = "") -> None:
        cleaned = strip_ansi(text)
        for line in cleaned.splitlines():
            tab.lines.append((tag, line))
        self._trim(tab)
        if self.autoscroll:
            tab.scroll_to_bottom = True

    def start_job(self, job, command_line: str) -> None:
        title = truncate_text(job.title, 26)
        tab = _ConsoleTab(
            tab_id=f"job_{job.job_id}",
            title=title,
            job_id=job.job_id,
            running=True,
            status="Running",
            meta=f"#{job.job_id}",
        )
        if command_line:
            self._append_to(tab, f"> {command_line}", "info")
        self._tabs.append(tab)
        self._by_job[job.job_id] = tab
        self._select_tab_id = tab.tab_id

    def append(self, job_id: int, text: str, tag: str = "") -> None:
        tab = self._by_job.get(job_id) or self._system
        self._append_to(tab, text, tag)

    def append_system(self, text: str, tag: str = "") -> None:
        self._append_to(self._system, text, tag)

    def finish_job(
        self,
        job_id: int,
        returncode: Optional[int],
        elapsed: float,
        cancelled: bool = False,
    ) -> None:
        tab = self._by_job.get(job_id)
        if tab is None:
            return
        tab.running = False
        if cancelled:
            tab.status = "Stopped"
            self._append_to(tab, f"[stopped after {elapsed:.1f}s]", "error")
        elif returncode in (0, None):
            tab.status = "Completed"
            self._append_to(tab, f"[done in {elapsed:.1f}s]", "ok")
        else:
            tab.status = f"Failed ({returncode})"
            self._append_to(tab, f"[exit code {returncode} after {elapsed:.1f}s]", "error")

    def close_job(self, job_id: int) -> None:
        tab = self._by_job.get(job_id)
        if tab is None or tab.running:
            return
        self._by_job.pop(job_id, None)
        if tab in self._tabs:
            self._tabs.remove(tab)

    def close_completed(self) -> None:
        for tab in list(self._tabs):
            if tab.job_id is not None and not tab.running:
                self._by_job.pop(tab.job_id, None)
                self._tabs.remove(tab)

    def _active_tab(self) -> _ConsoleTab:
        for tab in self._tabs:
            if tab.tab_id == self._active_tab_id:
                return tab
        return self._system

    def render(self, height: float) -> None:
        c = self.app.theme.colors
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if not imgui.begin_child("##console_panel", ImVec2(0, height), imgui.ChildFlags_.borders, no_scroll):
            imgui.end_child()
            return

        # Top toolbar
        running_count = sum(1 for t in self._tabs if t.running)
        imgui.text_unformatted(i18n.t("Console"))
        imgui.same_line()
        if running_count:
            imgui.text_colored(c["accent"], f"({running_count} {i18n.t('running')})")
        else:
            imgui.text_colored(c["muted"], f"({i18n.t('Idle')})")

        imgui.same_line()
        _, self.autoscroll = imgui.checkbox(i18n.t("Auto-scroll"), self.autoscroll)

        active = self._active_tab()
        imgui.same_line()
        if active.job_id is not None and active.running:
            with self.app.theme.danger_button():
                if imgui.small_button(i18n.t("Stop")):
                    if self.on_stop:
                        self.on_stop(active.job_id)
            imgui.same_line()

        if running_count > 0:
            with self.app.theme.danger_button():
                if imgui.small_button(i18n.t("Stop All")):
                    if self.on_stop_all:
                        self.on_stop_all()
            imgui.same_line()

        if imgui.small_button(i18n.t("Close Completed")):
            self.close_completed()
        imgui.same_line()
        if imgui.small_button(i18n.t("Clear")):
            active.lines.clear()
        imgui.same_line()
        if imgui.small_button(i18n.t("Copy")):
            copy_text("\n".join(text for _, text in active.lines))

        imgui.separator()

        # Tab bar
        to_close: Optional[int] = None
        if imgui.begin_tab_bar("##console_tabs", imgui.TabBarFlags_.auto_select_new_tabs):
            for tab in self._tabs:
                flags = 0
                if self._select_tab_id == tab.tab_id:
                    flags |= imgui.TabItemFlags_.set_selected
                    self._select_tab_id = None
                prefix = "● " if tab.running else ""
                tab_label = f"{prefix}{i18n.t('System') if tab.job_id is None else tab.title}###{tab.tab_id}"
                is_active = tab.tab_id == self._active_tab_id
                if is_active:
                    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(1.0, 1.0, 1.0, 1.0))
                if tab.job_id is not None and not tab.running:
                    opened, keep = imgui.begin_tab_item(tab_label, True, flags)
                    if not keep:
                        to_close = tab.job_id
                else:
                    opened, _ = imgui.begin_tab_item(tab_label, None, flags)
                if is_active:
                    imgui.pop_style_color()

                if opened:
                    self._active_tab_id = tab.tab_id
                    self._render_log_view(tab)
                    imgui.end_tab_item()
            imgui.end_tab_bar()

        if to_close is not None:
            self.close_job(to_close)

        imgui.end_child()

    def _render_log_view(self, tab: _ConsoleTab) -> None:
        c = self.app.theme.colors
        imgui.push_style_color(imgui.Col_.child_bg, c["console_bg"])
        if imgui.begin_child(
            f"##log_{tab.tab_id}",
            ImVec2(0, 0),
            imgui.ChildFlags_.none,
            imgui.WindowFlags_.horizontal_scrollbar,
        ):
            self.app.fonts.push_mono()
            clipper = imgui.ListClipper()
            clipper.begin(len(tab.lines))
            while clipper.step():
                for i in range(clipper.display_start, clipper.display_end):
                    tag, line = tab.lines[i]
                    if tag == "info":
                        imgui.text_colored(c["console_info"], line)
                    elif tag == "error":
                        imgui.text_colored(c["console_err"], line)
                    elif tag == "ok":
                        imgui.text_colored(c["console_ok"], line)
                    else:
                        imgui.text_unformatted(line)
            clipper.end()
            imgui.pop_font()
            if tab.scroll_to_bottom or (
                self.autoscroll and imgui.get_scroll_y() >= imgui.get_scroll_max_y() - 4.0
            ):
                imgui.set_scroll_here_y(1.0)
                tab.scroll_to_bottom = False
        imgui.end_child()
        imgui.pop_style_color()
