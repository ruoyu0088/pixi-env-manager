"""Workspace-local settings stored next to the Pixi manifest."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

CONFIG_NAME = ".pixi-env-manager.json"
NO_LINK_ENV = {
    "PIXI_NO_HARD_LINKS": "true",
    "PIXI_NO_SYMBOLIC_LINKS": "true",
    "PIXI_NO_REF_LINKS": "true",
}


def config_path(manifest: Path) -> Path:
    return Path(manifest).parent / CONFIG_NAME


def load(manifest: Path) -> Dict[str, Any]:
    path = config_path(manifest)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def no_links(manifest: Path) -> bool:
    return bool(load(manifest).get("no_links"))


def no_link_env() -> Dict[str, str]:
    return dict(NO_LINK_ENV)


def _write(manifest: Path, data: Dict[str, Any]) -> None:
    path = config_path(manifest)
    if not data:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(
        prefix=".pixi-env-manager-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def set_no_links(manifest: Path, enabled: bool) -> None:
    data = load(manifest)
    if enabled:
        data["no_links"] = True
    else:
        data.pop("no_links", None)
    _write(manifest, data)
