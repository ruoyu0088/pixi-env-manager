"""ImGui modal dialogs: message/confirm, open/new workspace, add/remove env, task args, settings & fonts."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..local_packages import build_add_local_args, inspect_local_package_dir
from ..models import manifest_for_path
from ..util import shorten_path, truncate_text
from ..workspace_init import build_init_args, default_platform
from .theme import copy_text

PLATFORMS = [
    "win-64",
    "linux-64",
    "linux-aarch64",
    "osx-arm64",
    "osx-64",
]


@dataclass
class _MessageState:
    kind: str  # "info" | "error" | "confirm" | "yes_no_cancel"
    title: str
    message: str
    details: str = ""
    on_yes: Optional[Callable[[], None]] = None
    on_no: Optional[Callable[[], None]] = None
    on_cancel: Optional[Callable[[], None]] = None
    yes_label: str = "OK"
    danger: bool = False


class ModalManager:
    """Centralized modal dialog controller for the ImGui desktop UI."""

    def __init__(self, app) -> None:
        self.app = app
        self._msg_queue: List[_MessageState] = []
        self._active_msg: Optional[_MessageState] = None
        self._msg_needs_open = False

        # Open Environment modal state
        self._open_env_visible = False
        self._open_env_needs_open = False
        self._open_env_path = ""
        self._open_env_error = ""

        # New Workspace modal state
        self._new_ws_visible = False
        self._new_ws_needs_open = False
        self._new_ws_dir = ""
        self._new_ws_name = ""
        self._new_ws_channels = "conda-forge"
        self._new_ws_platforms: Dict[str, bool] = {}
        self._new_ws_pyproject = False
        self._new_ws_no_links = False
        self._new_ws_error = ""

        # Add Environment modal state
        self._add_env_visible = False
        self._add_env_needs_open = False
        self._add_env_name = ""
        self._add_env_solve_group = ""
        self._add_env_features: List[str] = []
        self._add_env_selected_features: Dict[str, bool] = {}
        self._add_env_existing: List[str] = []
        self._add_env_use_default = True
        self._add_env_install = True
        self._add_env_error = ""

        # Remove Environment modal state
        self._rm_env_visible = False
        self._rm_env_needs_open = False
        self._rm_env_name = ""
        self._rm_env_has_dir = False
        self._rm_env_cleanup = False

        # Task Args modal state
        self._task_args_visible = False
        self._task_args_needs_open = False
        self._task_args_task = None
        self._task_args_text = ""

        # Install Local Package modal state
        self._local_pkg_visible = False
        self._local_pkg_needs_open = False
        self._local_pkg_path = ""
        self._local_pkg_name = ""
        self._local_pkg_editable = True
        self._local_pkg_absolute = True
        self._local_pkg_features: List[str] = ["default"]
        self._local_pkg_feature_idx = 0
        self._local_pkg_detected_info = ""
        self._local_pkg_detected_ok = False
        self._local_pkg_last_inspected = ""
        self._local_pkg_error = ""

        # Settings modal state
        self._settings_visible = False
        self._settings_needs_open = False
        self._set_pixi_path = ""
        self._set_theme = "light"
        self._set_language = "zh"
        self._set_terminal = ""
        self._set_max_lines = 50000
        self._set_clear_history = False
        self._set_ui_font = ""
        self._set_ui_font_size = 16
        self._set_mono_font = ""
        self._set_mono_font_size = 15
        self._set_ui_font_search = ""
        self._set_mono_font_search = ""
        self._set_mono_only_hint = False
        self._set_error = ""
        self._settings_active_tab = "general"

    # ------------------------------------------------------------------
    # Public openers
    # ------------------------------------------------------------------
    def show_info(self, title: str, message: str, details: str = "") -> None:
        self._enqueue_msg(
            _MessageState(
                kind="info",
                title=i18n.translate_dynamic(title),
                message=i18n.translate_dynamic(message),
                details=details,
            )
        )

    def show_error(self, title: str, message: str, details: str = "") -> None:
        self._enqueue_msg(
            _MessageState(
                kind="error",
                title=i18n.translate_dynamic(title),
                message=i18n.translate_dynamic(message),
                details=details,
            )
        )

    def show_confirm(
        self,
        title: str,
        message: str,
        on_yes: Callable[[], None],
        on_no: Optional[Callable[[], None]] = None,
        yes_label: str = "Yes",
        danger: bool = False,
    ) -> None:
        self._enqueue_msg(
            _MessageState(
                kind="confirm",
                title=i18n.translate_dynamic(title),
                message=i18n.translate_dynamic(message),
                on_yes=on_yes,
                on_no=on_no,
                yes_label=yes_label,
                danger=danger,
            )
        )

    def show_yes_no_cancel(
        self,
        title: str,
        message: str,
        on_yes: Callable[[], None],
        on_no: Callable[[], None],
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        self._enqueue_msg(
            _MessageState(
                kind="yes_no_cancel",
                title=i18n.translate_dynamic(title),
                message=i18n.translate_dynamic(message),
                on_yes=on_yes,
                on_no=on_no,
                on_cancel=on_cancel,
            )
        )

    def _enqueue_msg(self, state: _MessageState) -> None:
        if self._active_msg is None:
            self._active_msg = state
            self._msg_needs_open = True
        else:
            self._msg_queue.append(state)

    def open_environment(self, initial_dir: str = "") -> None:
        self._open_env_path = initial_dir or ""
        self._open_env_error = ""
        self._open_env_visible = True
        self._open_env_needs_open = True

    def open_new_workspace(self, initial_dir: str = "") -> None:
        self._new_ws_dir = initial_dir or ""
        self._new_ws_name = ""
        self._new_ws_channels = "conda-forge"
        cur_plat = default_platform()
        self._new_ws_platforms = {p: (p == cur_plat) for p in PLATFORMS}
        self._new_ws_pyproject = False
        self._new_ws_no_links = False
        self._new_ws_error = ""
        self._new_ws_visible = True
        self._new_ws_needs_open = True

    def open_add_environment(
        self, existing_names: List[str], features: List[str]
    ) -> None:
        self._add_env_name = ""
        self._add_env_solve_group = ""
        self._add_env_existing = list(existing_names)
        self._add_env_features = [f for f in features if f != "default"]
        self._add_env_selected_features = {f: False for f in self._add_env_features}
        self._add_env_use_default = True
        self._add_env_install = True
        self._add_env_error = ""
        self._add_env_visible = True
        self._add_env_needs_open = True

    def open_remove_environment(self, name: str, has_directory: bool) -> None:
        self._rm_env_name = name
        self._rm_env_has_dir = has_directory
        self._rm_env_cleanup = False
        self._rm_env_visible = True
        self._rm_env_needs_open = True

    def open_task_args(self, task) -> None:
        self._task_args_task = task
        self._task_args_text = ""
        self._task_args_visible = True
        self._task_args_needs_open = True

    def open_install_local_package(
        self,
        *,
        initial_path: str = "",
        initial_name: str = "",
        features: Optional[List[str]] = None,
    ) -> None:
        self._local_pkg_path = (initial_path or "").strip()
        self._local_pkg_name = (initial_name or "").strip()
        self._local_pkg_editable = True
        self._local_pkg_absolute = True
        feats = ["default"]
        for f in features or []:
            if f and f not in feats:
                feats.append(f)
        self._local_pkg_features = feats
        self._local_pkg_feature_idx = 0
        self._local_pkg_detected_info = ""
        self._local_pkg_detected_ok = False
        self._local_pkg_last_inspected = ""
        self._local_pkg_error = ""
        if self._local_pkg_path:
            self._inspect_local_pkg_dir(self._local_pkg_path, overwrite_name=not bool(self._local_pkg_name))
        self._local_pkg_visible = True
        self._local_pkg_needs_open = True

    def _inspect_local_pkg_dir(self, path_text: str, overwrite_name: bool = True) -> None:
        raw = (path_text or "").strip().strip('"')
        self._local_pkg_last_inspected = raw
        self._local_pkg_detected_info = ""
        self._local_pkg_detected_ok = False
        if not raw:
            return
        folder = Path(os.path.expanduser(raw))
        if not folder.is_dir():
            return
        info = inspect_local_package_dir(folder)
        if info.valid:
            self._local_pkg_detected_ok = True
            ver = f" {info.version}" if info.version else ""
            self._local_pkg_detected_info = f"{info.manifest_file}: {info.name}{ver}"
            if overwrite_name or not self._local_pkg_name.strip():
                self._local_pkg_name = info.name
        else:
            self._local_pkg_detected_ok = False
            self._local_pkg_detected_info = i18n.t(
                "No pyproject.toml / setup.py / setup.cfg found in this folder."
            )
            if overwrite_name and not self._local_pkg_name.strip():
                self._local_pkg_name = folder.name

    def open_settings(self) -> None:
        st = self.app.state
        self._set_pixi_path = str(st.get_setting("pixi_path", "") or "")
        self._set_theme = str(st.get_setting("theme", "light") or "light")
        self._set_language = str(st.get_setting("language", "zh") or "zh")
        self._set_terminal = str(st.get_setting("terminal", "") or "")
        try:
            self._set_max_lines = int(st.get_setting("console_max_lines", 50000) or 50000)
        except (TypeError, ValueError):
            self._set_max_lines = 50000
        self._set_clear_history = False
        self._set_ui_font = str(st.get_setting("imgui_ui_font", "") or "")
        self._set_ui_font_size = int(self.app.fonts.ui_font_size)
        self._set_mono_font = str(st.get_setting("imgui_mono_font", "") or "")
        self._set_mono_font_size = int(self.app.fonts.mono_font_size)
        self._set_ui_font_search = ""
        self._set_mono_font_search = ""
        self._set_error = ""
        self._settings_visible = True
        self._settings_needs_open = True

    # ------------------------------------------------------------------
    # Per-frame render
    # ------------------------------------------------------------------
    def render(self) -> None:
        self._render_open_env()
        self._render_new_workspace()
        self._render_add_env()
        self._render_remove_env()
        self._render_task_args()
        self._render_install_local()
        self._render_settings()
        self._render_message()

    def _center_next_window(self, width: float, height: float = 0.0) -> None:
        vp = imgui.get_main_viewport()
        cx = vp.pos.x + vp.size.x * 0.5
        cy = vp.pos.y + vp.size.y * 0.5
        imgui.set_next_window_pos(ImVec2(cx, cy), imgui.Cond_.appearing, ImVec2(0.5, 0.5))
        if height > 0:
            imgui.set_next_window_size(ImVec2(width, height), imgui.Cond_.appearing)
        else:
            imgui.set_next_window_size(ImVec2(width, 0), imgui.Cond_.appearing)

    # ------------------------------------------------------------------
    # Generic Message / Confirm / Details dialog
    # ------------------------------------------------------------------
    def _render_message(self) -> None:
        msg = self._active_msg
        if msg is None:
            return
        popup_id = f"{msg.title}###MessageModal"
        if self._msg_needs_open:
            imgui.open_popup(popup_id)
            self._msg_needs_open = False
        self._center_next_window(560 if msg.details else 460)
        flags = imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        opened, _ = imgui.begin_popup_modal(popup_id, None, flags)
        if not opened:
            return

        if msg.kind == "error":
            imgui.text_colored(self.app.theme.colors["danger"], msg.title)
            imgui.separator()

        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + (520 if msg.details else 420))
        imgui.text_unformatted(msg.message)
        imgui.pop_text_wrap_pos()

        if msg.details:
            imgui.spacing()
            self.app.fonts.push_mono()
            imgui.input_text_multiline(
                "##msg_details",
                msg.details,
                ImVec2(530, 180),
                imgui.InputTextFlags_.read_only,
            )
            imgui.pop_font()

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        close_now = False
        callback: Optional[Callable[[], None]] = None

        if msg.details:
            if imgui.button(i18n.t("Copy Details")):
                copy_text(msg.message + "\n\n" + msg.details)
            imgui.same_line()

        if msg.kind in ("info", "error"):
            with self.app.theme.accent_button():
                if imgui.button(i18n.t("OK"), ImVec2(90, 0)):
                    close_now = True
        elif msg.kind == "confirm":
            ctx = self.app.theme.danger_button() if msg.danger else self.app.theme.accent_button()
            with ctx:
                if imgui.button(i18n.t(msg.yes_label), ImVec2(100, 0)):
                    callback = msg.on_yes
                    close_now = True
            imgui.same_line()
            if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
                callback = msg.on_no
                close_now = True
        elif msg.kind == "yes_no_cancel":
            with self.app.theme.accent_button():
                if imgui.button(i18n.t("Save"), ImVec2(90, 0)):
                    callback = msg.on_yes
                    close_now = True
            imgui.same_line()
            if imgui.button(i18n.t("Discard"), ImVec2(90, 0)):
                callback = msg.on_no
                close_now = True
            imgui.same_line()
            if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
                callback = msg.on_cancel
                close_now = True

        if close_now or imgui.is_key_pressed(imgui.Key.escape):
            imgui.close_current_popup()
            self._active_msg = self._msg_queue.pop(0) if self._msg_queue else None
            if self._active_msg is not None:
                self._msg_needs_open = True

        imgui.end_popup()
        if callback is not None:
            callback()

    # ------------------------------------------------------------------
    # Open Environment
    # ------------------------------------------------------------------
    def _render_open_env(self) -> None:
        if not self._open_env_visible:
            return
        popup_id = f"{i18n.t('Open Environment')}###OpenEnvModal"
        if self._open_env_needs_open:
            imgui.open_popup(popup_id)
            self._open_env_needs_open = False
        self._center_next_window(620)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._open_env_visible = False
            return
        if not keep:
            self._open_env_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        imgui.text_unformatted(i18n.t("Choose a pixi.toml / pyproject.toml file or workspace folder"))
        imgui.spacing()

        imgui.set_next_item_width(400)
        _, self._open_env_path = imgui.input_text("##open_env_path", self._open_env_path)
        imgui.same_line()
        if imgui.button(i18n.t("Browse File…")):
            start = self._open_env_path or str(self.app.state.get_setting("last_open_dir", "") or Path.home())
            self.app.file_dialogs.open_file(
                i18n.t("Choose pixi.toml or pyproject.toml"),
                start,
                ["Pixi manifest", "pixi.toml pyproject.toml", "All files", "*"],
                lambda p: setattr(self, "_open_env_path", p),
            )
        imgui.same_line()
        if imgui.button(i18n.t("Browse Folder…")):
            start = self._open_env_path or str(self.app.state.get_setting("last_open_dir", "") or Path.home())
            self.app.file_dialogs.select_folder(
                i18n.t("Choose Pixi workspace folder"),
                start,
                lambda p: setattr(self, "_open_env_path", p),
            )

        if self._open_env_error:
            imgui.text_colored(self.app.theme.colors["danger"], self._open_env_error)

        recent = self.app.state.recent(8)
        if recent:
            imgui.spacing()
            imgui.separator()
            imgui.text_colored(self.app.theme.colors["muted"], i18n.t("Recent"))
            if imgui.begin_child("##open_recent_list", ImVec2(590, 140), imgui.ChildFlags_.borders):
                for idx, item in enumerate(recent):
                    manifest = str(item.get("manifest") or "")
                    env = str(item.get("environment") or "")
                    name = str(item.get("name") or Path(manifest).parent.name)
                    label = f"{truncate_text(name, 26)} [{env}]  —  {shorten_path(manifest, 46)}##rec_{idx}"
                    if imgui.selectable(label, False)[0]:
                        self._open_env_visible = False
                        imgui.close_current_popup()
                        self.app.open_recent(manifest, env)
                        break
            imgui.end_child()

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        if imgui.button(i18n.t("New Workspace…")):
            self._open_env_visible = False
            imgui.close_current_popup()
            self.open_new_workspace(self._open_env_path)
        imgui.same_line()
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Open"), ImVec2(90, 0)):
                raw = self._open_env_path.strip().strip('"')
                if not raw:
                    self._open_env_error = i18n.t("Select a manifest file or workspace folder.")
                else:
                    target = Path(os.path.expanduser(raw))
                    manifest = manifest_for_path(target)
                    if manifest is None:
                        self._open_env_error = i18n.t("No pixi.toml or pyproject.toml found at that path.")
                    else:
                        self.app.state.set_setting("last_open_dir", str(manifest.parent))
                        self._open_env_visible = False
                        imgui.close_current_popup()
                        self.app.open_environment(manifest)
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._open_env_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    # ------------------------------------------------------------------
    # New Workspace
    # ------------------------------------------------------------------
    def _render_new_workspace(self) -> None:
        if not self._new_ws_visible:
            return
        popup_id = f"{i18n.t('New Workspace')}###NewWsModal"
        if self._new_ws_needs_open:
            imgui.open_popup(popup_id)
            self._new_ws_needs_open = False
        self._center_next_window(640)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._new_ws_visible = False
            return
        if not keep:
            self._new_ws_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        imgui.text_unformatted(i18n.t("Workspace directory"))
        imgui.set_next_item_width(480)
        _, self._new_ws_dir = imgui.input_text("##new_ws_dir", self._new_ws_dir)
        imgui.same_line()
        if imgui.button(i18n.t("Browse…")):
            start = self._new_ws_dir or str(self.app.state.get_setting("last_open_dir", "") or Path.home())
            self.app.file_dialogs.select_folder(
                i18n.t("Choose folder for new workspace"),
                start,
                lambda p: setattr(self, "_new_ws_dir", p),
            )

        imgui.spacing()
        imgui.text_unformatted(i18n.t("Workspace name (optional)"))
        imgui.set_next_item_width(360)
        _, self._new_ws_name = imgui.input_text("##new_ws_name", self._new_ws_name)

        imgui.spacing()
        imgui.text_unformatted(i18n.t("Channels (comma or space separated)"))
        imgui.set_next_item_width(480)
        _, self._new_ws_channels = imgui.input_text("##new_ws_channels", self._new_ws_channels)

        imgui.spacing()
        imgui.text_unformatted(i18n.t("Platforms"))
        for idx, plat in enumerate(PLATFORMS):
            if idx > 0:
                imgui.same_line()
            _, self._new_ws_platforms[plat] = imgui.checkbox(plat, self._new_ws_platforms.get(plat, False))

        imgui.spacing()
        _, self._new_ws_pyproject = imgui.checkbox(
            i18n.t("Use pyproject.toml format"), self._new_ws_pyproject
        )
        _, self._new_ws_no_links = imgui.checkbox(
            i18n.t("No file links for all environments in this workspace"),
            self._new_ws_no_links,
        )

        # Command preview
        channels = [c.strip() for c in self._new_ws_channels.replace(",", " ").split() if c.strip()]
        platforms = [p for p, checked in self._new_ws_platforms.items() if checked]
        target_dir = Path(self._new_ws_dir.strip() or ".")
        if self._new_ws_name.strip():
            target_dir = target_dir / self._new_ws_name.strip()
        try:
            args = build_init_args(
                target_dir,
                channels=channels or ["conda-forge"],
                platforms=platforms or [default_platform()],
                pyproject=self._new_ws_pyproject,
            )
            preview = self.app.pixi.command_line(args)
        except Exception as exc:
            preview = str(exc)

        imgui.spacing()
        imgui.text_colored(self.app.theme.colors["muted"], i18n.t("Command Preview"))
        self.app.fonts.push_mono()
        imgui.input_text_multiline(
            "##new_ws_preview",
            preview,
            ImVec2(600, 56),
            imgui.InputTextFlags_.read_only,
        )
        imgui.pop_font()

        if self._new_ws_error:
            imgui.text_colored(self.app.theme.colors["danger"], self._new_ws_error)

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Create"), ImVec2(100, 0)):
                raw_dir = self._new_ws_dir.strip().strip('"')
                if not raw_dir:
                    self._new_ws_error = i18n.t("Please choose a workspace directory.")
                else:
                    folder = Path(os.path.expanduser(raw_dir))
                    if self._new_ws_name.strip():
                        folder = folder / self._new_ws_name.strip()
                    self._new_ws_visible = False
                    imgui.close_current_popup()
                    self.app.create_new_workspace(
                        folder,
                        channels=channels or ["conda-forge"],
                        platforms=platforms or [default_platform()],
                        pyproject=self._new_ws_pyproject,
                        no_links=self._new_ws_no_links,
                    )
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._new_ws_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    # ------------------------------------------------------------------
    # Add Environment
    # ------------------------------------------------------------------
    def _render_add_env(self) -> None:
        if not self._add_env_visible:
            return
        popup_id = f"{i18n.t('Add Environment')}###AddEnvModal"
        if self._add_env_needs_open:
            imgui.open_popup(popup_id)
            self._add_env_needs_open = False
        self._center_next_window(500)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._add_env_visible = False
            return
        if not keep:
            self._add_env_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        imgui.text_unformatted(i18n.t("Environment name"))
        imgui.set_next_item_width(460)
        _, self._add_env_name = imgui.input_text("##add_env_name", self._add_env_name)

        imgui.spacing()
        imgui.text_unformatted(i18n.t("Solve group (optional)"))
        imgui.set_next_item_width(460)
        _, self._add_env_solve_group = imgui.input_text("##add_env_sg", self._add_env_solve_group)

        if self._add_env_features:
            imgui.spacing()
            imgui.text_unformatted(i18n.t("Features"))
            if imgui.begin_child("##add_env_feats", ImVec2(460, 110), imgui.ChildFlags_.borders):
                for feat in self._add_env_features:
                    _, self._add_env_selected_features[feat] = imgui.checkbox(
                        feat, self._add_env_selected_features.get(feat, False)
                    )
            imgui.end_child()

        imgui.spacing()
        _, self._add_env_use_default = imgui.checkbox(
            i18n.t("Include default feature"), self._add_env_use_default
        )
        _, self._add_env_install = imgui.checkbox(
            i18n.t("Install environment after adding"), self._add_env_install
        )

        if self._add_env_error:
            imgui.text_colored(self.app.theme.colors["danger"], self._add_env_error)

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Add"), ImVec2(90, 0)):
                name = self._add_env_name.strip()
                if not name:
                    self._add_env_error = i18n.t("Enter an environment name.")
                elif name in self._add_env_existing:
                    self._add_env_error = i18n.t("An environment with this name already exists.")
                else:
                    feats = [f for f, v in self._add_env_selected_features.items() if v]
                    self._add_env_visible = False
                    imgui.close_current_popup()
                    self.app.execute_add_environment(
                        name=name,
                        features=feats,
                        solve_group=self._add_env_solve_group.strip(),
                        use_default=self._add_env_use_default,
                        install=self._add_env_install,
                    )
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._add_env_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    # ------------------------------------------------------------------
    # Remove Environment
    # ------------------------------------------------------------------
    def _render_remove_env(self) -> None:
        if not self._rm_env_visible:
            return
        popup_id = f"{i18n.t('Delete Environment')}###RemoveEnvModal"
        if self._rm_env_needs_open:
            imgui.open_popup(popup_id)
            self._rm_env_needs_open = False
        self._center_next_window(500)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._rm_env_visible = False
            return
        if not keep:
            self._rm_env_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + 460)
        imgui.text_unformatted(
            i18n.translate_dynamic(f"Delete environment “{self._rm_env_name}” from the manifest?")
        )
        imgui.text_colored(
            self.app.theme.colors["muted"],
            i18n.t("This modifies pixi.toml / pyproject.toml but does not update the lock file automatically."),
        )
        imgui.pop_text_wrap_pos()

        imgui.spacing()
        imgui.begin_disabled(not self._rm_env_has_dir)
        _, self._rm_env_cleanup = imgui.checkbox(
            i18n.t("Also clean the installed environment directory (pixi clean)"),
            self._rm_env_cleanup,
        )
        imgui.end_disabled()
        if not self._rm_env_has_dir:
            imgui.text_colored(
                self.app.theme.colors["muted"],
                i18n.t("This environment has no installed .pixi directory."),
            )

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        with self.app.theme.danger_button():
            if imgui.button(i18n.t("Delete Environment")):
                name = self._rm_env_name
                cleanup = self._rm_env_cleanup
                has_dir = self._rm_env_has_dir
                self._rm_env_visible = False
                imgui.close_current_popup()
                self.app.execute_remove_environment(name, cleanup and has_dir)
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._rm_env_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    # ------------------------------------------------------------------
    # Task Args
    # ------------------------------------------------------------------
    def _render_task_args(self) -> None:
        if not self._task_args_visible or self._task_args_task is None:
            return
        popup_id = f"{i18n.t('Run with Arguments')}###TaskArgsModal"
        if self._task_args_needs_open:
            imgui.open_popup(popup_id)
            self._task_args_needs_open = False
        self._center_next_window(480)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._task_args_visible = False
            return
        if not keep:
            self._task_args_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        task = self._task_args_task
        imgui.text_unformatted(f"{i18n.t('Task')}: {task.name}")
        imgui.text_colored(self.app.theme.colors["muted"], i18n.t("Arguments"))
        imgui.set_next_item_width(440)
        submitted, self._task_args_text = imgui.input_text(
            "##task_args_in",
            self._task_args_text,
            imgui.InputTextFlags_.enter_returns_true,
        )

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        run_clicked = False
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Run"), ImVec2(90, 0)) or submitted:
                run_clicked = True
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._task_args_visible = False
            imgui.close_current_popup()

        imgui.end_popup()
        if run_clicked:
            args_text = self._task_args_text
            self._task_args_visible = False
            self.app.execute_task_with_args(task, args_text)

    # ------------------------------------------------------------------
    # Install Local Package (Pixi native --pypi --path [--editable])
    # ------------------------------------------------------------------
    def _render_install_local(self) -> None:
        if not self._local_pkg_visible:
            return
        popup_id = f"{i18n.t('Install Local Package')}###InstallLocalModal"
        if self._local_pkg_needs_open:
            imgui.open_popup(popup_id)
            self._local_pkg_needs_open = False
        self._center_next_window(620)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.always_auto_resize | imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._local_pkg_visible = False
            return
        if not keep:
            self._local_pkg_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        c = self.app.theme.colors
        imgui.text_unformatted(i18n.t("Local package directory"))
        imgui.set_next_item_width(470)
        changed_path, self._local_pkg_path = imgui.input_text(
            "##local_pkg_path", self._local_pkg_path
        )
        if changed_path and self._local_pkg_path.strip() != self._local_pkg_last_inspected:
            self._inspect_local_pkg_dir(self._local_pkg_path, overwrite_name=False)

        imgui.same_line()
        if imgui.button(f"{i18n.t('Browse Folder…')}##local_pkg_browse"):
            start = (
                self._local_pkg_path.strip()
                or str(self.app.workspace.root.parent if self.app.workspace else Path.home())
            )
            self.app.file_dialogs.select_folder(
                i18n.t("Choose local package folder"),
                start,
                lambda p: (
                    setattr(self, "_local_pkg_path", p),
                    self._inspect_local_pkg_dir(p, overwrite_name=True),
                ),
            )

        if self._local_pkg_detected_info:
            imgui.text_colored(
                c["success"] if self._local_pkg_detected_ok else c["warning"],
                self._local_pkg_detected_info,
            )

        imgui.spacing()
        imgui.text_unformatted(i18n.t("Package name"))
        imgui.set_next_item_width(260)
        _, self._local_pkg_name = imgui.input_text("##local_pkg_name", self._local_pkg_name)
        imgui.same_line()
        _, self._local_pkg_editable = imgui.checkbox(
            i18n.t("Editable (--editable)"), self._local_pkg_editable
        )
        imgui.same_line()
        _, self._local_pkg_absolute = imgui.checkbox(
            i18n.t("Use absolute path"), self._local_pkg_absolute
        )

        if len(self._local_pkg_features) > 1:
            imgui.spacing()
            imgui.text_unformatted(i18n.t("Target feature"))
            imgui.set_next_item_width(220)
            _, self._local_pkg_feature_idx = imgui.combo(
                "##local_pkg_feat",
                self._local_pkg_feature_idx,
                self._local_pkg_features,
            )

        feat = (
            self._local_pkg_features[self._local_pkg_feature_idx]
            if 0 <= self._local_pkg_feature_idx < len(self._local_pkg_features)
            else "default"
        )
        pkg_name = self._local_pkg_name.strip()
        pkg_path = self._local_pkg_path.strip().strip('"')
        if pkg_name and pkg_path:
            args = build_add_local_args(
                pkg_name,
                pkg_path,
                editable=self._local_pkg_editable,
                feature=feat,
                absolute_path=self._local_pkg_absolute,
            )
            preview = self.app.preview_pixi_command(args, use_manifest=True)
        else:
            preview = i18n.t("(Choose a local package folder and package name to preview the command)")

        imgui.spacing()
        imgui.text_colored(c["muted"], i18n.t("Command Preview"))
        self.app.fonts.push_mono()
        imgui.input_text_multiline(
            "##local_pkg_preview",
            preview,
            ImVec2(590, 56),
            imgui.InputTextFlags_.read_only,
        )
        imgui.pop_font()

        if self._local_pkg_error:
            imgui.text_colored(c["danger"], self._local_pkg_error)

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Install"), ImVec2(100, 0)):
                if not pkg_path:
                    self._local_pkg_error = i18n.t("Choose a local package folder.")
                elif not Path(os.path.expanduser(pkg_path)).is_dir():
                    self._local_pkg_error = i18n.t("The selected folder does not exist.")
                elif not pkg_name:
                    self._local_pkg_error = i18n.t("Enter the package name.")
                else:
                    self._local_pkg_visible = False
                    imgui.close_current_popup()
                    self.app.execute_install_local_package(
                        name=pkg_name,
                        path=pkg_path,
                        editable=self._local_pkg_editable,
                        feature=feat,
                        absolute_path=self._local_pkg_absolute,
                    )
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._local_pkg_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    # ------------------------------------------------------------------
    # Settings & Font Configuration
    # ------------------------------------------------------------------
    def _render_settings(self) -> None:
        if not self._settings_visible:
            return
        popup_id = f"{i18n.t('Settings')}###SettingsModal"
        if self._settings_needs_open:
            imgui.open_popup(popup_id)
            self._settings_needs_open = False
        self._center_next_window(760, 560)
        opened, keep = imgui.begin_popup_modal(
            popup_id, True, imgui.WindowFlags_.no_collapse
        )
        if not opened:
            self._settings_visible = False
            return
        if not keep:
            self._settings_visible = False
            imgui.close_current_popup()
            imgui.end_popup()
            return

        if imgui.begin_tab_bar("##settings_tabs"):
            for tab_key, tab_lbl, render_fn in (
                ("general", i18n.t("General"), self._render_settings_general),
                ("fonts", i18n.t("Fonts"), self._render_settings_fonts),
            ):
                is_active = self._settings_active_tab == tab_key
                if is_active:
                    imgui.push_style_color(imgui.Col_.text, self.app.theme.text_on_accent)
                opened_tab, _ = imgui.begin_tab_item(f"{tab_lbl}###set_tab_{tab_key}")
                if is_active:
                    imgui.pop_style_color()
                if opened_tab:
                    self._settings_active_tab = tab_key
                    render_fn()
                    imgui.end_tab_item()
            imgui.end_tab_bar()

        if self._set_error:
            imgui.text_colored(self.app.theme.colors["danger"], self._set_error)

        imgui.spacing()
        imgui.separator()
        imgui.spacing()

        if imgui.button(i18n.t("Clear Open History")):
            self._set_clear_history = True
            self.app.set_status("Recent environments will be cleared on Save")
        if self._set_clear_history:
            imgui.same_line()
            imgui.text_colored(self.app.theme.colors["warning"], i18n.t("(will clear on Save)"))

        avail_w = imgui.get_content_region_avail().x
        imgui.same_line(max(imgui.get_cursor_pos_x() + 10, imgui.get_window_width() - 210))
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Save"), ImVec2(90, 0)):
                self._save_settings()
                self._settings_visible = False
                imgui.close_current_popup()
        imgui.same_line()
        if imgui.button(i18n.t("Cancel"), ImVec2(90, 0)):
            self._settings_visible = False
            imgui.close_current_popup()

        imgui.end_popup()

    def _render_settings_general(self) -> None:
        if imgui.begin_child("##settings_general_body", ImVec2(0, -48), imgui.ChildFlags_.none):
            imgui.spacing()
            imgui.text_unformatted(i18n.t("Pixi executable"))
            imgui.set_next_item_width(-110)
            _, self._set_pixi_path = imgui.input_text("##set_pixi", self._set_pixi_path)
            imgui.same_line()
            if imgui.button(f"{i18n.t('Browse…')}##pixi"):
                self.app.file_dialogs.open_file(
                    i18n.t("Choose pixi executable"),
                    self._set_pixi_path,
                    ["Pixi", "pixi.exe", "Executable", "*.exe", "All files", "*"],
                    lambda p: setattr(self, "_set_pixi_path", p),
                )
            imgui.text_colored(
                self.app.theme.colors["muted"],
                i18n.t("Leave blank to find Pixi on PATH; applies after refresh or restart."),
            )

            imgui.spacing()
            imgui.separator()
            imgui.spacing()

            # Theme & Console max lines side by side
            if imgui.begin_table("##set_grid", 2):
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text_unformatted(i18n.t("Theme"))
                from imgui_kit import list_themes, theme_display_name
                all_themes = list_themes()
                theme_keys = [t.name for t in all_themes]
                cur_lang = i18n.current_language()
                theme_labels = [theme_display_name(t, cur_lang) for t in all_themes]
                theme_idx = theme_keys.index(self._set_theme) if self._set_theme in theme_keys else 0
                imgui.set_next_item_width(220)
                changed, new_idx = imgui.combo("##set_theme", theme_idx, theme_labels)
                if changed and 0 <= new_idx < len(theme_keys):
                    self._set_theme = theme_keys[new_idx]

                imgui.table_set_column_index(1)
                imgui.text_unformatted(i18n.t("Console max lines"))
                imgui.set_next_item_width(180)
                _, self._set_max_lines = imgui.input_int(
                    "##set_max_lines", self._set_max_lines, 1000, 10000
                )
                self._set_max_lines = max(1000, min(200000, self._set_max_lines))

                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.spacing()
                imgui.text_unformatted(i18n.t("Interface Language"))
                lang_codes = ["zh", "en", "ja"]
                lang_names = [i18n.language_display_name(c) for c in lang_codes]
                lang_idx = lang_codes.index(self._set_language) if self._set_language in lang_codes else 0
                imgui.set_next_item_width(180)
                changed, new_lang = imgui.combo("##set_lang", lang_idx, lang_names)
                if changed:
                    self._set_language = lang_codes[new_lang]
                imgui.table_set_column_index(1)
                imgui.spacing()
                imgui.text_colored(
                    self.app.theme.colors["muted"],
                    i18n.t("Applies immediately in ImGui mode."),
                )
                imgui.end_table()

            imgui.spacing()
            imgui.separator()
            imgui.spacing()

            imgui.text_unformatted(i18n.t("Terminal (optional)"))
            imgui.set_next_item_width(-110)
            _, self._set_terminal = imgui.input_text("##set_term", self._set_terminal)
            imgui.same_line()
            if imgui.button(f"{i18n.t('Browse…')}##term"):
                self.app.file_dialogs.open_file(
                    i18n.t("Choose terminal program"),
                    "",
                    ["Program", "*.exe", "All files", "*"],
                    lambda p: setattr(self, "_set_terminal", f'"{p}"' if " " in p else p),
                )
            for preset in ("", "powershell.exe", "pwsh.exe", "cmd.exe", "wt.exe"):
                label = i18n.t("Default") if not preset else preset
                if imgui.small_button(f"{label}##term_pre_{preset}"):
                    self._set_terminal = preset
                imgui.same_line()
            imgui.new_line()
            imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + 700)
            imgui.text_colored(
                self.app.theme.colors["muted"],
                i18n.t("Leave empty for PowerShell. You can enter powershell.exe, cmd.exe, wt.exe, a full path, or a custom template using {command}/{cmd}/{cwd}/{title}."),
            )
            imgui.pop_text_wrap_pos()
        imgui.end_child()

    def _render_font_picker(
        self,
        section_id: str,
        title: str,
        current_path: str,
        size: int,
        search_text: str,
        on_path: Callable[[str], None],
        on_size: Callable[[int], None],
        on_search: Callable[[str], None],
        mono_hint_toggle: bool = False,
    ) -> None:
        imgui.text_unformatted(title)
        imgui.set_next_item_width(-190)
        _, new_path = imgui.input_text(f"##{section_id}_path", current_path)
        if new_path != current_path:
            on_path(new_path)
        imgui.same_line()
        if imgui.button(f"{i18n.t('Browse…')}##{section_id}"):
            start = str(Path(current_path).parent) if current_path else r"C:\Windows\Fonts"
            self.app.file_dialogs.open_file(
                i18n.t("Choose font file"),
                start,
                ["Font files", "*.ttf *.ttc *.otf", "All files", "*"],
                on_path,
            )
        imgui.same_line()
        if imgui.button(f"{i18n.t('Auto')}##{section_id}"):
            on_path("")

        imgui.set_next_item_width(150)
        _, new_size = imgui.slider_int(f"{i18n.t('Font size')}##{section_id}", size, 11, 32)
        if new_size != size:
            on_size(new_size)
        imgui.same_line()
        imgui.set_next_item_width(210)
        _, new_search = imgui.input_text_with_hint(
            f"##{section_id}_search", i18n.t("Filter installed fonts…"), search_text
        )
        if new_search != search_text:
            on_search(new_search)

        if mono_hint_toggle:
            imgui.same_line()
            _, self._set_mono_only_hint = imgui.checkbox(
                i18n.t("Mono only"), self._set_mono_only_hint
            )

        fonts = self.app.fonts.system_fonts()
        q = new_search.strip().lower()
        mono_keywords = (
            "mono",
            "code",
            "consol",
            "courier",
            "sarasa",
            "maple",
            "fira",
            "jetbrains",
            "hack",
            "iosevka",
            "menlo",
            "cascadia",
            "term",
            chr(0x7B49) + chr(0x5BBD),
        )

        if imgui.begin_child(f"##{section_id}_list", ImVec2(0, 118), imgui.ChildFlags_.borders):
            is_auto = not current_path.strip()
            if imgui.selectable(f"({i18n.t('Auto / System Default')})##{section_id}_auto", is_auto)[0]:
                on_path("")
            for f in fonts:
                low_name = f.name.lower()
                low_file = Path(f.path).name.lower()
                if mono_hint_toggle and self._set_mono_only_hint:
                    if not any(k in low_name or k in low_file for k in mono_keywords):
                        continue
                if q and q not in low_name and q not in low_file:
                    continue
                selected = bool(current_path) and os.path.normcase(current_path) == os.path.normcase(f.path)
                label = f"{f.name}  ({Path(f.path).name})##{section_id}_{f.path}"
                if imgui.selectable(label, selected)[0]:
                    on_path(f.path)
        imgui.end_child()

    def _render_settings_fonts(self) -> None:
        if imgui.begin_child("##settings_fonts_body", ImVec2(0, -48), imgui.ChildFlags_.none):
            imgui.spacing()
            self._render_font_picker(
                "ui_font",
                i18n.t("UI Font (Interface)"),
                self._set_ui_font,
                self._set_ui_font_size,
                self._set_ui_font_search,
                lambda p: setattr(self, "_set_ui_font", p),
                lambda s: setattr(self, "_set_ui_font_size", s),
                lambda q: setattr(self, "_set_ui_font_search", q),
            )

            imgui.spacing()
            imgui.separator()
            imgui.spacing()

            self._render_font_picker(
                "mono_font",
                i18n.t("Monospace Font (Editor / Console / Command)"),
                self._set_mono_font,
                self._set_mono_font_size,
                self._set_mono_font_search,
                lambda p: setattr(self, "_set_mono_font", p),
                lambda s: setattr(self, "_set_mono_font_size", s),
                lambda q: setattr(self, "_set_mono_font_search", q),
                mono_hint_toggle=True,
            )

            imgui.spacing()
            with self.app.theme.accent_button():
                if imgui.button(i18n.t("Apply Fonts Now")):
                    self.app.fonts.request_update(
                        self._set_ui_font,
                        float(self._set_ui_font_size),
                        self._set_mono_font,
                        float(self._set_mono_font_size),
                    )
            imgui.same_line()
            if imgui.button(i18n.t("Reset Defaults")):
                self._set_ui_font = ""
                self._set_ui_font_size = 16
                self._set_mono_font = ""
                self._set_mono_font_size = 15
                self.app.fonts.request_update("", 16.0, "", 15.0)
            imgui.same_line()
            if imgui.button(i18n.t("Rescan System Fonts")):
                self.app.fonts.refresh_system_fonts()

            # Preview strip
            imgui.spacing()
            if imgui.begin_child("##font_preview", ImVec2(0, 68), imgui.ChildFlags_.borders):
                imgui.text_unformatted(
                    i18n.t("UI: Pixi Environment Manager · Font Preview 0123456789")
                )
                self.app.fonts.push_mono()
                imgui.text_unformatted(
                    i18n.t("Mono: pixi run -e default python app.py  |  0O 1lI [] {}")
                )
                imgui.pop_font()
            imgui.end_child()
        imgui.end_child()

    def _save_settings(self) -> None:
        self.app.apply_settings(
            pixi_path=self._set_pixi_path.strip(),
            theme=self._set_theme,
            language=self._set_language,
            terminal=self._set_terminal.strip(),
            console_max_lines=self._set_max_lines,
            clear_history=self._set_clear_history,
            ui_font=self._set_ui_font.strip(),
            ui_font_size=self._set_ui_font_size,
            mono_font=self._set_mono_font.strip(),
            mono_font_size=self._set_mono_font_size,
        )
