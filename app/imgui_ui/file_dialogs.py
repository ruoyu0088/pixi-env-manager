"""Non-blocking native file/folder dialog helper backed by portable_file_dialogs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from imgui_bundle import portable_file_dialogs as pfd


@dataclass
class _PendingDialog:
    kind: str  # "file" | "folder"
    dialog: object
    callback: Callable[[str], None]


class NativeFileDialogManager:
    """Polls active native OS file/folder pickers each frame without blocking UI."""

    def __init__(self) -> None:
        self._pending: List[_PendingDialog] = []

    @property
    def active(self) -> bool:
        return bool(self._pending)

    def open_file(
        self,
        title: str,
        default_path: str = "",
        filters: Optional[List[str]] = None,
        callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        if callback is None:
            return
        dlg = pfd.open_file(title, default_path or "", filters)
        self._pending.append(_PendingDialog("file", dlg, callback))

    def select_folder(
        self,
        title: str,
        default_path: str = "",
        callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        if callback is None:
            return
        dlg = pfd.select_folder(title, default_path or "")
        self._pending.append(_PendingDialog("folder", dlg, callback))

    def poll(self) -> None:
        if not self._pending:
            return
        remaining: List[_PendingDialog] = []
        for item in self._pending:
            if item.dialog.ready(0):  # type: ignore[attr-defined]
                result = item.dialog.result()  # type: ignore[attr-defined]
                selected = ""
                if item.kind == "file":
                    if isinstance(result, list) and result:
                        selected = str(result[0])
                else:
                    selected = str(result or "")
                if selected:
                    item.callback(selected)
            else:
                remaining.append(item)
        self._pending = remaining
