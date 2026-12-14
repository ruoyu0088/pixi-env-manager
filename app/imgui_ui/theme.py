"""Theme palettes, ImGui style configuration, and small UI helpers."""

from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

from imgui_bundle import ImVec2, ImVec4, imgui

RGBA = Tuple[float, float, float, float]


def _hex(value: str, alpha: float = 1.0) -> ImVec4:
    raw = value.lstrip("#")
    r = int(raw[0:2], 16) / 255.0
    g = int(raw[2:4], 16) / 255.0
    b = int(raw[4:6], 16) / 255.0
    return ImVec4(r, g, b, alpha)


LIGHT_PALETTE: Dict[str, ImVec4] = {
    "bg": _hex("#F4F6FA"),
    "panel": _hex("#FFFFFF"),
    "panel_alt": _hex("#EEF2F8"),
    "border": _hex("#D5DCE6"),
    "text": _hex("#1B2430"),
    "muted": _hex("#475569"),
    "accent": _hex("#2563EB"),
    "accent_hover": _hex("#1D4ED8"),
    "accent_active": _hex("#1E40AF"),
    "selected": _hex("#DBEAFE"),
    "selected_active": _hex("#BFDBFE"),
    "success": _hex("#15803D"),
    "warning": _hex("#B45309"),
    "danger": _hex("#DC2626"),
    "danger_hover": _hex("#B91C1C"),
    "console_bg": _hex("#FAFBFC"),
    "console_info": _hex("#1D4ED8"),
    "console_err": _hex("#DC2626"),
    "console_ok": _hex("#15803D"),
    "topbar": _hex("#FFFFFF"),
    "row_bg": _hex("#F8FAFC"),
}

DARK_PALETTE: Dict[str, ImVec4] = {
    "bg": _hex("#181A20"),
    "panel": _hex("#20232B"),
    "panel_alt": _hex("#282C37"),
    "border": _hex("#343A48"),
    "text": _hex("#E6EAF2"),
    "muted": _hex("#94A0B4"),
    "accent": _hex("#3B82F6"),
    "accent_hover": _hex("#2563EB"),
    "accent_active": _hex("#1D4ED8"),
    "selected": _hex("#233B66"),
    "selected_active": _hex("#2E4D85"),
    "success": _hex("#4ADE80"),
    "warning": _hex("#FBBF24"),
    "danger": _hex("#F87171"),
    "danger_hover": _hex("#DC2626"),
    "console_bg": _hex("#14161B"),
    "console_info": _hex("#60A5FA"),
    "console_err": _hex("#F87171"),
    "console_ok": _hex("#4ADE80"),
    "topbar": _hex("#1E2129"),
    "row_bg": _hex("#252934"),
}


