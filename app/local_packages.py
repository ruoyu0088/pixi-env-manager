"""Local / editable Pixi package inspection, discovery, and CLI argument helpers."""

from __future__ import annotations

import configparser
import json
import os
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .manifest import normalize_package_name

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]


@dataclass
class LocalDirInfo:
    path: Path
    name: str = ""
    version: str = ""
    manifest_file: str = ""  # "pyproject.toml" | "setup.cfg" | "setup.py" | ""

    @property
    def valid(self) -> bool:
        return bool(self.manifest_file)


def file_url_to_path(url: str) -> str:
    """Convert a PEP 610 file:// URL to a local filesystem path."""
    raw = (url or "").strip()
    if not raw.lower().startswith("file://"):
        return ""
    parsed = urllib.parse.urlparse(raw)
    path = urllib.parse.unquote(parsed.path or "")
    # Windows file:///C:/Users/... -> C:/Users/...
    if os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{path}"
    return os.path.normpath(path) if path else ""


def inspect_local_package_dir(directory: Path) -> LocalDirInfo:
    """Inspect a local Python package directory to auto-detect name and version."""
    folder = Path(directory).expanduser()
    info = LocalDirInfo(path=folder)
    if not folder.is_dir():
        return info

    pyproject = folder / "pyproject.toml"
    if pyproject.is_file():
        info.manifest_file = "pyproject.toml"
        if tomllib is not None:
            try:
                data = tomllib.loads(pyproject.read_text(encoding="utf-8-sig"))
                project = data.get("project")
                if isinstance(project, dict):
                    if project.get("name"):
                        info.name = str(project["name"]).strip()
                    if project.get("version"):
                        info.version = str(project["version"]).strip()
                if not info.name:
                    poetry = (data.get("tool") or {}).get("poetry")
                    if isinstance(poetry, dict):
                        if poetry.get("name"):
                            info.name = str(poetry["name"]).strip()
                        if poetry.get("version"):
                            info.version = str(poetry["version"]).strip()
            except Exception:
                pass
        if not info.name:
            info.name = folder.name
        return info

    setup_cfg = folder / "setup.cfg"
    if setup_cfg.is_file():
        info.manifest_file = "setup.cfg"
        try:
            parser = configparser.ConfigParser()
            parser.read(setup_cfg, encoding="utf-8-sig")
            if parser.has_section("metadata"):
                info.name = parser.get("metadata", "name", fallback="").strip()
                info.version = parser.get("metadata", "version", fallback="").strip()
        except Exception:
            pass
        if not info.name:
            info.name = folder.name
        return info

    setup_py = folder / "setup.py"
    if setup_py.is_file():
        info.manifest_file = "setup.py"
        try:
            text = setup_py.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"""name\s*=\s*['"]([^'"]+)['"]""", text)
            if m:
                info.name = m.group(1).strip()
            v = re.search(r"""version\s*=\s*['"]([^'"]+)['"]""", text)
            if v:
                info.version = v.group(1).strip()
        except OSError:
            pass
        if not info.name:
            info.name = folder.name
        return info

    return info


def path_to_file_url(path: str) -> str:
    """Convert a local filesystem path to a PEP 508 file:/// URL."""
    raw = (path or "").strip().strip('"')
    if not raw:
        return ""
    p = Path(os.path.expanduser(raw))
    try:
        p = p.resolve()
    except OSError:
        p = Path(os.path.abspath(str(p)))
    return p.as_uri()


