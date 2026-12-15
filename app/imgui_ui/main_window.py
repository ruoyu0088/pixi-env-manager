"""Dear ImGui main application window for Pixi Environment Manager."""

from __future__ import annotations

import asyncio
import os
import queue
import threading
import traceback
from pathlib import Path
from typing import Callable, Dict, List, Optional

from imgui_bundle import ImVec2, hello_imgui, imgui, immapp

from .. import i18n, workspace_config
from ..jobs import JobManager, open_terminal
from ..models import Package, TaskInfo, WorkspaceData, manifest_for_path
from ..pixi import PixiClient, PixiError, find_pixi
from ..state import AppState
from ..util import shorten_path, split_user_args, truncate_text
from ..window_icon import apply_win32_window_icon, set_windows_app_id
from ..workspace_init import build_init_args
from .commands_tab import ImGuiCommandsTab
from .console_panel import ImGuiConsolePanel
from .dialogs import ModalManager
from .editor_tab import ImGuiEditorTab
from .file_dialogs import NativeFileDialogManager
from .fonts import FontManager
from .libraries_tab import ImGuiLibrariesTab
from .overview_tab import ImGuiOverviewTab
from .python_tab import ImGuiPythonTab
from .sidebar import ImGuiSidebar
from .tasks_tab import ImGuiTasksTab
from .theme import ImGuiTheme, copy_text, open_in_explorer, tooltip


