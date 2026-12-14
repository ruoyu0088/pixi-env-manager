"""Form-based Pixi Command Center plus manual command line for ImGui UI."""

from __future__ import annotations

import webbrowser
from typing import Any, Dict, List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..command_specs import CommandSpec, FieldSpec, build_command_args, command_specs
from ..util import split_user_args
from .theme import copy_text, tooltip


class ImGuiCommandsTab:
    def __init__(self, app) -> None:
        self.app = app
        self.specs: List[CommandSpec] = command_specs()
        self.spec_by_key: Dict[str, CommandSpec] = {s.key: s for s in self.specs}
        self.current_spec: CommandSpec = self.specs[0]
        self.values: Dict[str, Any] = {}
        self.shared_environment: Optional[str] = None
        self._help_cache: Dict[str, str] = {}
        self._help_text: str = ""
        self._help_request = 0
        self.manual_cmd = ""

        # Group specs preserving order
        self.groups: List[str] = []
        self.specs_by_group: Dict[str, List[CommandSpec]] = {}
        for spec in self.specs:
            if spec.group not in self.specs_by_group:
                self.groups.append(spec.group)
                self.specs_by_group[spec.group] = []
            self.specs_by_group[spec.group].append(spec)

        self._select_spec(self.specs[0])

    def set_context_environment(self, env_name: str) -> None:
        self.shared_environment = env_name or None
        for fld in self.current_spec.fields:
            if fld.kind == "env":
                self.values[fld.key] = self._default_env_value()

    def refresh_context(self) -> None:
        for fld in self.current_spec.fields:
            if fld.kind == "env":
                self.values[fld.key] = self._default_env_value()

    def _default_env_value(self) -> str:
        if self.app.base_mode:
            return ""
        return self.shared_environment or self.app.environment or ""

    def _select_spec(self, spec: CommandSpec) -> None:
        self.current_spec = spec
        self.values = {}
        for fld in spec.fields:
            if fld.kind == "check":
                self.values[fld.key] = bool(fld.default)
            elif fld.kind == "env":
                self.values[fld.key] = self._default_env_value()
            elif fld.kind == "platform":
                self.values[fld.key] = str(fld.default or "")
            else:
                self.values[fld.key] = str(fld.default or "")
        self._load_help(spec)

    def _load_help(self, spec: CommandSpec) -> None:
        if spec.key in self._help_cache:
            self._help_text = self._help_cache[spec.key]
            return
        self._help_text = i18n.t("Loading pixi --help…")
        self._help_request += 1
        req = self._help_request

        def _done(text: str) -> None:
            self._help_cache[spec.key] = text
            if req == self._help_request:
                self._help_text = text

        self.app.help_async(list(spec.help_args), _done)

    def _env_choices(self) -> List[str]:
        ws = self.app.workspace
        names = list(ws.env_names) if ws else []
        return [""] + names

    def _platform_choices(self) -> List[str]:
        base = ["", "win-64", "linux-64", "linux-aarch64", "osx-arm64", "osx-64"]
        ws = self.app.workspace
        if ws and ws.platform and ws.platform not in base:
            base.insert(1, ws.platform)
        return base

    def _task_choices(self) -> List[str]:
        ws = self.app.workspace
        env = self.app.environment
        if not ws or not env:
            return [""]
        return [""] + [t.name for t in ws.tasks_for_env(env)]

    def _build_args(self) -> tuple[List[str], str]:
        return build_command_args(self.current_spec, self.values)

    def _preview_text(self) -> str:
        args, err = self._build_args()
        if err:
            return f"({i18n.translate_dynamic(err)})"
        return self.app.preview_pixi_command(args, use_manifest=self.current_spec.use_manifest)

    def _run_current(self) -> None:
        args, err = self._build_args()
        if err:
            self.app.modals.show_info("Command Center", err)
            return
        if self.current_spec.terminal:
            self.app.open_pixi_terminal(
                args,
                title=f"Pixi: {self.current_spec.title}",
                use_manifest=self.current_spec.use_manifest,
            )
            return
        self.app.run_pixi_command(
            args,
            title=self.current_spec.title,
            refresh=self.current_spec.refresh,
            dangerous=self.current_spec.dangerous,
            use_manifest=self.current_spec.use_manifest,
        )

    def _run_manual(self) -> None:
        raw = self.manual_cmd.strip()
        if not raw:
            return
        tokens = split_user_args(raw)
        if not tokens:
            return
        if tokens[0].lower() in ("pixi", "pixi.exe"):
            tokens = tokens[1:]
        if not tokens:
            return
        self.app.state.add_command_history(raw)
        self.app.run_pixi_command(
            tokens,
            title=f"pixi {tokens[0]}",
            refresh=True,
            dangerous=False,
            use_manifest=True,
        )

    def render(self) -> None:
        c = self.app.theme.colors
        spec = self.current_spec

        # Header
        imgui.text_unformatted(i18n.t("Command Center"))
        imgui.same_line()
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Run")):
                self._run_current()
        imgui.same_line()
        if imgui.button(i18n.t("Copy Command")):
            copy_text(self._preview_text())
        imgui.same_line()
        if imgui.button(i18n.t("Pixi CLI Docs")):
            webbrowser.open("https://pixi.sh/latest/reference/cli/")
        imgui.separator()

        avail = imgui.get_content_region_avail()
        manual_h = 74.0
        body_h = max(160.0, avail.y - manual_h - 8.0)

        # Left command tree
        left_w = 210.0
        if imgui.begin_child("##cmd_tree", ImVec2(left_w, body_h), imgui.ChildFlags_.borders):
            for group in self.groups:
                if imgui.tree_node_ex(
                    i18n.t(group),
                    imgui.TreeNodeFlags_.default_open | imgui.TreeNodeFlags_.span_avail_width,
                ):
                    for item in self.specs_by_group[group]:
                        selected = item.key == spec.key
                        if imgui.selectable(f"{i18n.t(item.title)}##spec_{item.key}", selected)[0]:
                            self._select_spec(item)
                    imgui.tree_pop()
        imgui.end_child()

        imgui.same_line()

        # Right side: form + help + preview
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if imgui.begin_child("##cmd_right", ImVec2(0, body_h), imgui.ChildFlags_.none, no_scroll):
            imgui.text_unformatted(i18n.t(spec.title))
            if spec.summary:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(c["muted"], i18n.t(spec.summary))
                imgui.pop_text_wrap_pos()
            imgui.spacing()

            r_avail = imgui.get_content_region_avail()
            preview_h = 62.0
            mid_h = max(100.0, r_avail.y - preview_h - 24.0)
            form_w = max(260.0, r_avail.x * 0.56)

            # Form pane
            if imgui.begin_child("##cmd_form", ImVec2(form_w, mid_h), imgui.ChildFlags_.borders):
                for fld in spec.fields:
                    self._render_field(fld)
            imgui.end_child()

            imgui.same_line()

            # Help pane
            if imgui.begin_child("##cmd_help", ImVec2(0, mid_h), imgui.ChildFlags_.borders):
                imgui.text_colored(c["muted"], "pixi --help")
                imgui.separator()
                self.app.fonts.push_mono()
                imgui.input_text_multiline(
                    "##cmd_help_text",
                    self._help_text,
                    ImVec2(-1, -1),
                    imgui.InputTextFlags_.read_only,
                )
                imgui.pop_font()
            imgui.end_child()

            # Preview
            imgui.text_colored(c["muted"], i18n.t("Command Preview"))
            self.app.fonts.push_mono()
            imgui.input_text_multiline(
                "##cmd_preview",
                self._preview_text(),
                ImVec2(-1, preview_h - 10),
                imgui.InputTextFlags_.read_only,
            )
            imgui.pop_font()
        imgui.end_child()

        # Bottom manual command line
        imgui.spacing()
        if imgui.begin_child("##cmd_manual", ImVec2(0, manual_h), imgui.ChildFlags_.borders, no_scroll):
            imgui.text_colored(c["muted"], i18n.t("Manual Command Line"))
            imgui.same_line()
            history = self.app.state.get_setting("command_history", []) or []
            if history:
                if imgui.small_button(i18n.t("History ▾").replace("▾", "").strip()):
                    imgui.open_popup("##cmd_hist_popup")
                if imgui.begin_popup("##cmd_hist_popup"):
                    for idx, item in enumerate(history[:20]):
                        if imgui.menu_item_simple(f"{item}##h_{idx}"):
                            self.manual_cmd = str(item)
                    imgui.end_popup()

            imgui.set_next_item_width(-175)
            self.app.fonts.push_mono()
            submitted, self.manual_cmd = imgui.input_text_with_hint(
                "##manual_in",
                "add numpy --feature dev",
                self.manual_cmd,
                imgui.InputTextFlags_.enter_returns_true,
            )
            imgui.pop_font()
            imgui.same_line()
            with self.app.theme.accent_button():
                if imgui.button(f"{i18n.t('Run')}##manual_run", ImVec2(74, 0)) or submitted:
                    self._run_manual()
            imgui.same_line()
            if imgui.button(f"{i18n.t('Copy')}##manual_cp", ImVec2(74, 0)):
                copy_text("pixi " + self.manual_cmd.strip())
        imgui.end_child()

    def _render_field(self, fld: FieldSpec) -> None:
        c = self.app.theme.colors
        label = i18n.t(fld.label)
        if fld.required:
            label += " *"

        if fld.kind == "check":
            val = bool(self.values.get(fld.key, False))
            _, new_val = imgui.checkbox(f"{label}##f_{fld.key}", val)
            self.values[fld.key] = new_val
            if fld.help:
                tooltip(i18n.t(fld.help))
            return

        imgui.text_unformatted(label)
        if fld.help:
            imgui.same_line()
            imgui.text_colored(c["muted"], "(?)")
            tooltip(i18n.t(fld.help))

        imgui.set_next_item_width(-10)
        cur = str(self.values.get(fld.key, ""))
        if fld.kind in ("combo", "env", "platform", "task"):
            if fld.kind == "env":
                choices = self._env_choices()
            elif fld.kind == "platform":
                choices = self._platform_choices()
            elif fld.kind == "task":
                choices = self._task_choices()
            else:
                choices = list(fld.values)
            display_choices = [
                i18n.t("(default / none)") if item == "" else item for item in choices
            ]
            idx = choices.index(cur) if cur in choices else 0
            changed, new_idx = imgui.combo(f"##f_{fld.key}", idx, display_choices)
            if changed and 0 <= new_idx < len(choices):
                self.values[fld.key] = choices[new_idx]
                if fld.kind == "env":
                    self.shared_environment = choices[new_idx] or None
        else:
            _, new_val = imgui.input_text(f"##f_{fld.key}", cur)
            self.values[fld.key] = new_val
        imgui.spacing()
