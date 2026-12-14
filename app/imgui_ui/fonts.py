"""System font discovery and runtime font management for Dear ImGui 1.93+."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from imgui_bundle import hello_imgui, imgui

FONT_EXTENSIONS = {".ttf", ".ttc", ".otf"}


@dataclass(frozen=True)
class SystemFont:
    name: str
    path: str


def _windows_font_dirs() -> List[Path]:
    dirs: List[Path] = []
    windir = os.environ.get("WINDIR", r"C:\Windows")
    dirs.append(Path(windir) / "Fonts")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    return [d for d in dirs if d.is_dir()]


def discover_system_fonts() -> List[SystemFont]:
    """Enumerate installed TrueType/OpenType fonts on the system."""
    found_by_path: Dict[str, SystemFont] = {}

    if os.name == "nt":
        try:
            import winreg

            font_dirs = _windows_font_dirs()
            reg_locations = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            ]
            for hive, subkey in reg_locations:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        count = winreg.QueryInfoKey(key)[1]
                        for i in range(count):
                            try:
                                raw_name, raw_val, _ = winreg.EnumValue(key, i)
                            except OSError:
                                continue
                            if not isinstance(raw_val, str) or not raw_val.strip():
                                continue
                            candidate = Path(raw_val)
                            if not candidate.is_absolute():
                                resolved = None
                                for d in font_dirs:
                                    p = d / raw_val
                                    if p.is_file():
                                        resolved = p
                                        break
                                if resolved is None:
                                    continue
                                candidate = resolved
                            if not candidate.is_file():
                                continue
                            if candidate.suffix.lower() not in FONT_EXTENSIONS:
                                continue
                            norm = os.path.normcase(str(candidate))
                            display = str(raw_name)
                            for suffix in (" (TrueType)", " (OpenType)", " (All res)"):
                                if display.endswith(suffix):
                                    display = display[: -len(suffix)]
                            if norm not in found_by_path:
                                found_by_path[norm] = SystemFont(name=display, path=str(candidate))
                except OSError:
                    continue
        except ImportError:
            pass

        # Also scan font directories for any fonts not registered in the registry
        for d in _windows_font_dirs():
            try:
                for entry in d.iterdir():
                    if not entry.is_file() or entry.suffix.lower() not in FONT_EXTENSIONS:
                        continue
                    norm = os.path.normcase(str(entry))
                    if norm not in found_by_path:
                        found_by_path[norm] = SystemFont(name=entry.stem, path=str(entry))
            except OSError:
                continue
    else:
        search_dirs = [
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local/share/fonts",
            Path.home() / ".fonts",
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            Path.home() / "Library/Fonts",
        ]
        for root in search_dirs:
            if not root.is_dir():
                continue
            for entry in root.rglob("*"):
                if entry.is_file() and entry.suffix.lower() in FONT_EXTENSIONS:
                    norm = os.path.normcase(str(entry))
                    if norm not in found_by_path:
                        found_by_path[norm] = SystemFont(name=entry.stem, path=str(entry))

    fonts = list(found_by_path.values())
    fonts.sort(key=lambda item: item.name.lower())
    return fonts


def _first_existing(candidates: List[Path]) -> Optional[str]:
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    return None


def default_cjk_fallback_path() -> Optional[str]:
    if os.name == "nt":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        return _first_existing(
            [
                windir / "msyh.ttc",
                windir / "msyh.ttf",
                windir / "YuGothM.ttc",
                windir / "meiryo.ttc",
                windir / "simhei.ttf",
                windir / "simsun.ttc",
                windir / "malgun.ttf",
            ]
        )
    return _first_existing(
        [
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
            Path("/System/Library/Fonts/PingFang.ttc"),
        ]
    )


def default_ui_font_path() -> Optional[str]:
    if os.name == "nt":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        return _first_existing(
            [
                windir / "msyh.ttc",
                windir / "msyh.ttf",
                windir / "YuGothM.ttc",
                windir / "meiryo.ttc",
                windir / "segoeui.ttf",
            ]
        )
    return default_cjk_fallback_path()


def default_mono_font_path() -> Optional[str]:
    if os.name == "nt":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        local_fonts = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
        return _first_existing(
            [
                local_fonts / "CascadiaMono.ttf",
                windir / "CascadiaMono.ttf",
                windir / "consola.ttf",
                windir / "lucon.ttf",
                windir / "msyh.ttc",
            ]
        )
    return _first_existing(
        [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            Path("/System/Library/Fonts/Menlo.ttc"),
        ]
    )


class FontManager:
    """Manages UI and Monospace ImGui fonts with live reload support."""

    def __init__(
        self,
        ui_font_path: str = "",
        ui_font_size: float = 16.0,
        mono_font_path: str = "",
        mono_font_size: float = 15.0,
    ) -> None:
        self.ui_font_path = ui_font_path
        self.ui_font_size = self._clamp_size(ui_font_size, 16.0)
        self.mono_font_path = mono_font_path
        self.mono_font_size = self._clamp_size(mono_font_size, 15.0)

        self.ui_font: Optional[imgui.ImFont] = None
        self.mono_font: Optional[imgui.ImFont] = None
        self._pending_reload = False
        self._loaded_cache: Dict[Tuple[str, bool], imgui.ImFont] = {}
        self._system_fonts: Optional[List[SystemFont]] = None
        self.last_error: str = ""

    @staticmethod
    def _clamp_size(value: float, fallback: float) -> float:
        try:
            num = float(value)
        except (TypeError, ValueError):
            num = fallback
        return max(11.0, min(32.0, num))

    def system_fonts(self) -> List[SystemFont]:
        if self._system_fonts is None:
            self._system_fonts = discover_system_fonts()
        return self._system_fonts

    def refresh_system_fonts(self) -> List[SystemFont]:
        self._system_fonts = discover_system_fonts()
        return self._system_fonts

    def resolved_ui_path(self) -> Optional[str]:
        if self.ui_font_path and Path(self.ui_font_path).is_file():
            return self.ui_font_path
        return default_ui_font_path()

    def resolved_mono_path(self) -> Optional[str]:
        if self.mono_font_path and Path(self.mono_font_path).is_file():
            return self.mono_font_path
        return default_mono_font_path()

    def request_update(
        self,
        ui_font_path: str,
        ui_font_size: float,
        mono_font_path: str,
        mono_font_size: float,
    ) -> None:
        self.ui_font_path = (ui_font_path or "").strip()
        self.ui_font_size = self._clamp_size(ui_font_size, 16.0)
        self.mono_font_path = (mono_font_path or "").strip()
        self.mono_font_size = self._clamp_size(mono_font_size, 15.0)
        self._pending_reload = True

    def _load_font_with_fallback(
        self,
        primary_path: Optional[str],
        size: float,
        merge_cjk: bool = True,
    ) -> Optional[imgui.ImFont]:
        """Load a font file using ImGui 1.93 dynamic atlas, merging CJK fallback."""
        io = imgui.get_io()
        atlas = io.fonts
        if not primary_path or not Path(primary_path).is_file():
            return None

        cache_key = (os.path.normcase(primary_path), merge_cjk)
        if cache_key in self._loaded_cache:
            return self._loaded_cache[cache_key]

        try:
            cfg = imgui.ImFontConfig()
            cfg.oversample_h = 2
            cfg.oversample_v = 1
            font = atlas.add_font_from_file_ttf(primary_path, size, cfg)
            if font is None:
                return None

            # Merge a CJK fallback font so English-only fonts still display zh/ja cleanly.
            if merge_cjk:
                fallback = default_cjk_fallback_path()
                if fallback and os.path.normcase(fallback) != os.path.normcase(primary_path):
                    fb_cfg = imgui.ImFontConfig()
                    fb_cfg.merge_mode = True
                    fb_cfg.oversample_h = 1
                    fb_cfg.oversample_v = 1
                    atlas.add_font_from_file_ttf(fallback, size, fb_cfg)

            self._loaded_cache[cache_key] = font
            return font
        except Exception as exc:
            self.last_error = str(exc)
            return None

    def load_initial_fonts(self) -> None:
        """Called during hello_imgui callbacks.load_additional_fonts."""
        self.last_error = ""
        self._loaded_cache.clear()

        # Load UI font first so it becomes the default font
        ui_path = self.resolved_ui_path()
        if ui_path:
            params = hello_imgui.FontLoadingParams()
            params.inside_assets = False
            params.font_config = imgui.ImFontConfig()
            params.font_config.oversample_h = 2
            params.font_config.oversample_v = 1
            try:
                self.ui_font = hello_imgui.load_font(ui_path, self.ui_font_size, params)
                if self.ui_font is not None:
                    self._loaded_cache[(os.path.normcase(ui_path), True)] = self.ui_font
                    fallback = default_cjk_fallback_path()
                    if fallback and os.path.normcase(fallback) != os.path.normcase(ui_path):
                        fb_params = hello_imgui.FontLoadingParams()
                        fb_params.inside_assets = False
                        fb_params.merge_to_last_font = True
                        hello_imgui.load_font(fallback, self.ui_font_size, fb_params)
            except Exception as exc:
                self.last_error = str(exc)
                self.ui_font = None

        if self.ui_font is None:
            hello_imgui.load_font_ttf_with_font_awesome_icons(
                "fonts/DroidSans.ttf", self.ui_font_size
            )

        # Load monospace font
        mono_path = self.resolved_mono_path()
        if mono_path:
            if ui_path and os.path.normcase(mono_path) == os.path.normcase(ui_path) and self.ui_font is not None:
                self.mono_font = self.ui_font
            else:
                params = hello_imgui.FontLoadingParams()
                params.inside_assets = False
                params.font_config = imgui.ImFontConfig()
                params.font_config.oversample_h = 2
                params.font_config.oversample_v = 1
                try:
                    self.mono_font = hello_imgui.load_font(mono_path, self.mono_font_size, params)
                    if self.mono_font is not None:
                        self._loaded_cache[(os.path.normcase(mono_path), True)] = self.mono_font
                        fallback = default_cjk_fallback_path()
                        if fallback and os.path.normcase(fallback) != os.path.normcase(mono_path):
                            fb_params = hello_imgui.FontLoadingParams()
                            fb_params.inside_assets = False
                            fb_params.merge_to_last_font = True
                            hello_imgui.load_font(fallback, self.mono_font_size, fb_params)
                except Exception as exc:
                    self.last_error = str(exc)
                    self.mono_font = self.ui_font
        else:
            self.mono_font = self.ui_font

        if self.ui_font is not None:
            imgui.get_io().font_default = self.ui_font

    def apply_pending_updates(self) -> None:
        """Called in callbacks.pre_new_frame to switch fonts live without restart."""
        if not self._pending_reload:
            return
        self._pending_reload = False
        self.last_error = ""

        ui_path = self.resolved_ui_path()
        new_ui = self._load_font_with_fallback(ui_path, self.ui_font_size, merge_cjk=True)
        if new_ui is not None:
            self.ui_font = new_ui
            imgui.get_io().font_default = new_ui

        mono_path = self.resolved_mono_path()
        new_mono = self._load_font_with_fallback(mono_path, self.mono_font_size, merge_cjk=True)
        if new_mono is not None:
            self.mono_font = new_mono
        elif self.ui_font is not None:
            self.mono_font = self.ui_font

        style = imgui.get_style()
        style.font_size_base = self.ui_font_size

    def push_mono(self, size: Optional[float] = None) -> None:
        target_size = float(size if size is not None else self.mono_font_size)
        imgui.push_font(self.mono_font or self.ui_font, target_size)

    def push_ui(self, size: Optional[float] = None) -> None:
        target_size = float(size if size is not None else self.ui_font_size)
        imgui.push_font(self.ui_font, target_size)