class ImGuiMainApp:
    def __init__(self, initial_path: Optional[Path] = None) -> None:
        self.initial_path = initial_path
        self.state = AppState()
        i18n.set_language(str(self.state.get_setting("language", "zh") or "zh"))

        self.theme = ImGuiTheme(str(self.state.get_setting("theme", "light") or "light"))
        self.fonts = FontManager(
            ui_font_path=str(self.state.get_setting("imgui_ui_font", "") or ""),
            ui_font_size=float(self.state.get_setting("imgui_ui_font_size", 16) or 16),
            mono_font_path=str(self.state.get_setting("imgui_mono_font", "") or ""),
            mono_font_size=float(self.state.get_setting("imgui_mono_font_size", 15) or 15),
        )
        self.pixi = PixiClient(str(self.state.get_setting("pixi_path", "") or ""))
        self.job_manager = JobManager()
        self.ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self.file_dialogs = NativeFileDialogManager()
        self.modals = ModalManager(self)

        self.workspace: Optional[WorkspaceData] = None
        self.environment: str = ""
        self.base_mode: bool = False
        self._loading: bool = False
        self._session: int = 0
        self._startup_done: bool = False

        # Layout state (shared with Tk settings keys)
        self._sidebar_width = self._read_int_setting("layout_sidebar_width", 300, 180, 600)
        self._console_height = self._read_int_setting("layout_console_height", 245, 110, 600)
        self._sidebar_collapsed = bool(self.state.get_setting("layout_sidebar_collapsed", False))
        self._console_collapsed = bool(self.state.get_setting("layout_console_collapsed", False))

        # Status bar state
        self.status_text = i18n.t("Ready")
        self.status_danger = False
        self.pixi_status_text = i18n.t("Pixi: checking…")

        # Tabs & panels
        self.sidebar = ImGuiSidebar(self)
        self.overview_tab = ImGuiOverviewTab(self)
        self.libraries_tab = ImGuiLibrariesTab(self)
        self.tasks_tab = ImGuiTasksTab(self)
        self.python_tab = ImGuiPythonTab(self)
        self.commands_tab = ImGuiCommandsTab(self)
        self.editor_tab = ImGuiEditorTab(self)
        self.console = ImGuiConsolePanel(
            self,
            max_lines=self._read_int_setting("console_max_lines", 50000, 1000, 200000),
            on_stop=self.stop_job,
            on_stop_all=self.stop_all_jobs,
        )

        # Tab selection request ("overview" | "packages" | "tasks" | "python" | "commands" | "editor")
        self._select_tab: Optional[str] = None
        self._active_tab_key: str = "overview"
        self._pending_theme: Optional[str] = None

    def _read_int_setting(self, key: str, default: int, lo: int, hi: int) -> int:
        try:
            val = int(self.state.get_setting(key, default) or default)
        except (TypeError, ValueError):
            val = default
        return max(lo, min(hi, val))

    # ------------------------------------------------------------------
    # Lifecycle callbacks for hello_imgui
    # ------------------------------------------------------------------
    def on_load_fonts(self) -> None:
        self.fonts.load_initial_fonts()

    def on_post_init(self) -> None:
        self.theme.apply()
        self.editor_tab.apply_theme(self.theme.name)
        apply_win32_window_icon("Pixi Environment Manager")
        self._refresh_pixi_badge()

    def on_pre_new_frame(self) -> None:
        self._poll_events()
        if self._pending_theme is not None:
            new_theme = self._pending_theme
            self._pending_theme = None
            self.theme.apply(new_theme)
            self.editor_tab.apply_theme(new_theme)
            try:
                rp = hello_imgui.get_runner_params()
                rp.imgui_window_params.tweaked_theme.theme = (
                    hello_imgui.ImGuiTheme_.imgui_colors_dark
                    if self.theme.name == "dark"
                    else hello_imgui.ImGuiTheme_.imgui_colors_light
                )
                rp.imgui_window_params.background_color = self.theme.colors["bg"]
            except Exception:
                pass
        self.fonts.apply_pending_updates()

    def on_before_exit(self) -> None:
        if self.job_manager.busy:
            self.job_manager.cancel_all()
        try:
            self.state.update_settings(
                {
                    "console_max_lines": self.console.max_lines,
                    "layout_sidebar_width": int(self._sidebar_width),
                    "layout_console_height": int(self._console_height),
                    "layout_sidebar_collapsed": self._sidebar_collapsed,
                    "layout_console_collapsed": self._console_collapsed,
                }
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Async & event polling
    # ------------------------------------------------------------------
    def run_async(
        self,
        worker: Callable[[], object],
        on_success: Callable[[object], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        def _target() -> None:
            try:
                result = worker()
            except Exception as exc:
                self.ui_queue.put(lambda e=exc: on_error(e))
            else:
                self.ui_queue.put(lambda r=result: on_success(r))

        threading.Thread(target=_target, daemon=True).start()

    def _poll_events(self) -> None:
        # Drain async callbacks
        for _ in range(64):
            try:
                cb = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                cb()
            except Exception as exc:
                self._report_error("Unexpected error", exc)

        # Drain job output / done events
        for _ in range(256):
            try:
                event = self.job_manager.events.get_nowait()
            except queue.Empty:
                break
            self._handle_job_event(event)

        # Poll native OS file/folder dialogs
        self.file_dialogs.poll()

        # Manage idle FPS: stay responsive while jobs/loading/file dialogs are active
        try:
            rp = hello_imgui.get_runner_params()
            busy = self.job_manager.busy or self._loading or self.file_dialogs.active
            rp.fps_idling.enable_idling = not busy
        except Exception:
            pass

        # Kick off initial workspace open once on first frame
        if not self._startup_done:
            self._startup_done = True
            if self.initial_path:
                self.open_environment(self.initial_path)
            else:
                self._auto_open_recent()

    def _refresh_pixi_badge(self) -> None:
        path = find_pixi(str(self.state.get_setting("pixi_path", "") or ""))
        if not path:
            self.pixi_status_text = i18n.t("Pixi: not found")
            return

        def worker():
            return self.pixi.version()

        def ok(ver: object) -> None:
            self.pixi_status_text = f"Pixi: {ver}"

        def err(_exc: Exception) -> None:
            self.pixi_status_text = f"Pixi: {path.name}"

        self.run_async(worker, ok, err)

    # ------------------------------------------------------------------
    # Main per-frame UI render
    # ------------------------------------------------------------------
    def render_gui(self) -> None:
        self._handle_shortcuts()

        vp = imgui.get_main_viewport()
        imgui.set_next_window_pos(vp.pos)
        imgui.set_next_window_size(vp.size)
        root_flags = (
            imgui.WindowFlags_.no_title_bar
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_collapse
            | imgui.WindowFlags_.no_bring_to_front_on_focus
            | imgui.WindowFlags_.no_nav_focus
            | imgui.WindowFlags_.no_scrollbar
            | imgui.WindowFlags_.no_scroll_with_mouse
        )
        imgui.push_style_var(imgui.StyleVar_.window_rounding, 0.0)
        imgui.push_style_var(imgui.StyleVar_.window_border_size, 0.0)
        imgui.begin("##PixiEnvManagerRoot", None, root_flags)
        imgui.pop_style_var(2)

        style = imgui.get_style()
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        avail = imgui.get_content_region_avail()
        frame_h = imgui.get_frame_height()
        topbar_h = frame_h + style.window_padding.y * 2.0 + 2.0
        statusbar_h = imgui.get_text_line_height() + style.window_padding.y * 2.0 + 2.0
        splitter_h = 6.0
        spacing_y = style.item_spacing.y

        self._render_topbar(topbar_h)

        # Account for vertical spacing between topbar, top_area, optional splitter+console, statusbar
        if self._console_collapsed:
            body_total_h = max(160.0, avail.y - topbar_h - statusbar_h - spacing_y * 2.0)
            top_h = body_total_h
            console_h = 0.0
        else:
            body_total_h = max(220.0, avail.y - topbar_h - statusbar_h - spacing_y * 4.0 - splitter_h)
            console_h = max(110.0, min(float(self._console_height), body_total_h - 180.0))
            top_h = max(160.0, body_total_h - console_h)

        # --- Top area: Sidebar + Tabs ---
        if imgui.begin_child("##main_top_area", ImVec2(0, top_h), imgui.ChildFlags_.none, no_scroll):
            top_avail = imgui.get_content_region_avail()
            vsplit_w = 6.0
            if not self._sidebar_collapsed:
                sb_w = max(180.0, min(float(self._sidebar_width), top_avail.x - 420.0))
                self.sidebar.render(sb_w, top_avail.y)
                imgui.same_line(0, 0)
                imgui.invisible_button("##sidebar_hsplit", ImVec2(vsplit_w, top_avail.y))
                if imgui.is_item_hovered() or imgui.is_item_active():
                    imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ew)
                if imgui.is_item_active():
                    self._sidebar_width = int(
                        max(180.0, min(top_avail.x - 420.0, sb_w + imgui.get_io().mouse_delta.x))
                    )
                imgui.same_line(0, 0)

            self._render_center_tabs(top_avail.y)
        imgui.end_child()

        # --- Horizontal splitter + Console ---
        if not self._console_collapsed:
            imgui.invisible_button("##console_vsplit", ImVec2(-1, splitter_h))
            if imgui.is_item_hovered() or imgui.is_item_active():
                imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ns)
            if imgui.is_item_active():
                self._console_height = int(
                    max(
                        110.0,
                        min(body_total_h - 180.0, console_h - imgui.get_io().mouse_delta.y),
                    )
                )
            self.console.render(console_h)

        self._render_statusbar(statusbar_h)
        self.modals.render()
        imgui.end()

    def _handle_shortcuts(self) -> None:
        io = imgui.get_io()
        if io.want_text_input:
            return
        if io.key_ctrl and imgui.is_key_pressed(imgui.Key.o, False):
            self.open_environment_dialog()
        elif imgui.is_key_pressed(imgui.Key.f5, False):
            self.refresh_current()
        elif io.key_ctrl and imgui.is_key_pressed(imgui.Key.b, False):
            self._sidebar_collapsed = not self._sidebar_collapsed
        elif io.key_ctrl and imgui.is_key_pressed(imgui.Key.j, False):
            self._console_collapsed = not self._console_collapsed

    def _render_topbar(self, height: float) -> None:
        c = self.theme.colors
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        imgui.push_style_color(imgui.Col_.child_bg, c["topbar"])
        if imgui.begin_child("##topbar", ImVec2(0, height), imgui.ChildFlags_.borders, no_scroll):
            with self.theme.accent_button():
                if imgui.button(i18n.t("Open Environment")):
                    self.open_environment_dialog()
            imgui.same_line()

            recent_lbl = i18n.t("Recent  ▾").replace("▾", "").strip()
            if imgui.button(f"{recent_lbl}##recent_btn"):
                imgui.open_popup("##recent_popup")
            if imgui.begin_popup("##recent_popup"):
                recent = self.state.recent(30)
                if not recent:
                    imgui.text_colored(c["muted"], i18n.t("(no recent environments)"))
                else:
                    for idx, item in enumerate(recent):
                        manifest = str(item.get("manifest") or "")
                        env = str(item.get("environment") or "")
                        name = str(item.get("name") or Path(manifest).parent.name)
                        label = f"{truncate_text(name, 26)} [{env}]  —  {shorten_path(manifest, 44)}##tb_rec_{idx}"
                        if imgui.menu_item_simple(label):
                            self.open_recent(manifest, env)
                    imgui.separator()
                    if imgui.menu_item_simple(i18n.t("Clear recent")):
                        self._clear_recent()
                imgui.end_popup()

            imgui.same_line()
            imgui.text_colored(c["muted"], "|")
            imgui.same_line()

            # Compute exact width of right-side controls so nothing ever clips
            style = imgui.get_style()
            pad_x = style.frame_padding.x * 2.0
            sp_x = style.item_spacing.x
            frame_h = imgui.get_frame_height()

            base_label = self._base_label()
            env_items = [base_label] + (list(self.workspace.env_names) if self.workspace else [])
            max_env_text_w = max(
                (imgui.calc_text_size(item).x for item in env_items), default=120.0
            )
            env_combo_w = max(185.0, min(260.0, max_env_text_w + frame_h + pad_x + 12.0))

            env_manage_lbl = i18n.t("Environments  ▾").replace("▾", "").strip()
            refresh_lbl = i18n.t("Refresh")
            sidebar_lbl = i18n.t("Sidebar")
            console_lbl = i18n.t("Console")
            settings_lbl = i18n.t("Settings")
            btn_w = lambda lbl: imgui.calc_text_size(lbl).x + pad_x

            right_w = (
                env_combo_w
                + sp_x
                + btn_w(env_manage_lbl)
                + sp_x
                + btn_w(refresh_lbl)
                + sp_x
                + btn_w(sidebar_lbl)
                + sp_x
                + btn_w(console_lbl)
                + sp_x
                + btn_w(settings_lbl)
            )

            win_w = imgui.get_window_width()
            right_start_x = win_w - right_w - style.window_padding.x

            if self.workspace:
                ws_name = truncate_text(self.workspace.name or self.workspace.root.name, 24)
                imgui.text_unformatted(ws_name)
                cur_x = imgui.get_cursor_pos_x() + imgui.calc_text_size(ws_name).x
                avail_for_path = right_start_x - cur_x - 24.0
                if avail_for_path > 80.0:
                    imgui.same_line()
                    max_chars = max(16, int(avail_for_path / max(6.0, imgui.get_font_size() * 0.55)))
                    short_path = shorten_path(str(self.workspace.manifest), max_chars)
                    imgui.text_colored(c["muted"], short_path)
                    if imgui.is_item_clicked():
                        copy_text(str(self.workspace.manifest))
                        self.set_status("Path copied to clipboard")
                    tooltip(str(self.workspace.manifest))
            else:
                imgui.text_colored(c["muted"], i18n.t("Open a pixi.toml / pyproject.toml"))

            cur_x = imgui.get_cursor_pos_x()
            if right_start_x > cur_x + 8.0:
                imgui.same_line(right_start_x)
            else:
                imgui.same_line()

            # Environment selector combo
            imgui.begin_disabled(self.workspace is None or self._loading)
            current_display = base_label if self.base_mode else (self.environment or "")
            cur_idx = env_items.index(current_display) if current_display in env_items else 0
            imgui.set_next_item_width(env_combo_w)
            changed, new_idx = imgui.combo("##env_combo", cur_idx, env_items)
            if changed and 0 <= new_idx < len(env_items):
                chosen = env_items[new_idx]
                if chosen == base_label:
                    self.set_base_mode(True)
                else:
                    self.set_environment(chosen)
            imgui.end_disabled()

            imgui.same_line()
            imgui.begin_disabled(self.workspace is None or self._loading)
            if imgui.button(env_manage_lbl):
                imgui.open_popup("##env_manage_popup")
            if imgui.begin_popup("##env_manage_popup"):
                if imgui.menu_item_simple(i18n.t("Add Environment…")):
                    self.open_add_environment()
                can_rm = bool(
                    self.workspace
                    and not self.base_mode
                    and self.environment
                    and self.environment != "default"
                )
                if imgui.menu_item_simple(
                    i18n.t("Delete Current Environment…"), "", False, can_rm
                ):
                    self.open_remove_environment()
                imgui.end_popup()
            imgui.same_line()
            if imgui.button(refresh_lbl):
                self.refresh_current()
            imgui.end_disabled()

            imgui.same_line()
            if imgui.button(f"{sidebar_lbl}##toggle_sb"):
                self._sidebar_collapsed = not self._sidebar_collapsed
            tooltip(i18n.t("Toggle Sidebar (Ctrl+B)"))
            imgui.same_line()
            if imgui.button(f"{console_lbl}##toggle_con"):
                self._console_collapsed = not self._console_collapsed
            tooltip(i18n.t("Toggle Console (Ctrl+J)"))
            imgui.same_line()
            if imgui.button(settings_lbl):
                self.modals.open_settings()
        imgui.end_child()
        imgui.pop_style_color()

    def _render_center_tabs(self, height: float) -> None:
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if not imgui.begin_child("##center_tabs_panel", ImVec2(0, height), imgui.ChildFlags_.borders, no_scroll):
            imgui.end_child()
            return

        manifest_label = self.workspace.manifest.name if self.workspace else "pixi.toml"
        if self.editor_tab.is_dirty:
            manifest_label += " *"

        tab_defs = [
            ("overview", i18n.t("Overview"), self.overview_tab.render),
            ("packages", i18n.t("Packages"), self.libraries_tab.render),
            ("tasks", i18n.t("Task"), self.tasks_tab.render),
            ("python", i18n.t("Python"), self.python_tab.render),
            ("commands", i18n.t("Command"), self.commands_tab.render),
            ("editor", manifest_label, self.editor_tab.render),
        ]
        if imgui.begin_tab_bar("##main_tabs"):
            for key, label, render_fn in tab_defs:
                flags = 0
                if self._select_tab == key:
                    flags |= imgui.TabItemFlags_.set_selected
                    self._select_tab = None
                is_active = key == self._active_tab_key
                if is_active:
                    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(1.0, 1.0, 1.0, 1.0))
                opened, _ = imgui.begin_tab_item(f"{label}###tab_{key}", None, flags)
                if is_active:
                    imgui.pop_style_color()
                if opened:
                    self._active_tab_key = key
                    render_fn()
                    imgui.end_tab_item()
            imgui.end_tab_bar()

        imgui.end_child()

    def _render_statusbar(self, height: float) -> None:
        c = self.theme.colors
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        imgui.push_style_color(imgui.Col_.child_bg, c["topbar"])
        if imgui.begin_child("##statusbar", ImVec2(0, height), imgui.ChildFlags_.borders, no_scroll):
            imgui.text_colored(
                c["danger"] if self.status_danger else c["text"],
                self.status_text,
            )
            active = self.job_manager.active_count
            job_txt = (
                i18n.translate_dynamic(f"{active} running")
                if active
                else i18n.t("Idle")
            )
            right_txt = f"{job_txt}   |   {self.pixi_status_text}"
            text_w = imgui.calc_text_size(right_txt).x
            win_w = imgui.get_window_width()
            if win_w - text_w - 16 > imgui.get_cursor_pos_x():
                imgui.same_line(win_w - text_w - 16)
            else:
                imgui.same_line()
            imgui.text_colored(c["muted"], right_txt)
        imgui.end_child()
        imgui.pop_style_color()

    # ------------------------------------------------------------------
    # Workspace & Environment actions
    # ------------------------------------------------------------------
    def _base_label(self) -> str:
        return i18n.t("Base dependencies")

    def open_environment_dialog(self) -> None:
        initial = str(self.state.get_setting("last_open_dir", "") or "")
        self.modals.open_environment(initial)

    def create_new_workspace(
        self,
        folder: Path,
        channels: List[str],
        platforms: List[str],
        pyproject: bool,
        no_links: bool,
    ) -> None:
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._report_error("Could not create folder", exc)
            return
        args = build_init_args(
            folder,
            channels=channels,
            platforms=platforms,
            pyproject=pyproject,
        )
        try:
            job = self.job_manager.start(
                i18n.t("Create Workspace"),
                [self.pixi.require()] + args,
                cwd=folder,
                refresh=False,
                extra={
                    "mutating": True,
                    "workspace_init": str(folder),
                    "no_links": no_links,
                },
            )
        except Exception as exc:
            self._report_error("Could not create workspace", exc)
            return
        self._job_started(job)
        self.set_status("Creating workspace…")

    def open_environment(
        self,
        path: Path,
        preferred_env: str = "",
        add_recent: bool = True,
    ) -> None:
        manifest = manifest_for_path(path)
        if manifest is None:
            self.modals.show_error(
                "Invalid workspace",
                f"No pixi.toml or pyproject.toml found:\n{path}",
            )
            return
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return

        def _do_open() -> None:
            self._loading = True
            self._session += 1
            token = self._session
            self.set_status("Opening environment…")

            def worker():
                return self.pixi.workspace(manifest, preferred_env=preferred_env)

            def success(ws_obj: object) -> None:
                if token != self._session:
                    return
                ws: WorkspaceData = ws_obj  # type: ignore[assignment]
                self._loading = False
                self.workspace = ws
                self.environment = (
                    preferred_env
                    if preferred_env in ws.env_names
                    else (ws.default_env().name if ws.default_env() else "default")
                )
                self.base_mode = self.state.is_base_mode(ws.manifest)
                if preferred_env and preferred_env != "default":
                    self.base_mode = False
                    self.state.set_base_mode(ws.manifest, False)
                if self.base_mode:
                    default = ws.default_env()
                    self.environment = default.name if default else self.environment
                if add_recent:
                    self.state.add_recent(ws.manifest, self.environment, ws.name)
                self.commands_tab.set_context_environment(self.environment)
                self._apply_workspace()
                self._select_tab = "overview"
                self.set_status(
                    f"Opened {ws.name} / {self._base_label() if self.base_mode else self.environment}"
                )
                self.console.append_system(
                    f"Workspace opened: {ws.manifest}  [{self.environment}]", "info"
                )
                if ws.package_errors.get(self.environment):
                    err = ws.package_errors[self.environment]
                    self.console.append_system(
                        "Failed to read packages: " + truncate_text(err, 300), "error"
                    )
                    self.set_status(
                        "Environment opened, but packages could not be read", danger=True
                    )
                if ws.task_error:
                    self.console.append_system(
                        "Failed to read tasks: " + truncate_text(ws.task_error, 300), "error"
                    )

            def error(exc: Exception) -> None:
                if token != self._session:
                    return
                self._loading = False
                self._report_error("Could not open environment", exc)

            self.run_async(worker, success, error)

        self.editor_tab.confirm_before_switch(_do_open)

    def _auto_open_recent(self) -> None:
        if not self.pixi.available:
            return
        for item in self.state.recent():
            manifest = Path(str(item.get("manifest") or ""))
            if manifest.is_file():
                self.open_environment(
                    manifest,
                    preferred_env=str(item.get("environment") or ""),
                    add_recent=False,
                )
                return

    def _apply_workspace(self) -> None:
        ws = self.workspace
        if ws is None:
            return
        self.pixi.extra_env = self._pixi_env_extra()
        if self.environment not in ws.env_names:
            default = ws.default_env()
            self.environment = default.name if default else ""
        if self.base_mode:
            default = ws.default_env()
            if default is not None:
                self.environment = default.name
        self.overview_tab.set_workspace(ws, self.environment)
        self.libraries_tab.set_workspace(ws, self.environment, base_mode=self.base_mode)
        self.tasks_tab.set_workspace(ws, self.environment, base_mode=self.base_mode)
        self.python_tab.set_workspace(ws, self.environment, base_mode=self.base_mode)
        self.commands_tab.refresh_context()
        self.editor_tab.set_workspace(ws)
        self.sidebar.set_workspace(ws, self.environment)

    def refresh_current(self, preferred_env: Optional[str] = None) -> None:
        if not self.workspace or self._loading:
            return
        ws = self.workspace
        self._loading = True
        self._session += 1
        token = self._session
        self.set_status("Refreshing environment…")
        target_hint = preferred_env if preferred_env is not None else self.environment

        def worker():
            return self.pixi.workspace(
                ws.manifest, preferred_env=target_hint, force_refresh=True
            )

        def success(new_ws_obj: object) -> None:
            if token != self._session:
                return
            new_ws: WorkspaceData = new_ws_obj  # type: ignore[assignment]
            self._loading = False
            self.workspace = new_ws
            if target_hint not in new_ws.env_names:
                default = new_ws.default_env()
                self.environment = default.name if default else ""
            else:
                self.environment = target_hint
            if preferred_env is not None:
                self.base_mode = False
                self.state.set_base_mode(new_ws.manifest, False)
                self.commands_tab.set_context_environment(self.environment)
            elif self.base_mode:
                default = new_ws.default_env()
                if default is not None:
                    self.environment = default.name
            self.state.add_recent(new_ws.manifest, self.environment, new_ws.name)
            self._apply_workspace()
            self.editor_tab.reload_if_clean()
            self.set_status("Refreshed")
            if new_ws.package_errors.get(self.environment):
                self.set_status("Refreshed, but packages could not be read", danger=True)

        def error(exc: Exception) -> None:
            if token != self._session:
                return
            self._loading = False
            self._report_error("Refresh failed", exc)

        self.run_async(worker, success, error)

    def set_base_mode(self, enabled: bool) -> None:
        if self._loading or self.workspace is None or enabled == self.base_mode:
            return
        default = self.workspace.default_env()
        if default is None:
            return
        self.base_mode = enabled
        self.environment = default.name
        self.state.set_base_mode(self.workspace.manifest, enabled)
        self.commands_tab.set_context_environment(self.environment)
        if enabled:
            self.state.add_recent(self.workspace.manifest, self.environment, self.workspace.name)
        self._apply_workspace()
        if enabled:
            self.set_status(
                f"Base-dependency view (shared) · Task/Python run in {self.environment}"
            )
        else:
            self.set_status(f"Current environment: {self.environment}")

    def set_environment(self, env_name: str) -> None:
        if self._loading or not self.workspace:
            return
        if env_name == self.environment and not self.base_mode:
            return
        if env_name not in self.workspace.env_names:
            return
        if self.base_mode:
            self.base_mode = False
            self.state.set_base_mode(self.workspace.manifest, False)
        self.environment = env_name
        self.commands_tab.set_context_environment(env_name)
        self.state.add_recent(self.workspace.manifest, env_name, self.workspace.name)
        self._apply_workspace()
        if (
            env_name not in self.workspace.packages_by_env
            or env_name in self.workspace.package_errors
        ):
            self._load_env_packages(env_name)
        else:
            self.set_status(f"Current environment: {env_name}")

    def _load_env_packages(self, env_name: str) -> None:
        if not self.workspace:
            return
        ws = self.workspace
        self.libraries_tab.set_loading(f"Reading packages for {env_name}…")
        self.set_status(f"Reading packages for environment {env_name}…")

        env_info = ws.get_env(env_name)
        prefix = env_info.prefix if env_info else ""

        def worker():
            return self.pixi.load_packages(ws.manifest, env_name, prefix=prefix)

        def success(pkgs_obj: object) -> None:
            if self.workspace is not ws or env_name != self.environment:
                return
            ws.packages_by_env[env_name] = list(pkgs_obj)  # type: ignore[arg-type]
            ws.package_errors.pop(env_name, None)
            self.libraries_tab.set_workspace(ws, env_name, base_mode=self.base_mode)
            self.overview_tab.set_workspace(ws, env_name)
            self.set_status(f"Switched to environment {env_name}")

        def error(exc: Exception) -> None:
            if self.workspace is not ws or env_name != self.environment:
                return
            ws.package_errors[env_name] = str(exc)
            ws.packages_by_env[env_name] = []
            self.libraries_tab.set_workspace(ws, env_name, base_mode=self.base_mode)
            self.overview_tab.set_workspace(ws, env_name)
            self.set_status("Failed to read environment packages", danger=True)
            self.console.append_system(str(exc), "error")

        self.run_async(worker, success, error)

    def open_recent(self, manifest: str, env: str) -> None:
        path = Path(manifest)
        if not path.is_file():
            self.modals.show_confirm(
                "Path not found",
                f"This recent environment no longer exists:\n{manifest}\n\nRemove it from history?",
                on_yes=lambda: self.state.remove_recent(path, env),
                danger=True,
            )
            return
        self.open_environment(path, preferred_env=env)

    def _clear_recent(self) -> None:
        self.modals.show_confirm(
            "Clear recent",
            "Clear the recent-environment list?",
            on_yes=lambda: (
                self.state.clear_recent(),
                self.set_status("Recent environments cleared"),
            ),
            danger=True,
        )

    # ------------------------------------------------------------------
    # Commands & Jobs
    # ------------------------------------------------------------------
    def _pixi_env_extra(self) -> Dict[str, str]:
        if self.workspace is not None and self.workspace.no_links:
            return workspace_config.no_link_env()
        return {}

    def _with_manifest(self, args: List[str], use_manifest: bool = True) -> List[str]:
        args = [str(item) for item in args]
        if (
            not use_manifest
            or not self.workspace
            or any(
                str(item) == "--manifest-path" or str(item).startswith("--manifest-path=")
                for item in args
            )
            or "-m" in args
            or (args and args[0] in ("init", "help", "--version", "--help"))
        ):
            return args
        if len(args) >= 2 and args[0] == "task":
            position = 2
        elif len(args) >= 3 and args[0] == "workspace":
            position = 3
        else:
            position = 1 if args else 0
        return (
            args[:position]
            + ["--manifest-path", str(self.workspace.manifest)]
            + args[position:]
        )

    def preview_pixi_command(self, args: List[str], use_manifest: bool = True) -> str:
        return self.pixi.command_line(self._with_manifest(args, use_manifest))

    @staticmethod
    def _is_mutating_args(args: List[str]) -> bool:
        if not args:
            return False
        first = str(args[0]).lower()
        if first in {
            "add",
            "remove",
            "update",
            "upgrade",
            "install",
            "lock",
            "clean",
            "reinstall",
            "init",
        }:
            return True
        if first == "task" and len(args) > 1 and args[1].lower() in ("add", "remove"):
            return True
        return False

    def run_pixi_command(
        self,
        args: List[str],
        title: str = "Pixi command",
        refresh: bool = False,
        dangerous: bool = False,
        use_manifest: bool = True,
    ) -> None:
        title = i18n.translate_dynamic(str(title))
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return
        full_args = self._with_manifest(args, use_manifest)
        command_text = self.pixi.command_line(full_args)

        def _launch() -> None:
            mutating = self._is_mutating_args(args)
            if mutating and (self.job_manager.has_mutating() or self._loading):
                self.modals.show_info(
                    "Environment command already running",
                    "Only one pixi command that modifies the environment/manifest may run at a time.\nWait for the current command to finish.",
                )
                return
            try:
                job = self.job_manager.start(
                    title,
                    [self.pixi.require()] + full_args,
                    cwd=self.workspace.root if self.workspace else None,
                    refresh=refresh,
                    extra={
                        "refresh_manifest": str(self.workspace.manifest)
                        if self.workspace and refresh
                        else "",
                        "mutating": mutating,
                    },
                    env_extra=self._pixi_env_extra(),
                )
            except Exception as exc:
                self._report_error("Could not start command", exc)
                return
            self._job_started(job)
            self.set_status(f"Running: {title}")

        def _check_dirty() -> None:
            manifest_mutating = bool(
                args
                and (
                    args[0] in ("add", "remove", "upgrade")
                    or (args[0] == "task" and len(args) > 1 and args[1] in ("add", "remove"))
                )
            )
            if self.editor_tab.is_dirty and manifest_mutating:
                self.modals.show_confirm(
                    "Unsaved editor changes",
                    "pixi.toml has unsaved changes and this command may modify it.\nContinue?",
                    on_yes=_launch,
                    danger=True,
                )
            else:
                _launch()

        if dangerous:
            self.modals.show_confirm(
                "Confirm Operation",
                f"This operation may modify the environment:\n\n{command_text}\n\nContinue?",
                on_yes=_check_dirty,
                danger=True,
            )
        else:
            _check_dirty()

    def open_pixi_terminal(
        self, args: List[str], title: str = "Pixi", use_manifest: bool = True
    ) -> None:
        title = i18n.translate_dynamic(str(title))
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return
        full_args = self._with_manifest(args, use_manifest)
        try:
            open_terminal(
                [self.pixi.require()] + full_args,
                cwd=self.workspace.root if self.workspace else None,
                title=title,
                terminal=str(self.state.get_setting("terminal", "") or ""),
                env_extra=self._pixi_env_extra(),
            )
        except OSError as exc:
            self._report_error("Could not open terminal", exc)
            return
        self.console.append_system(
            f"Opened in a new terminal: {self.pixi.command_line(full_args)}", "info"
        )
        self.set_status(f"Opened in a new terminal: {title}")

    def _job_started(self, job) -> None:
        self.console.start_job(job, job.command_line)
        if self._console_collapsed:
            self._console_collapsed = False

    def _handle_job_event(self, event) -> None:
        if event.kind == "line":
            self.console.append(event.job.job_id, event.text)
            return
        if event.kind != "done":
            return
        self.console.finish_job(
            event.job.job_id,
            event.returncode,
            event.elapsed,
            cancelled=event.job.cancelled,
        )
        job = event.job
        python_meta = job.extra.get("python_meta")
        if python_meta:
            self.state.update_python_run_exit(
                Path(python_meta["manifest"]),
                python_meta["environment"],
                Path(python_meta["script"]),
                int(event.returncode or 0),
            )
        if job.cancelled:
            self.set_status(f"{job.title} stopped")
            return
        workspace_init = str(job.extra.get("workspace_init") or "")
        if workspace_init:
            target = Path(workspace_init)
            manifest = target / "pixi.toml"
            if not manifest.is_file():
                manifest = target / "pyproject.toml"
            if event.returncode == 0 and manifest.is_file():
                workspace_config.set_no_links(manifest, bool(job.extra.get("no_links")))
                self.state.set_base_mode(manifest, True)
                self.open_environment(manifest, preferred_env="default", add_recent=True)
            elif event.returncode == 0:
                self.set_status(
                    f"Initialization finished, but {manifest} was not found", danger=True
                )
            else:
                self.set_status(
                    f"{job.title} failed with exit code {event.returncode}", danger=True
                )
            return

        action = job.extra.get("environment_action") or {}
        refresh_manifest = str(job.extra.get("refresh_manifest") or "")
        same_workspace = bool(
            self.workspace
            and (
                not refresh_manifest
                or os.path.normcase(str(self.workspace.manifest))
                == os.path.normcase(refresh_manifest)
            )
        )
        if action.get("type") == "remove" and event.returncode == 0 and self.workspace:
            removed = str(action.get("name") or "")
            self.state.remove_recent(self.workspace.manifest, removed)
            self.state.remove_python_runs_for_env(self.workspace.manifest, removed)
        if job.refresh and same_workspace and (event.returncode == 0 or action):
            preferred = job.extra.get("refresh_env")
            self.refresh_current(preferred_env=str(preferred) if preferred else None)
        if event.returncode not in (0, None):
            self.set_status(
                f"{job.title} failed with exit code {event.returncode}", danger=True
            )
        else:
            self.set_status(f"{job.title} completed")

    def stop_job(self, job_id: int) -> None:
        job = self.job_manager.get(job_id)
        if job is None:
            return
        self.modals.show_confirm(
            "Stop Task",
            f"Stop “{i18n.translate_dynamic(job.title)}” and its child processes?",
            on_yes=lambda: (
                self.job_manager.cancel(job_id),
                self.set_status(f"Stopping: {job.title}"),
            ),
            danger=True,
        )

    def stop_all_jobs(self) -> None:
        jobs = self.job_manager.jobs_snapshot()
        if not jobs:
            return
        self.modals.show_confirm(
            "Stop All",
            f"Stop all current tasks and their child processes?\n\n{len(jobs)} tasks in total.",
            on_yes=lambda: (
                self.job_manager.cancel_all(),
                self.set_status("Stopping all tasks…"),
            ),
            danger=True,
        )

    # ------------------------------------------------------------------
    # Environment management
    # ------------------------------------------------------------------
    def _manifest_edit_ready(self) -> bool:
        if self.workspace is None:
            return False
        if self.editor_tab.is_dirty:
            self.modals.show_info(
                "Unsaved changes",
                "Save or discard changes to pixi.toml before managing environments.",
            )
            return False
        return True

    def open_add_environment(self) -> None:
        if not self._manifest_edit_ready():
            return
        if self._loading or self.job_manager.busy:
            self.modals.show_info(
                "Tasks are running",
                "Stop all running tasks and wait for refresh before adding an environment.",
            )
            return
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return
        assert self.workspace is not None
        features = self.pixi.feature_names(self.workspace.manifest)
        self.modals.open_add_environment(self.workspace.env_names, features)

    def execute_add_environment(
        self,
        name: str,
        features: List[str],
        solve_group: str,
        use_default: bool,
        install: bool,
    ) -> None:
        commands: List[List[str]] = []
        add_args: List[str] = ["workspace", "environment", "add", name]
        for feature in features:
            add_args += ["--feature", str(feature)]
        if solve_group:
            add_args += ["--solve-group", solve_group]
        if not use_default:
            add_args.append("--no-default-feature")
        commands.append(add_args)
        if install:
            commands.append(["install", "--environment", name])
        self._run_pixi_sequence(
            i18n.t("Add environment {}").format(name),
            commands,
            refresh=True,
            stop_on_error=True,
            extra={
                "environment_action": {"type": "add", "name": name},
                "refresh_env": name,
            },
        )

    def open_remove_environment(self) -> None:
        if not self._manifest_edit_ready():
            return
        if self.workspace is None or not self.environment or self.base_mode:
            return
        if self.environment == "default":
            self.modals.show_info(
                "Cannot delete the current environment",
                "default is implicit and cannot be deleted.",
            )
            return
        if self.job_manager.busy:
            self.modals.show_info(
                "Tasks are running",
                "Stop all running tasks before deleting an environment.",
            )
            return
        env = self.workspace.get_env(self.environment)
        has_dir = bool(env and env.prefix and Path(env.prefix).is_dir())
        self.modals.open_remove_environment(self.environment, has_dir)

    def execute_remove_environment(self, name: str, cleanup: bool) -> None:
        commands: List[List[str]] = []
        if cleanup:
            commands.append(["clean", "--environment", name])
        commands.append(["workspace", "environment", "remove", name])
        self._run_pixi_sequence(
            i18n.t("Delete environment {}").format(name),
            commands,
            refresh=True,
            stop_on_error=False,
            extra={"environment_action": {"type": "remove", "name": name}},
        )

    def _run_pixi_sequence(
        self,
        title: str,
        commands: List[List[str]],
        refresh: bool = False,
        stop_on_error: bool = True,
        extra: Optional[dict] = None,
    ) -> None:
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return
        if self.job_manager.has_mutating() or self._loading:
            self.modals.show_info(
                "Environment command already running",
                "Only one pixi command that modifies the environment/manifest may run at a time.\nWait for the current command to finish.",
            )
            return
        full_commands = [
            [self.pixi.require()] + self._with_manifest(list(command))
            for command in commands
        ]
        job_extra = {
            "mutating": True,
            "refresh_manifest": str(self.workspace.manifest)
            if self.workspace and refresh
            else "",
            **dict(extra or {}),
        }
        try:
            job = self.job_manager.start_sequence(
                title,
                full_commands,
                cwd=self.workspace.root if self.workspace else None,
                refresh=refresh,
                stop_on_error=stop_on_error,
                extra=job_extra,
                env_extra=self._pixi_env_extra(),
            )
        except Exception as exc:
            self._report_error("Could not start command", exc)
            return
        self._job_started(job)
        self.set_status(f"Running: {title}")

    def set_workspace_no_links(self, enabled: bool) -> bool:
        ws = self.workspace
        if ws is None:
            return False
        try:
            workspace_config.set_no_links(ws.manifest, bool(enabled))
        except OSError as exc:
            self._report_error("Could not save workspace setting", exc)
            return False
        ws.no_links = bool(enabled)
        self.pixi.extra_env = self._pixi_env_extra()
        self.set_status(
            "File-link setting saved for all environments"
            if enabled
            else "File-link setting disabled for all environments"
        )
        return True

    def install_env(self) -> None:
        if not self._require_workspace():
            return
        self.run_pixi_command(
            ["install", "--environment", self.environment],
            title=f"Install / Update {self.environment}",
            refresh=True,
        )

    def lock_env(self) -> None:
        if not self._require_workspace():
            return
        self.run_pixi_command(["lock"], title="Relock Environment", refresh=True)

    def clean_env(self) -> None:
        if not self._require_workspace():
            return
        self.modals.show_confirm(
            "Clean Environment",
            f"This removes the .pixi environment directory for {self.environment}; pixi.toml and pixi.lock are kept.\n\nContinue?",
            on_yes=lambda: self.run_pixi_command(
                ["clean", "--environment", self.environment],
                title=f"Clean environment {self.environment}",
                refresh=True,
                dangerous=False,
            ),
            danger=True,
        )

    # ------------------------------------------------------------------
    # Packages / Updates
    # ------------------------------------------------------------------
    def query_latest_async(
        self,
        package: Package,
        manifest: Path,
        platform: str,
        callback: Callable[[object], None],
    ) -> None:
        def worker():
            return self.pixi.latest_for(package, platform, manifest)

        self.run_async(worker, callback, lambda exc: callback(exc))

    def check_compatible_updates(self) -> None:
        if not self.workspace:
            self.modals.show_info("Check for Updates", "Open an environment first.")
            return
        ws = self.workspace
        env = self.environment
        if not ws.lock_exists:
            self.modals.show_info(
                "Check for Updates",
                "This workspace has no pixi.lock yet. Install/lock the environment before checking compatible updates.",
            )
            return
        self.libraries_tab.checking_compat = True
        self.libraries_tab.set_loading("Checking for compatible updates…")
        self.set_status("Checking compatible updates…")

        def worker():
            return self.pixi.compatible_updates(ws.manifest, env)

        def success(updates_obj: object) -> None:
            self.libraries_tab.checking_compat = False
            if self.workspace is not ws or self.environment != env:
                return
            updates: Dict[str, str] = dict(updates_obj)  # type: ignore[arg-type]
            self.libraries_tab.apply_compatible_updates(updates)
            self.set_status(
                f"{len(updates)} compatible updates found"
                if updates
                else "No compatible updates"
            )
            self.console.append_system(
                f"Compatible update check finished: {len(updates)} update(s)", "info"
            )

        def error(exc: Exception) -> None:
            self.libraries_tab.checking_compat = False
            self.libraries_tab.set_loading("Failed to check for updates")
            self.set_status("Compatible update check failed", danger=True)
            self.console.append_system(str(exc), "error")

        self.run_async(worker, success, error)

    def update_package(self, package: Package, upgrade: bool = False) -> None:
        if not self.workspace:
            return
        verb = i18n.t("Upgrade to Latest" if upgrade else "Update to compatible")
        args = [
            "upgrade" if upgrade else "update",
            "--environment",
            self.environment,
            package.name,
        ]
        self.run_pixi_command(
            args,
            title=f"{verb}: {package.name}",
            refresh=True,
            dangerous=True,
        )

    # ------------------------------------------------------------------
    # Tasks & Python runs
    # ------------------------------------------------------------------
    def _require_workspace(self) -> bool:
        if not self.workspace or not self.environment:
            self.modals.show_info("Environment required", "Open a Pixi environment first.")
            return False
        return True

    def run_task(
        self,
        task: TaskInfo,
        extra_args: Optional[List[str]] = None,
        terminal: bool = False,
    ) -> None:
        if not self._require_workspace() or not self.workspace:
            return
        args = ["run", "--environment", self.environment, task.name]
        if extra_args:
            args += extra_args
        full_args = self._with_manifest(args)
        if terminal:
            self.open_pixi_terminal(
                args, title=f"Pixi task: {task.name}", use_manifest=True
            )
            return
        title = i18n.translate_dynamic(f"Task: {task.name}")
        try:
            job = self.job_manager.start(
                title,
                [self.pixi.require()] + full_args,
                cwd=self.workspace.root,
                env_extra=self._pixi_env_extra(),
            )
        except Exception as exc:
            self._report_error("Could not start task", exc)
            return
        self._job_started(job)
        self.set_status(f"Running task: {task.name}")

    def run_task_with_args(self, task: TaskInfo) -> None:
        if not self._require_workspace():
            return
        self.modals.open_task_args(task)

    def execute_task_with_args(self, task: TaskInfo, args_text: str) -> None:
        self.run_task(task, extra_args=split_user_args(args_text))

    def python_command_args(self, script: str, args_text: str) -> List[str]:
        args = [
            "run",
            "--environment",
            self.environment,
            "python",
            str(script),
        ] + split_user_args(args_text)
        return self._with_manifest(args) if self.workspace else args

    def run_python_program(
        self,
        script: Path,
        args_text: str,
        cwd: Path,
        terminal: bool = False,
    ) -> None:
        if not self._require_workspace() or not self.workspace:
            return
        if not self.pixi.available:
            self.modals.show_error(
                "Pixi not found",
                "Set pixi.exe in Settings or add Pixi to PATH first.",
            )
            return

        def _launch() -> None:
            assert self.workspace is not None
            args = self.python_command_args(str(script), args_text)
            self.state.add_python_run(
                self.workspace.manifest,
                self.environment,
                script,
                args=args_text,
                cwd=cwd,
            )
            if terminal:
                self.open_pixi_terminal(
                    args, title=f"Python: {script.name}", use_manifest=False
                )
                self.python_tab.set_status(f"Running {script.name} in a new terminal")
                return
            title = i18n.translate_dynamic(f"Python: {script.name}")
            try:
                job = self.job_manager.start(
                    title,
                    [self.pixi.require()] + args,
                    cwd=cwd,
                    env_extra=self._pixi_env_extra(),
                    extra={
                        "python_meta": {
                            "manifest": str(self.workspace.manifest),
                            "environment": self.environment,
                            "script": str(script),
                        }
                    },
                )
            except Exception as exc:
                self._report_error("Could not run Python", exc)
                return
            self._job_started(job)
            self.python_tab.set_status(f"Running {script.name}")
            self.set_status(f"Running: {script.name}")

        env = self.workspace.get_env(self.environment)
        if env is not None and not env.installed:
            self.modals.show_confirm(
                "Environment not installed",
                f"Environment {self.environment} is not installed. pixi run may install it first. Continue?",
                on_yes=_launch,
            )
        elif env is not None and env.python_path is None:
            self.modals.show_confirm(
                "Python may be missing",
                f"python.exe was not found in environment {self.environment}. Try anyway?",
                on_yes=_launch,
            )
        else:
            _launch()

    def run_python_run(self, run: dict, terminal: bool = False) -> None:
        script = Path(str(run.get("script") or ""))
        if not script.is_file():
            self.modals.show_confirm(
                "Script not found",
                f"Script not found:\n{script}\n\nRemove it from history?",
                on_yes=lambda: self._do_remove_python_run(run),
                danger=True,
            )
            return
        cwd = Path(str(run.get("cwd") or "")) if run.get("cwd") else script.parent
        if not cwd.is_dir():
            cwd = script.parent
        self.run_python_program(
            script=script,
            args_text=str(run.get("args") or ""),
            cwd=cwd,
            terminal=terminal,
        )

    def load_python_run(self, run: dict) -> None:
        self._select_tab = "python"
        self.python_tab.load_run(run)

    def _do_remove_python_run(self, run: dict) -> None:
        script = str(run.get("script") or "")
        if self.workspace:
            self.state.remove_python_run(
                self.workspace.manifest, self.environment, Path(script)
            )
        self.set_status("Python history entry removed")

    def remove_python_run(self, run: dict) -> None:
        script = str(run.get("script") or "")
        self.modals.show_confirm(
            "Remove History",
            f"Remove this program from history?\n{script}",
            on_yes=lambda: self._do_remove_python_run(run),
            danger=True,
        )

    # ------------------------------------------------------------------
    # Settings & Misc
    # ------------------------------------------------------------------
    def apply_settings(
        self,
        pixi_path: str,
        theme: str,
        language: str,
        terminal: str,
        console_max_lines: int,
        clear_history: bool,
        ui_font: str,
        ui_font_size: int,
        mono_font: str,
        mono_font_size: int,
    ) -> None:
        self.state.update_settings(
            {
                "pixi_path": pixi_path,
                "theme": theme,
                "language": language,
                "terminal": terminal,
                "console_max_lines": console_max_lines,
                "imgui_ui_font": ui_font,
                "imgui_ui_font_size": ui_font_size,
                "imgui_mono_font": mono_font,
                "imgui_mono_font_size": mono_font_size,
            }
        )
        if clear_history:
            self.state.clear_recent()

        self.pixi = PixiClient(pixi_path)
        self.pixi.extra_env = self._pixi_env_extra()
        self._refresh_pixi_badge()

        i18n.set_language(language)
        self._pending_theme = theme
        self.console.set_max_lines(console_max_lines)
        self.fonts.request_update(
            ui_font,
            float(ui_font_size),
            mono_font,
            float(mono_font_size),
        )
        self.set_status("Settings saved")

    def show_task(self, task: TaskInfo) -> None:
        self._select_tab = "tasks"
        self.tasks_tab.focus_task(task)

    def open_workspace_folder(self) -> None:
        if self.workspace:
            open_in_explorer(str(self.workspace.root))

    def open_path(self, path: str) -> None:
        if path:
            open_in_explorer(path)

    def on_manifest_saved(self, path: Path) -> None:
        if self.workspace and path.resolve() == self.workspace.manifest.resolve():
            self.set_status("Manifest saved; refreshing environment…")
            self.refresh_current()

    def help_async(self, command: List[str], callback: Callable[[str], None]) -> None:
        def worker():
            return self.pixi.help_text(command)

        self.run_async(worker, callback, lambda exc: callback(str(exc)))

    def set_status(self, text: str, danger: bool = False) -> None:
        self.status_text = i18n.translate_dynamic(text)
        self.status_danger = danger

    def _report_error(self, title: str, exc: Exception) -> None:
        if isinstance(exc, PixiError):
            details = exc.details
            message = str(exc).splitlines()[0] if str(exc) else "Pixi command failed"
        else:
            details = (
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                if exc.__traceback__ is not None
                else str(exc)
            )
            message = str(exc) or exc.__class__.__name__
        self.console.append_system("[error] " + message, "error")
        if details:
            self.console.append_system(details, "error")
        self.modals.show_error(title, message, details=details)
        self.set_status(message, danger=True)


