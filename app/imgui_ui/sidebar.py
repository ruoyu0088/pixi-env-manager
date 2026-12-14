"""Left sidebar: Quick Tasks and Python Programs for the current environment."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..models import TaskInfo, WorkspaceData
from ..util import shorten_path, truncate_text
from .theme import tooltip


class ImGuiSidebar:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.env_name = ""
        self._split_ratio = 0.54

    def set_workspace(self, workspace: Optional[WorkspaceData], env_name: str) -> None:
        self.workspace = workspace
        self.env_name = env_name

    def render(self, width: float, height: float) -> None:
        c = self.app.theme.colors
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if not imgui.begin_child("##sidebar_root", ImVec2(width, height), imgui.ChildFlags_.borders, no_scroll):
            imgui.end_child()
            return

        avail = imgui.get_content_region_avail()
        spacing_y = imgui.get_style().item_spacing.y
        splitter_h = 6.0
        usable_h = max(180.0, avail.y - splitter_h - spacing_y * 2.0)
        top_h = max(90.0, min(usable_h - 90.0, usable_h * self._split_ratio))
        bottom_h = max(80.0, usable_h - top_h)

        # --- Quick Tasks ---
        tasks: List[TaskInfo] = (
            self.workspace.tasks_for_env(self.env_name)
            if self.workspace and self.env_name
            else []
        )
        if imgui.begin_child("##sidebar_tasks_box", ImVec2(0, top_h), imgui.ChildFlags_.none, no_scroll):
            imgui.text_unformatted(i18n.t("Quick Tasks"))
            imgui.same_line()
            imgui.text_colored(c["muted"], f"({len(tasks)})")
            imgui.separator()

            if imgui.begin_child("##sidebar_tasks_list", ImVec2(0, 0), imgui.ChildFlags_.none):
                if not self.workspace:
                    imgui.text_colored(c["muted"], i18n.t("Open an environment to see tasks"))
                elif not tasks:
                    imgui.text_colored(c["muted"], i18n.t("No tasks in this environment"))
                else:
                    for idx, task in enumerate(tasks):
                        self._render_task_row(idx, task)
            imgui.end_child()
        imgui.end_child()

        # Horizontal splitter between Tasks and Python Programs
        imgui.invisible_button("##sidebar_vsplit", ImVec2(-1, splitter_h))
        if imgui.is_item_hovered() or imgui.is_item_active():
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ns)
        if imgui.is_item_active() and usable_h > 0:
            delta = imgui.get_io().mouse_delta.y
            self._split_ratio = max(0.2, min(0.8, (top_h + delta) / usable_h))

        # --- Python Programs ---
        runs: List[dict] = (
            self.workspace.python_programs(self.env_name, self.app.state)
            if self.workspace and self.env_name
            else []
        )
        if imgui.begin_child("##sidebar_py_box", ImVec2(0, bottom_h), imgui.ChildFlags_.none, no_scroll):
            imgui.text_unformatted(i18n.t("Python Programs"))
            imgui.same_line()
            imgui.text_colored(c["muted"], f"({len(runs)})")
            imgui.separator()

            if imgui.begin_child("##sidebar_py_list", ImVec2(0, 0), imgui.ChildFlags_.none):
                if not self.workspace:
                    imgui.text_colored(c["muted"], i18n.t("Open an environment to see run history"))
                elif not runs:
                    imgui.text_colored(
                        c["muted"], i18n.t("No Python program has been run in this environment yet")
                    )
                else:
                    for idx, run in enumerate(runs):
                        self._render_python_row(idx, run)
            imgui.end_child()
        imgui.end_child()

        imgui.end_child()

    def _render_task_row(self, idx: int, task: TaskInfo) -> None:
        c = self.app.theme.colors
        imgui.push_id(f"sb_task_{idx}")
        if imgui.small_button("▶"):
            self.app.run_task(task)
        tooltip(i18n.t("Run"))
        imgui.same_line()
        if imgui.small_button(">_"):
            self.app.run_task(task, terminal=True)
        tooltip(i18n.t("Run in Terminal"))
        imgui.same_line()

        label = truncate_text(task.name, 28)
        if imgui.selectable(f"{label}##sel", False)[0]:
            self.app.show_task(task)

        tip_lines = [
            task.name,
            task.cmd,
            (i18n.t("Directory: ") + task.cwd) if task.cwd else "",
            (i18n.t("Feature: ") + task.feature) if task.feature else "",
            (i18n.t("Depends on: ") + ", ".join(task.depends_on)) if task.depends_on else "",
        ]
        tooltip("\n".join(line for line in tip_lines if line))

        if imgui.begin_popup_context_item("##task_ctx"):
            if imgui.menu_item_simple(i18n.t("Start")):
                self.app.run_task(task)
            if imgui.menu_item_simple(i18n.t("Run with Arguments…")):
                self.app.run_task_with_args(task)
            if imgui.menu_item_simple(i18n.t("Run in Terminal")):
                self.app.run_task(task, terminal=True)
            imgui.separator()
            if imgui.menu_item_simple(i18n.t("View Details")):
                self.app.show_task(task)
            imgui.end_popup()

        summary = truncate_text(task.command_summary or "(no command)", 34)
        imgui.indent(46.0)
        imgui.text_colored(c["muted"], summary)
        if task.feature and task.feature not in ("environment", "default"):
            imgui.text_colored(c["accent"], f"feature: {task.feature}")
        imgui.unindent(46.0)
        imgui.spacing()
        imgui.pop_id()

    def _render_python_row(self, idx: int, run: dict) -> None:
        c = self.app.theme.colors
        script = str(run.get("script") or "")
        args = str(run.get("args") or "")
        exists = bool(script) and Path(script).is_file()

        imgui.push_id(f"sb_py_{idx}")
        if imgui.small_button("▶"):
            self.app.run_python_run(run)
        tooltip(i18n.t("Run"))
        imgui.same_line()
        if imgui.small_button(">_"):
            self.app.run_python_run(run, terminal=True)
        tooltip(i18n.t("Run in Terminal"))
        imgui.same_line()

        name = truncate_text(Path(script).name, 26) if script else "(no script)"
        if imgui.selectable(f"{name}##sel", False)[0]:
            self.app.load_python_run(run)

        tip_lines = [
            script,
            (i18n.t("Arguments: ") + args) if args else i18n.t("Arguments: (none)"),
            i18n.t("Working directory: ") + str(run.get("cwd") or ""),
            i18n.t("Last run: ") + str(run.get("last_run") or ""),
            "" if exists else i18n.t("⚠ Script file not found"),
        ]
        tooltip("\n".join(line for line in tip_lines if line))

        if imgui.begin_popup_context_item("##py_ctx"):
            if imgui.menu_item_simple(i18n.t("Run (saved arguments)")):
                self.app.run_python_run(run)
            if imgui.menu_item_simple(i18n.t("Edit Arguments…")):
                self.app.load_python_run(run)
            if imgui.menu_item_simple(i18n.t("Run in Terminal")):
                self.app.run_python_run(run, terminal=True)
            imgui.separator()
            if imgui.menu_item_simple(i18n.t("Remove from History")):
                self.app.remove_python_run(run)
            imgui.end_popup()

        imgui.indent(46.0)
        if args:
            imgui.text_colored(c["muted"] if exists else c["danger"], truncate_text(args, 36))
        elif not exists:
            imgui.text_colored(c["danger"], i18n.t("⚠ Script file not found"))
        if script:
            imgui.text_colored(c["muted"], shorten_path(script, 36))
        imgui.unindent(46.0)
        imgui.spacing()
        imgui.pop_id()
