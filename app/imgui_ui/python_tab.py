"""Run Python script tab for ImGui UI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..models import WorkspaceData


class ImGuiPythonTab:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.env_name = ""
        self.base_mode = False
        self.script_path = ""
        self.args_text = ""
        self.cwd_path = ""
        self._auto_cwd = ""
        self.status_text = ""
        self.status_danger = False

    def set_workspace(
        self,
        workspace: Optional[WorkspaceData],
        env_name: str,
        base_mode: bool = False,
    ) -> None:
        self.workspace = workspace
        self.env_name = env_name
        self.base_mode = base_mode

    def load_run(self, run: dict) -> None:
        self.script_path = str(run.get("script") or "")
        self.args_text = str(run.get("args") or "")
        self.cwd_path = str(run.get("cwd") or "")
        self._auto_cwd = self.cwd_path

    def set_status(self, text: str, danger: bool = False) -> None:
        self.status_text = i18n.translate_dynamic(text)
        self.status_danger = danger

    def _preview_text(self) -> str:
        if not self.workspace:
            return i18n.t("(Open an environment to see the command)")
        script = self.script_path.strip().strip('"')
        if not script:
            return i18n.t("(Choose a Python script to see the command)")
        try:
            argv = self.app.python_command_args(script, self.args_text)
            return self.app.pixi.command_line(argv)
        except Exception as exc:
            return f"Failed to build command: {exc}"

    def _validate(self) -> Optional[tuple]:
        if not self.workspace:
            self.app.modals.show_info("Run Python", "Open an environment first.")
            return None
        script_raw = self.script_path.strip().strip('"')
        if not script_raw:
            self.app.modals.show_info("Run Python", "Choose or enter a Python script path.")
            return None
        script = Path(os.path.expanduser(script_raw))
        if not script.is_absolute():
            base = Path(self.cwd_path.strip() or self.workspace.root)
            script = base / script
        try:
            script = script.resolve()
        except OSError:
            script = script.absolute()
        if not script.is_file():
            self.app.modals.show_error("Script not found", f"Script not found:\n{script}")
            return None
        cwd_raw = self.cwd_path.strip().strip('"')
        cwd = Path(os.path.expanduser(cwd_raw)) if cwd_raw else script.parent
        if not cwd.is_absolute():
            cwd = (self.workspace.root / cwd).resolve()
        if not cwd.is_dir():
            self.app.modals.show_error(
                "Working directory not found", f"Directory not found:\n{cwd}"
            )
            return None
        return script, cwd

    def _run(self, terminal: bool) -> None:
        validated = self._validate()
        if not validated:
            return
        script, cwd = validated
        self.app.run_python_program(
            script=script,
            args_text=self.args_text,
            cwd=cwd,
            terminal=terminal,
        )

    def _on_script_picked(self, path: str) -> None:
        self.script_path = path
        cur_cwd = self.cwd_path.strip()
        if not cur_cwd or cur_cwd == self._auto_cwd:
            self.cwd_path = str(Path(path).parent)
            self._auto_cwd = self.cwd_path

    def render(self) -> None:
        c = self.app.theme.colors
        ws = self.workspace

        imgui.text_unformatted(i18n.t("Run Python"))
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
                i18n.translate_dynamic(
                    f"Base-dependency view: Python still runs in {self.env_name}"
                ),
            )
        imgui.separator()
        imgui.spacing()

        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if imgui.begin_child(
            "##py_form",
            ImVec2(0, 0),
            imgui.ChildFlags_.borders | imgui.ChildFlags_.auto_resize_y,
            no_scroll,
        ):
            imgui.text_colored(c["muted"], i18n.t("Program"))
            imgui.separator()
            imgui.spacing()

            # Script path
            imgui.text_colored(c["muted"], i18n.t("Script path"))
            imgui.same_line(140)
            imgui.set_next_item_width(-220)
            _, self.script_path = imgui.input_text("##py_script", self.script_path)
            imgui.same_line()
            if imgui.button(f"{i18n.t('Browse…')}##py_browse_s"):
                initial = (
                    str(Path(self.script_path).parent)
                    if self.script_path.strip()
                    else str(Path.home())
                )
                self.app.file_dialogs.open_file(
                    i18n.t("Choose Python script"),
                    initial,
                    ["Python script", "*.py", "All files", "*"],
                    self._on_script_picked,
                )
            imgui.same_line()
            if imgui.button(f"{i18n.t('Open Folder')}##py_open_s"):
                if self.script_path.strip():
                    self.app.open_path(str(Path(self.script_path.strip()).parent))
                else:
                    self.app.modals.show_info("Open Folder", "Specify a script first.")

            # Arguments
            imgui.text_colored(c["muted"], i18n.t("Arguments"))
            imgui.same_line(140)
            imgui.set_next_item_width(-10)
            _, self.args_text = imgui.input_text("##py_args", self.args_text)
            imgui.indent(140)
            imgui.text_colored(
                c["muted"],
                i18n.t(
                    "Use Windows command-line quoting; wrap paths containing spaces in double quotes."
                ),
            )
            imgui.unindent(140)

            # Working directory
            imgui.text_colored(c["muted"], i18n.t("Working directory"))
            imgui.same_line(140)
            imgui.set_next_item_width(-250)
            _, self.cwd_path = imgui.input_text("##py_cwd", self.cwd_path)
            imgui.same_line()
            if imgui.button(f"{i18n.t('Browse…')}##py_browse_c"):
                initial = self.cwd_path.strip() or str(Path.home())
                self.app.file_dialogs.select_folder(
                    i18n.t("Choose working directory"),
                    initial,
                    lambda p: (setattr(self, "cwd_path", p), setattr(self, "_auto_cwd", "")),
                )
            imgui.same_line()
            if imgui.button(i18n.t("Use Script Folder")):
                if self.script_path.strip():
                    self.cwd_path = str(Path(self.script_path.strip()).parent)
                    self._auto_cwd = self.cwd_path

            # Environment
            imgui.text_colored(c["muted"], i18n.t("Environment"))
            imgui.same_line(140)
            imgui.text_unformatted(self.env_name or "—")
        imgui.end_child()

        imgui.spacing()
        imgui.text_colored(c["muted"], i18n.t("Command Preview"))
        self.app.fonts.push_mono()
        imgui.input_text_multiline(
            "##py_preview",
            self._preview_text(),
            ImVec2(-1, 64),
            imgui.InputTextFlags_.read_only,
        )
        imgui.pop_font()

        imgui.spacing()
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Run"), ImVec2(96, 0)):
                self._run(terminal=False)
        imgui.same_line()
        if imgui.button(i18n.t("Run in Terminal")):
            self._run(terminal=True)
        imgui.same_line()
        if imgui.button(i18n.t("Clear Form")):
            self.script_path = ""
            self.args_text = ""
            self.cwd_path = ""
            self._auto_cwd = ""

        if self.status_text:
            imgui.spacing()
            imgui.text_colored(
                c["danger"] if self.status_danger else c["muted"],
                self.status_text,
            )

        imgui.spacing()
        imgui.text_colored(
            c["muted"],
            i18n.t(
                "Tip: runs appear under “Python Programs” on the left with their saved arguments."
            ),
        )