def main(initial_path: Optional[Path] = None) -> None:
    set_windows_app_id()
    app = ImGuiMainApp(initial_path=initial_path)

    runner_params = hello_imgui.RunnerParams()
    runner_params.app_window_params.window_title = "Pixi Environment Manager"
    runner_params.app_window_params.window_geometry.size = (1280, 820)
    runner_params.app_window_params.restore_previous_geometry = True
    runner_params.ini_folder_type = hello_imgui.IniFolderType.app_user_config_folder

    runner_params.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.no_default_window
    )
    runner_params.imgui_window_params.show_menu_bar = False
    runner_params.imgui_window_params.show_status_bar = False
    runner_params.imgui_window_params.remember_theme = False
    runner_params.imgui_window_params.tweaked_theme.theme = (
        hello_imgui.ImGuiTheme_.imgui_colors_dark
        if app.theme.name == "dark"
        else hello_imgui.ImGuiTheme_.imgui_colors_light
    )

    runner_params.fps_idling.enable_idling = True
    runner_params.fps_idling.fps_idle = 8.0
    runner_params.fps_idling.time_active_after_last_event = 0.5
    runner_params.fps_idling.fps_max = 60.0

    runner_params.callbacks.load_additional_fonts = app.on_load_fonts
    runner_params.callbacks.setup_imgui_style = app.theme.apply
    runner_params.callbacks.post_init = app.on_post_init
    runner_params.callbacks.pre_new_frame = app.on_pre_new_frame
    runner_params.callbacks.show_gui = app.render_gui
    runner_params.callbacks.before_exit = app.on_before_exit

    asyncio.run(immapp.run_async(runner_params))