class ImGuiTheme:
    def __init__(self, name: str = "light") -> None:
        self.name = "dark" if name == "dark" else "light"
        self.colors: Dict[str, ImVec4] = DARK_PALETTE if self.name == "dark" else LIGHT_PALETTE

    def apply(self, name: Optional[str] = None) -> None:
        if name is not None:
            self.name = "dark" if name == "dark" else "light"
        self.colors = DARK_PALETTE if self.name == "dark" else LIGHT_PALETTE
        c = self.colors

        if self.name == "dark":
            imgui.style_colors_dark()
        else:
            imgui.style_colors_light()

        style = imgui.get_style()
        style.window_padding = ImVec2(10, 8)
        style.frame_padding = ImVec2(8, 4)
        style.cell_padding = ImVec2(6, 4)
        style.item_spacing = ImVec2(7, 5)
        style.item_inner_spacing = ImVec2(5, 4)
        style.scrollbar_size = 13.0
        style.window_rounding = 6.0
        style.child_rounding = 5.0
        style.frame_rounding = 4.0
        style.popup_rounding = 6.0
        style.scrollbar_rounding = 6.0
        style.grab_rounding = 4.0
        style.tab_rounding = 4.0
        style.tab_border_size = 1.0
        style.tab_bar_border_size = 2.0
        style.tab_bar_overline_size = 3.0
        style.window_border_size = 1.0
        style.child_border_size = 1.0
        style.frame_border_size = 1.0
        style.popup_border_size = 1.0

        set_col = style.set_color_
        set_col(imgui.Col_.window_bg, c["bg"])
        set_col(imgui.Col_.child_bg, c["panel"])
        set_col(imgui.Col_.popup_bg, c["panel"])
        set_col(imgui.Col_.border, c["border"])
        set_col(imgui.Col_.text, c["text"])
        set_col(imgui.Col_.text_disabled, c["muted"])
        set_col(imgui.Col_.frame_bg, c["panel_alt"])
        set_col(imgui.Col_.frame_bg_hovered, c["selected"])
        set_col(imgui.Col_.frame_bg_active, c["selected"])
        set_col(imgui.Col_.title_bg, c["panel_alt"])
        set_col(imgui.Col_.title_bg_active, c["panel_alt"])
        set_col(imgui.Col_.menu_bar_bg, c["topbar"])
        set_col(imgui.Col_.header, c["selected"])
        set_col(imgui.Col_.header_hovered, c["selected"])
        set_col(imgui.Col_.header_active, c["selected_active"])
        set_col(imgui.Col_.button, c["panel_alt"])
        set_col(imgui.Col_.button_hovered, c["selected"])
        set_col(imgui.Col_.button_active, c["selected_active"])
        if self.name == "dark":
            tab_idle = _hex("#20232B")
            tab_hover = _hex("#2E3647")
            tab_sel = _hex("#2563EB")
            tab_overline = _hex("#93C5FD")
            tab_dim_sel = _hex("#1D4ED8")
        else:
            tab_idle = _hex("#EDF1F7")
            tab_hover = _hex("#DCE6F5")
            tab_sel = _hex("#2563EB")
            tab_overline = _hex("#1D4ED8")
            tab_dim_sel = _hex("#3B82F6")

        set_col(imgui.Col_.tab, tab_idle)
        set_col(imgui.Col_.tab_hovered, tab_hover)
        set_col(imgui.Col_.tab_selected, tab_sel)
        set_col(imgui.Col_.tab_selected_overline, tab_overline)
        set_col(imgui.Col_.tab_dimmed, tab_idle)
        set_col(imgui.Col_.tab_dimmed_selected, tab_dim_sel)
        set_col(imgui.Col_.tab_dimmed_selected_overline, tab_overline)
        set_col(imgui.Col_.table_header_bg, c["panel_alt"])
        set_col(imgui.Col_.table_border_strong, c["border"])
        set_col(imgui.Col_.table_border_light, c["border"])
        set_col(imgui.Col_.table_row_bg, c["panel"])
        set_col(imgui.Col_.table_row_bg_alt, c["row_bg"])
        set_col(imgui.Col_.separator, c["border"])
        set_col(imgui.Col_.check_mark, c["accent"])
        set_col(imgui.Col_.slider_grab, c["accent"])
        set_col(imgui.Col_.slider_grab_active, c["accent_active"])
        set_col(imgui.Col_.text_selected_bg, ImVec4(c["accent"].x, c["accent"].y, c["accent"].z, 0.30))

    @contextmanager
    def accent_button(self) -> Iterator[None]:
        c = self.colors
        imgui.push_style_color(imgui.Col_.button, c["accent"])
        imgui.push_style_color(imgui.Col_.button_hovered, c["accent_hover"])
        imgui.push_style_color(imgui.Col_.button_active, c["accent_active"])
        imgui.push_style_color(imgui.Col_.text, ImVec4(1.0, 1.0, 1.0, 1.0))
        try:
            yield
        finally:
            imgui.pop_style_color(4)

    @contextmanager
    def danger_button(self) -> Iterator[None]:
        c = self.colors
        imgui.push_style_color(imgui.Col_.button, c["danger"])
        imgui.push_style_color(imgui.Col_.button_hovered, c["danger_hover"])
        imgui.push_style_color(imgui.Col_.button_active, c["danger_hover"])
        imgui.push_style_color(imgui.Col_.text, ImVec4(1.0, 1.0, 1.0, 1.0))
        try:
            yield
        finally:
            imgui.pop_style_color(4)


def copy_text(text: str) -> None:
    if text:
        imgui.set_clipboard_text(text)


def open_in_explorer(path: str) -> None:
    if not path:
        return
    target = Path(path)
    if target.is_file():
        target = target.parent
    if not target.exists():
        return
    if os.name == "nt":
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
        except OSError:
            subprocess.Popen(["explorer", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def tooltip(text: str) -> None:
    if text and imgui.is_item_hovered(imgui.HoveredFlags_.delay_short):
        imgui.begin_tooltip()
        imgui.push_text_wrap_pos(imgui.get_font_size() * 34.0)
        imgui.text_unformatted(text)
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()