def build_add_local_args(
    name: str,
    path: str,
    *,
    editable: bool = True,
    feature: str = "",
    absolute_path: bool = True,
) -> List[str]:
    """Build native ``pixi add --pypi`` arguments for a local package.

    When ``absolute_path`` is True, uses PEP 508 ``name @ file:///...`` syntax
    so Pixi keeps the absolute path in ``pixi.toml``. When False, uses
    ``--path <dir>`` so Pixi stores a path relative to ``pixi.toml``.
    """
    pkg_name = (name or "").strip()
    pkg_path = (path or "").strip().strip('"')
    if absolute_path:
        args: List[str] = ["add", "--pypi"]
        if editable:
            args.append("--editable")
        args.append(f"{pkg_name} @ {path_to_file_url(pkg_path)}")
    else:
        args = ["add", "--pypi", pkg_name, "--path", pkg_path]
        if editable:
            args.append("--editable")
    feat = (feature or "").strip()
    if feat and feat != "default":
        args.extend(["--feature", feat])
    return args


def build_remove_local_args(name: str, *, feature: str = "") -> List[str]:
    """Build native ``pixi remove --pypi <name> [--feature <feature>]`` arguments."""
    pkg_name = (name or "").strip()
    args: List[str] = ["remove", "--pypi", pkg_name]
    feat = (feature or "").strip()
    if feat and feat != "default":
        args.extend(["--feature", feat])
    return args


def _site_packages_dirs(prefix: str) -> List[Path]:
    if not prefix:
        return []
    root = Path(prefix)
    if not root.is_dir():
        return []
    candidates: List[Path] = []
    win_sp = root / "Lib" / "site-packages"
    if win_sp.is_dir():
        candidates.append(win_sp)
    lib_dir = root / "lib"
    if lib_dir.is_dir():
        for sp in lib_dir.glob("python*/site-packages"):
            if sp.is_dir():
                candidates.append(sp)
    return candidates


def _read_dist_metadata(dist_info: Path) -> Dict[str, str]:
    result = {"name": "", "version": ""}
    meta = dist_info / "METADATA"
    if not meta.is_file():
        return result
    try:
        for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                break
            low = line.lower()
            if low.startswith("name:") and not result["name"]:
                result["name"] = line.split(":", 1)[1].strip()
            elif low.startswith("version:") and not result["version"]:
                result["version"] = line.split(":", 1)[1].strip()
            if result["name"] and result["version"]:
                break
    except OSError:
        pass
    return result


def scan_site_packages_local(prefix: str) -> Dict[str, Dict[str, Any]]:
    """Scan an environment's site-packages for PEP 610 editable/local installs.

    Filters out conda build-time ``direct_url.json`` artifacts (non-editable
    ``feedstock_root`` / ``rattler-build`` paths that do not exist locally).
    """
    found: Dict[str, Dict[str, Any]] = {}
    for sp in _site_packages_dirs(prefix):
        try:
            entries = list(sp.glob("*.dist-info/direct_url.json"))
        except OSError:
            continue
        for du_path in entries:
            try:
                data = json.loads(du_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
            url = str(data.get("url") or "")
            if not url.lower().startswith("file://"):
                continue
            dir_info = data.get("dir_info")
            is_editable = isinstance(dir_info, dict) and bool(dir_info.get("editable"))
            local_path = file_url_to_path(url)
            if not local_path:
                continue
            path_exists = Path(local_path).exists()
            # Non-editable conda packages often record CI build dirs (feedstock_root, D:\bld\...)
            if not is_editable:
                low = local_path.lower()
                if not path_exists or "feedstock_root" in low or "rattler-build" in low or "\\bld\\" in low:
                    continue
            dist_info = du_path.parent
            meta = _read_dist_metadata(dist_info)
            name = meta["name"] or dist_info.name.split("-", 1)[0]
            norm = normalize_package_name(name)
            found[norm] = {
                "name": name,
                "version": meta["version"],
                "local_path": local_path,
                "editable": is_editable,
                "exists": path_exists,
            }
    return found


def resolve_manifest_local_path(manifest: Path, raw_path: str) -> str:
    """Resolve a manifest-declared path (relative or absolute) against manifest.parent."""
    text = (raw_path or "").strip()
    if not text:
        return ""
    p = Path(text).expanduser()
    if not p.is_absolute():
        p = Path(manifest).parent / p
    try:
        return str(p.resolve())
    except OSError:
        return os.path.normpath(str(p))
