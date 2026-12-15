"""Application window icon paths and Windows native HWND icon helper."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_KEEP_HANDLES: List[int] = []


def icon_ico_path() -> Optional[Path]:
    path = _ASSETS_DIR / "icon.ico"
    return path if path.is_file() else None


def icon_png_path() -> Optional[Path]:
    path = _ASSETS_DIR / "icon.png"
    return path if path.is_file() else None


def set_windows_app_id(app_id: str = "PixiEnvManager.Desktop") -> None:
    """Set explicit AppUserModelID so Windows taskbar uses our app icon."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def _find_own_hwnd(window_title: str = "") -> int:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    if window_title:
        hwnd = user32.FindWindowW(None, window_title)
        if hwnd:
            return int(hwnd)

    pid = os.getpid()
    found: List[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd, _lparam):
        proc_id = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value == pid and user32.IsWindowVisible(hwnd):
            found.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(_enum_cb, 0)
    if found:
        return found[0]
    return int(user32.GetActiveWindow() or 0)


def apply_win32_window_icon(window_title: str = "Pixi Environment Manager") -> bool:
    """Apply multi-resolution icon.ico to the current process's Win32 window."""
    if os.name != "nt":
        return False
    ico = icon_ico_path()
    if ico is None:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = _find_own_hwnd(window_title)
        if not hwnd:
            return False

        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]

        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1

        h_small = user32.LoadImageW(None, str(ico), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = user32.LoadImageW(None, str(ico), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        if h_small:
            _KEEP_HANDLES.append(int(h_small))
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
        if h_big:
            _KEEP_HANDLES.append(int(h_big))
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
        return bool(h_small or h_big)
    except Exception:
        return False
