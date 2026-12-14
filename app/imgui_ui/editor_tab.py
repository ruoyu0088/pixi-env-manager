"""TOML manifest editor tab backed by imgui_color_text_edit.TextEditor."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

from imgui_bundle import ImVec2, imgui, imgui_color_text_edit as cte

from .. import i18n
from ..models import WorkspaceData
from .theme import copy_text

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


class ImGuiEditorTab:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.path: Optional[Path] = None
        self._original_text = ""
        self._newline = "\n"
        self._bom = False
        self._saved_mtime: Optional[float] = None
        self._dirty = False
        self._syntax_ok: Optional[bool] = None
        self._syntax_error = ""
        self._last_checked_text = ""

        self.editor = cte.TextEditor()
        self.editor.set_show_line_numbers_enabled(True)
        self.editor.set_show_current_line_highlight_enabled(False)
        self.editor.set_show_whitespaces_enabled(False)
        self.editor.set_tab_size(2)
        self.editor.set_insert_spaces_on_tabs(True)
        self.editor.set_find_replace_enabled(True)
        lang = cte.TextEditor.lookup_language("TOML") or cte.TextEditor.lookup_language("Python")
        if lang is not None:
            self.editor.set_language(lang)
        self.apply_theme(app.theme.name)

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def apply_theme(self, theme_name: str) -> None:
        if theme_name == "dark":
            self.editor.set_palette(cte.TextEditor.get_dark_palette())
        else:
            self.editor.set_palette(cte.TextEditor.get_light_palette())

    def set_workspace(self, workspace: Optional[WorkspaceData]) -> None:
        self.workspace = workspace
        if workspace is None:
            self.path = None
            self._original_text = ""
            self._dirty = False
            self._saved_mtime = None
            self._syntax_ok = None
            self._syntax_error = ""
            self.editor.set_text("")
            self.editor.set_read_only_enabled(True)
            return
        self.load_file(workspace.manifest)

    @staticmethod
    def _safe_mtime(path: Path) -> Optional[float]:
        try:
            return path.stat().st_mtime
        except OSError:
            return None

    def load_file(self, path: Path) -> None:
        self.path = path
        try:
            raw_bytes = path.read_bytes()
        except OSError as exc:
            self.app.modals.show_error("Failed to open file", str(exc))
            return
        self._bom = raw_bytes.startswith(b"\xef\xbb\xbf")
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        self._newline = "\r\n" if "\r\n" in text else "\n"
        normalized = text.replace("\r\n", "\n")
        self._original_text = normalized
        self._saved_mtime = self._safe_mtime(path)
        self._dirty = False
        self.editor.set_read_only_enabled(False)
        self.editor.set_text(normalized)
        self._validate(normalized)

    def reload_if_clean(self) -> None:
        if self.path and not self._dirty:
            self.load_file(self.path)

    def _validate(self, content: str) -> None:
        self._last_checked_text = content
        if tomllib is None or self.path is None:
            self._syntax_ok = None
            self._syntax_error = ""
            return
        try:
            tomllib.loads(content)
            self._syntax_ok = True
            self._syntax_error = ""
        except Exception as exc:
            self._syntax_ok = False
            self._syntax_error = str(exc)

    def save(self, after_save: Optional[Callable[[], None]] = None) -> bool:
        if self.path is None:
            return False
        content = self.editor.get_text()
        self._validate(content)
        if self._syntax_ok is False:
            self.app.modals.show_confirm(
                "TOML syntax error",
                f"{self._syntax_error}\n\n" + i18n.t("Save anyway?"),
                on_yes=lambda: self._write_file(content, after_save),
                yes_label="Save",
                danger=True,
            )
            return False

        current_mtime = self._safe_mtime(self.path)
        if (
            self._saved_mtime is not None
            and current_mtime is not None
            and abs(current_mtime - self._saved_mtime) > 0.5
        ):
            self.app.modals.show_confirm(
                "File changed on disk",
                i18n.t("The file has been modified externally. Overwrite it?"),
                on_yes=lambda: self._write_file(content, after_save),
                yes_label="Overwrite",
                danger=True,
            )
            return False

        return self._write_file(content, after_save)

    def _write_file(
        self, content: str, after_save: Optional[Callable[[], None]] = None
    ) -> bool:
        if self.path is None:
            return False
        out = content.replace("\n", self._newline)
        data = out.encode("utf-8")
        if self._bom:
            data = b"\xef\xbb\xbf" + data
        try:
            self.path.write_bytes(data)
        except OSError as exc:
            self.app.modals.show_error("Save failed", str(exc))
            return False
        self._original_text = content
        self._saved_mtime = self._safe_mtime(self.path)
        self._dirty = False
        self.app.on_manifest_saved(self.path)
        if after_save is not None:
            after_save()
        return True

    def confirm_before_switch(self, on_proceed: Callable[[], None]) -> None:
        if not self._dirty:
            on_proceed()
            return
        self.app.modals.show_yes_no_cancel(
            "Unsaved changes",
            i18n.t("Save changes to pixi.toml before continuing?"),
            on_yes=lambda: self.save(after_save=on_proceed),
            on_no=lambda: (setattr(self, "_dirty", False), on_proceed()),
        )

    def render(self) -> None:
        c = self.app.theme.colors

        # Header
        imgui.text_unformatted(i18n.t("Manifest Editor"))
        imgui.same_line()
        path_label = str(self.path) if self.path else i18n.t("No file open")
        if self._dirty:
            path_label += "  *"
        imgui.text_colored(c["warning"] if self._dirty else c["muted"], path_label)
        imgui.separator()

        # Toolbar
        imgui.begin_disabled(self.path is None)
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Save  Ctrl+S")):
                self.save()
        imgui.same_line()
        if imgui.button(i18n.t("Reload")):
            if self._dirty:
                self.app.modals.show_confirm(
                    "Reload",
                    i18n.t("Discard unsaved changes and reload from disk?"),
                    on_yes=lambda: self.path and self.load_file(self.path),
                    danger=True,
                )
            elif self.path:
                self.load_file(self.path)
        imgui.same_line()
        if imgui.button(i18n.t("Find  Ctrl+F")):
            self.editor.open_find_replace_window()
        imgui.same_line()
        if imgui.button(i18n.t("Copy Path")) and self.path:
            copy_text(str(self.path))
        imgui.same_line()
        if imgui.button(i18n.t("Open Folder")) and self.path:
            self.app.open_path(str(self.path.parent))
        imgui.end_disabled()

        # Keyboard shortcuts when editor tab is active
        io = imgui.get_io()
        if self.path is not None and io.key_ctrl:
            if imgui.is_key_pressed(imgui.Key.s, False):
                self.save()
            elif imgui.is_key_pressed(imgui.Key.f, False):
                self.editor.open_find_replace_window()

        # Syntax status line
        imgui.same_line()
        if self._syntax_ok is True:
            imgui.text_colored(c["success"], i18n.t("TOML OK"))
        elif self._syntax_ok is False:
            imgui.text_colored(c["danger"], f"TOML: {self._syntax_error.splitlines()[0]}")

        imgui.spacing()

        # Editor surface
        avail_h = max(120.0, imgui.get_content_region_avail().y)
        self.app.fonts.push_mono()
        self.editor.render("##manifest_editor", ImVec2(-1, avail_h))
        self._draw_current_line_highlight()
        imgui.pop_font()

        # Track modifications & validate live
        if self.path is not None:
            current_text = self.editor.get_text()
            self._dirty = current_text != self._original_text
            if current_text != self._last_checked_text:
                self._validate(current_text)

    def _draw_current_line_highlight(self) -> None:
        """Draw a crisp full-width highlight band across the current cursor line."""
        if self.path is None or not imgui.is_item_visible():
            return
        cur = self.editor.get_main_cursor_position()
        line_pos = cte.TextEditor.DocPos(cur.line, 0)
        if not self.editor.is_doc_pos_visible(line_pos):
            return
        r_min = imgui.get_item_rect_min()
        r_max = imgui.get_item_rect_max()
        line_h = self.editor.get_line_height()
        if line_h <= 0:
            return
        y0 = self.editor.doc_pos2_screen_pos(line_pos).y
        y1 = y0 + line_h
        sb = imgui.get_style().scrollbar_size
        clip_top = r_min.y + 1.0
        clip_bottom = r_max.y - sb - 1.0
        if y1 <= clip_top or y0 >= clip_bottom:
            return
        y0 = max(clip_top, y0)
        y1 = min(clip_bottom, y1)
        x0 = r_min.x + max(0.0, self.editor.get_text_left_margin() - 4.0)
        x1 = r_max.x - sb - 2.0
        if x1 <= x0:
            return
        dl = imgui.get_window_draw_list()
        if self.app.theme.name == "dark":
            fill = imgui.get_color_u32(imgui.ImVec4(0.38, 0.65, 0.98, 0.14))
            edge = imgui.get_color_u32(imgui.ImVec4(0.38, 0.65, 0.98, 0.32))
        else:
            fill = imgui.get_color_u32(imgui.ImVec4(0.15, 0.39, 0.92, 0.09))
            edge = imgui.get_color_u32(imgui.ImVec4(0.15, 0.39, 0.92, 0.24))
        dl.add_rect_filled(ImVec2(x0, y0), ImVec2(x1, y1), fill)
        dl.add_line(ImVec2(x0, y0), ImVec2(x1, y0), edge, 1.0)
        dl.add_line(ImVec2(x0, y1), ImVec2(x1, y1), edge, 1.0)
