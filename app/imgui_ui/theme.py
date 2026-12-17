"""Thin theme adapter bridging pixi-env-manager tabs to imgui-kit's 12 global themes."""

from __future__ import annotations

from typing import Dict

from imgui_bundle import ImVec4

from imgui_kit import (
    ThemeConfig,
    ThemePalette,
    accent_button,
    copy_text,
    danger_button,
    get_theme,
    open_in_explorer,
    tooltip,
)

# App-pinned compact spacing applied across all themes
APP_THEME_CONFIG = ThemeConfig(
    window_padding=(8.0, 6.0),
    frame_padding=(7.0, 3.5),
    item_spacing=(5.0, 4.0),
    item_inner_spacing=(4.0, 3.0),
    cell_padding=(5.0, 3.0),
)


def palette_to_colors(p: ThemePalette) -> Dict[str, ImVec4]:
    # Pick a distinct purple/violet for local/editable packages with good contrast on both light and dark themes
    is_dark = (0.299 * p.window_bg.x + 0.587 * p.window_bg.y + 0.114 * p.window_bg.z) < 0.5
    local_col = ImVec4(0.75, 0.52, 1.0, 1.0) if is_dark else ImVec4(0.52, 0.18, 0.80, 1.0)
    return {
        "bg": p.window_bg,
        "panel": p.card_bg,
        "panel_alt": p.surface_alt,
        "border": p.border,
        "text": p.text,
        "muted": p.text_muted,
        "accent": p.accent,
        "accent_hover": p.accent_hover,
        "accent_active": p.accent_active,
        "selected": p.header,
        "selected_active": p.header_active,
        "success": p.green,
        "warning": p.amber,
        "danger": p.red,
        "danger_hover": p.red_hover,
        "local": local_col,
        "console_bg": p.stats_bg,
        "console_info": p.log_cmd,
        "console_err": p.log_err,
        "console_ok": p.log_ok,
        "topbar": p.card_bg,
        "row_bg": p.surface_alt,
        "text_on_accent": p.text_on_accent,
    }


class ImGuiTheme:
    """Proxy over imgui_kit.ThemePalette providing pixi-env-manager's `.colors` dict."""

    def __init__(self, palette_or_name: ThemePalette | str = "light") -> None:
        self._palette: ThemePalette = (
            palette_or_name if isinstance(palette_or_name, ThemePalette) else get_theme(palette_or_name, default="light")
        )
        self.colors: Dict[str, ImVec4] = palette_to_colors(self._palette)

    @property
    def palette(self) -> ThemePalette:
        return self._palette

    def sync(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.colors = palette_to_colors(palette)

    def __getattr__(self, item: str):
        return getattr(self._palette, item)

    def apply(self, name: str | None = None, config: ThemeConfig | None = None) -> None:
        if name is not None:
            self.sync(get_theme(name, default=self._palette.name))
        self._palette.apply(config)

    def accent_button(self):
        return accent_button(self._palette)

    def danger_button(self):
        return danger_button(self._palette)


__all__ = ["APP_THEME_CONFIG", "ImGuiTheme", "copy_text", "open_in_explorer", "tooltip"]
