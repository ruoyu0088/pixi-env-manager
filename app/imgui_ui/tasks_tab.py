"""Task browser and launcher tab for ImGui UI."""

from __future__ import annotations

from typing import List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..models import TaskInfo, WorkspaceData
from ..util import truncate_text
from .theme import copy_text


class ImGuiTasksTab:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.env_name = ""
        self.base_mode = False
        self.tasks: List[TaskInfo] = []
        self.search_text = ""
        self.selected_name = ""

    def set_workspace(
        self,
        workspace: Optional[WorkspaceData],
        env_name: str,
        base_mode: bool = False,
    ) -> None:
        self.workspace = workspace
        self.env_name = env_name
        self.base_mode = base_mode
        self.tasks = workspace.tasks_for_env(env_name) if workspace else []
        if self.tasks and not any(t.name == self.selected_name for t in self.tasks):
            self.selected_name = self.tasks[0].name
        elif not self.tasks:
            self.selected_name = ""

    def focus_task(self, task: TaskInfo) -> None:
        self.search_text = ""
        self.selected_name = task.name

    def _filtered_tasks(self) -> List[TaskInfo]:
        q = self.search_text.strip().lower()
        if not q:
            return self.tasks
        return [
            t
            for t in self.tasks
            if q in " ".join((t.name, t.cmd, t.cwd, t.feature, t.description)).lower()
        ]

    def _selected_task(self, filtered: List[TaskInfo]) -> Optional[TaskInfo]:
        for t in filtered:
            if t.name == self.selected_name:
                return t
        return filtered[0] if filtered else None

    def render(self) -> None:
        c = self.app.theme.colors
        ws = self.workspace

        imgui.text_unformatted(i18n.t("Task"))
        imgui.same_line()
        headline = (
            f"{ws.name or ws.root.name} / {self.env_name}"
            if ws
            else i18n.t("No environment")
        )
        imgui.text_colored(c["muted"], headline)
        if self.base_mode and ws:
            imgui.text_colored(
                c["muted"],
                i18n.translate_dynamic(f"Base-dependency view: tasks still run in {self.env_name}"),
            )
        imgui.separator()

        # Toolbar
        imgui.set_next_item_width(220)
        _, self.search_text = imgui.input_text_with_hint(
            "##tasks_search", i18n.t("Search"), self.search_text
        )
        filtered = self._filtered_tasks()
        selected = self._selected_task(filtered)

        imgui.same_line()
        imgui.begin_disabled(selected is None)
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Run Selected Task")) and selected:
                self.app.run_task(selected, terminal=False)
        imgui.same_line()
        if imgui.button(i18n.t("Run with Arguments…")) and selected:
            self.app.run_task_with_args(selected)
        imgui.same_line()
        if imgui.button(i18n.t("Run in Terminal")) and selected:
            self.app.run_task(selected, terminal=True)
        imgui.end_disabled()

        imgui.same_line()
        if imgui.button(f"{i18n.t('Refresh')}##tasks_ref"):
            self.app.refresh_current()

        status_line = (
            i18n.t("No environment")
            if ws is None
            else (
                i18n.translate_dynamic(f"{len(filtered)} task(s) (environment {self.env_name})")
                if filtered
                else i18n.t("No tasks to display in this environment.")
            )
        )
        imgui.text_colored(c["muted"], status_line)

        # Table + Details split
        detail_h = 152.0
        table_h = max(120.0, imgui.get_content_region_avail().y - detail_h - 8.0)

        table_flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
        )
        if imgui.begin_table("##tasks_table", 5, table_flags, ImVec2(0, table_h)):
            imgui.table_setup_scroll_freeze(0, 1)
            imgui.table_setup_column(i18n.t("Task"), imgui.TableColumnFlags_.width_fixed, 170.0)
            imgui.table_setup_column(i18n.t("Command"), imgui.TableColumnFlags_.width_stretch, 2.0)
            imgui.table_setup_column(i18n.t("Working directory"), imgui.TableColumnFlags_.width_stretch, 1.2)
            imgui.table_setup_column(i18n.t("Feature"), imgui.TableColumnFlags_.width_fixed, 110.0)
            imgui.table_setup_column(i18n.t("Description"), imgui.TableColumnFlags_.width_stretch, 1.2)
            imgui.table_headers_row()

            for idx, task in enumerate(filtered):
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                is_sel = selected is not None and task.name == selected.name
                clicked, _ = imgui.selectable(
                    f"{task.name}##task_row_{idx}",
                    is_sel,
                    imgui.SelectableFlags_.span_all_columns | imgui.SelectableFlags_.allow_double_click,
                )
                if clicked:
                    self.selected_name = task.name
                    if imgui.is_mouse_double_clicked(0):
                        self.app.run_task(task, terminal=False)
                if imgui.begin_popup_context_item(f"##task_row_ctx_{idx}"):
                    self.selected_name = task.name
                    if imgui.menu_item_simple(i18n.t("Start")):
                        self.app.run_task(task, terminal=False)
                    if imgui.menu_item_simple(i18n.t("Run with Arguments…")):
                        self.app.run_task_with_args(task)
                    if imgui.menu_item_simple(i18n.t("Run in Terminal")):
                        self.app.run_task(task, terminal=True)
                    imgui.separator()
                    if imgui.menu_item_simple(i18n.t("Copy Command")):
                        copy_text(task.cmd)
                    imgui.end_popup()

                imgui.table_set_column_index(1)
                imgui.text_unformatted(truncate_text(task.cmd, 80))
                imgui.table_set_column_index(2)
                imgui.text_unformatted(truncate_text(task.cwd, 60))
                imgui.table_set_column_index(3)
                if task.feature and task.feature not in ("default", "environment"):
                    imgui.text_colored(c["accent"], task.feature)
                else:
                    imgui.text_unformatted(task.feature)
                imgui.table_set_column_index(4)
                imgui.text_unformatted(truncate_text(task.description, 50))
            imgui.end_table()

        # Details card
        imgui.spacing()
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if imgui.begin_child("##task_detail_card", ImVec2(0, detail_h), imgui.ChildFlags_.borders, no_scroll):
            imgui.text_colored(c["muted"], i18n.t("Task Details"))
            imgui.separator()
            if imgui.begin_table("##task_det_tbl", 2, imgui.TableFlags_.sizing_stretch_prop):
                imgui.table_setup_column("k", imgui.TableColumnFlags_.width_fixed, 120.0)
                imgui.table_setup_column("v", imgui.TableColumnFlags_.width_stretch)
                rows = [
                    ("Name", selected.name if selected else "—"),
                    ("Feature", (selected.feature or "—") if selected else "—"),
                    ("Command", (selected.cmd or "—") if selected else "—"),
                    ("Working directory", (selected.cwd or "—") if selected else "—"),
                    ("Dependencies", (", ".join(selected.depends_on) or "—") if selected else "—"),
                    (
                        "Argument schema",
                        (i18n.t("Available (enter at launch)") if selected.args else i18n.t("None"))
                        if selected
                        else "—",
                    ),
                    ("Description", (selected.description or "—") if selected else "—"),
                ]
                for label, val in rows:
                    imgui.table_next_row()
                    imgui.table_set_column_index(0)
                    imgui.text_colored(c["muted"], i18n.t(label))
                    imgui.table_set_column_index(1)
                    imgui.text_unformatted(val)
                imgui.end_table()
        imgui.end_child()
