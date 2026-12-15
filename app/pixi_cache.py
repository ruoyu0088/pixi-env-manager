"""Timestamp-validated disk & memory cache for Pixi workspace metadata and packages.

Avoids spawning multiple ``pixi`` subprocesses (``pixi info``, ``pixi task list``,
``pixi list``, ``pixi lock --check``) when the manifest, lock file, workspace
config, pixi executable, and environment directories have not changed on disk.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import EnvInfo, Package, TaskInfo, WorkspaceData

CACHE_SCHEMA_VERSION = 1


def default_cache_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "PixiEnvManager" / "cache" / "workspaces"
    return Path.home() / ".pixi-env-manager" / "cache" / "workspaces"


def _stat_sig(path: Path) -> Optional[List[int]]:
    """Return [mtime_ns, size] for a file or directory, or None if missing."""
    try:
        st = path.stat()
        return [int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        return None


def _norm_manifest_key(manifest: Path) -> str:
    try:
        resolved = str(manifest.resolve())
    except OSError:
        resolved = os.path.abspath(str(manifest))
    return os.path.normcase(resolved)


def workspace_stamp(manifest: Path, pixi_executable: str = "") -> Dict[str, Any]:
    """Compute a fast filesystem timestamp fingerprint for a Pixi workspace."""
    manifest = Path(manifest)
    root = manifest.parent
    exe_path = Path(pixi_executable) if pixi_executable else None
    return {
        "manifest": _stat_sig(manifest),
        "lock": _stat_sig(root / "pixi.lock"),
        "workspace_config": _stat_sig(root / ".pixi-env-manager.json"),
        "pixi_envs_dir": _stat_sig(root / ".pixi" / "envs"),
        "pixi_exe": [
            os.path.normcase(str(exe_path)) if exe_path else "",
            _stat_sig(exe_path) if exe_path else None,
        ],
    }


def env_prefix_stamp(prefix: str) -> Dict[str, Any]:
    """Compute a fast timestamp fingerprint for an installed Pixi environment."""
    if not prefix:
        return {"prefix": None}
    root = Path(prefix)
    sig: Dict[str, Any] = {
        "prefix": _stat_sig(root),
        "conda_meta": _stat_sig(root / "conda-meta"),
    }
    # Catch PyPI installs/uninstalls inside the environment as well.
    if os.name == "nt":
        sig["site_packages"] = _stat_sig(root / "Lib" / "site-packages")
    else:
        sig["lib"] = _stat_sig(root / "lib")
    return sig


def _serialize_env(env: EnvInfo) -> Dict[str, Any]:
    return {
        "name": env.name,
        "prefix": env.prefix,
        "features": list(env.features),
        "dependencies": list(env.dependencies),
        "pypi_dependencies": list(env.pypi_dependencies),
        "tasks": list(env.tasks),
        "channels": list(env.channels),
        "platform": env.platform,
    }


def _deserialize_env(raw: Dict[str, Any]) -> EnvInfo:
    return EnvInfo(
        name=str(raw.get("name") or "default"),
        prefix=str(raw.get("prefix") or ""),
        features=[str(x) for x in raw.get("features") or []],
        dependencies=[str(x) for x in raw.get("dependencies") or []],
        pypi_dependencies=[str(x) for x in raw.get("pypi_dependencies") or []],
        tasks=[str(x) for x in raw.get("tasks") or []],
        channels=[str(x) for x in raw.get("channels") or []],
        platform=str(raw.get("platform") or ""),
    )


def _serialize_task(task: TaskInfo) -> Dict[str, Any]:
    return {
        "name": task.name,
        "cmd": task.cmd,
        "description": task.description,
        "cwd": task.cwd,
        "depends_on": list(task.depends_on),
        "args": task.args,
        "env": task.env,
        "feature": task.feature,
    }


def _deserialize_task(raw: Dict[str, Any]) -> TaskInfo:
    return TaskInfo(
        name=str(raw.get("name") or ""),
        cmd=str(raw.get("cmd") or ""),
        description=str(raw.get("description") or ""),
        cwd=str(raw.get("cwd") or ""),
        depends_on=[str(x) for x in raw.get("depends_on") or []],
        args=raw.get("args"),
        env=str(raw.get("env") or ""),
        feature=str(raw.get("feature") or ""),
    )


def _serialize_package(pkg: Package) -> Dict[str, Any]:
    return {
        "name": pkg.name,
        "version": pkg.version,
        "build": pkg.build,
        "kind": pkg.kind,
        "source": pkg.source,
        "is_explicit": bool(pkg.is_explicit),
        "requested_spec": pkg.requested_spec,
        "license": pkg.license,
        "size": int(pkg.size or 0),
        "url": pkg.url,
        "depends": list(pkg.depends),
        "constrains": list(pkg.constrains),
        "platform": pkg.platform,
        "file_name": pkg.file_name,
    }


def _deserialize_package(raw: Dict[str, Any]) -> Package:
    return Package(
        name=str(raw.get("name") or ""),
        version=str(raw.get("version") or ""),
        build=str(raw.get("build") or ""),
        kind=str(raw.get("kind") or "conda"),
        source=str(raw.get("source") or ""),
        is_explicit=bool(raw.get("is_explicit")),
        requested_spec=str(raw.get("requested_spec") or ""),
        license=str(raw.get("license") or ""),
        size=int(raw.get("size") or 0),
        url=str(raw.get("url") or ""),
        depends=[str(x) for x in raw.get("depends") or []],
        constrains=[str(x) for x in raw.get("constrains") or []],
        platform=str(raw.get("platform") or ""),
        file_name=str(raw.get("file_name") or ""),
    )


class PixiWorkspaceCache:
    """Read/write timestamp-validated JSON cache entries for Pixi workspaces."""

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
        self._memory: Dict[str, Dict[str, Any]] = {}

    def _entry_path(self, manifest: Path) -> Path:
        norm = _norm_manifest_key(manifest)
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:20]
        return self.cache_dir / f"{digest}.json"

    def _read_raw(self, manifest: Path) -> Optional[Dict[str, Any]]:
        norm = _norm_manifest_key(manifest)
        cached = self._memory.get(norm)
        if cached is not None:
            return cached
        path = self._entry_path(manifest)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != CACHE_SCHEMA_VERSION
            or payload.get("manifest_key") != norm
        ):
            return None
        self._memory[norm] = payload
        return payload

    def _write_raw(self, manifest: Path, payload: Dict[str, Any]) -> None:
        norm = _norm_manifest_key(manifest)
        self._memory[norm] = payload
        path = self._entry_path(manifest)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(payload, ensure_ascii=False)
            fd, tmp_name = tempfile.mkstemp(
                prefix="pixi-cache-", suffix=".tmp", dir=str(path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
                os.replace(tmp_name, path)
            finally:
                if os.path.exists(tmp_name):
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
        except OSError:
            # Disk cache is best-effort; never fail workspace loading.
            pass

    def invalidate(self, manifest: Path) -> None:
        norm = _norm_manifest_key(manifest)
        self._memory.pop(norm, None)
        try:
            self._entry_path(manifest).unlink(missing_ok=True)
        except OSError:
            pass

    def load_workspace_meta(
        self, manifest: Path, pixi_executable: str
    ) -> Optional[WorkspaceData]:
        """Return cached WorkspaceData (without packages) if timestamps still match."""
        raw = self._read_raw(manifest)
        if raw is None:
            return None
        current_stamp = workspace_stamp(manifest, pixi_executable)
        if raw.get("workspace_stamp") != current_stamp:
            return None
        meta = raw.get("meta")
        if not isinstance(meta, dict):
            return None
        try:
            ws = WorkspaceData(
                manifest=Path(manifest),
                root=Path(str(meta.get("root") or Path(manifest).parent)),
                name=str(meta.get("name") or Path(manifest).parent.name),
                pixi_version=str(meta.get("pixi_version") or ""),
                platform=str(meta.get("platform") or ""),
                envs=[
                    _deserialize_env(item)
                    for item in meta.get("envs") or []
                    if isinstance(item, dict)
                ],
                tasks=[
                    _deserialize_task(item)
                    for item in meta.get("tasks") or []
                    if isinstance(item, dict)
                ],
                task_error=str(meta.get("task_error") or ""),
                lock_state=str(meta.get("lock_state") or "unknown"),
            )
            return ws
        except Exception:
            return None

    def load_env_packages(
        self,
        manifest: Path,
        env_name: str,
        prefix: str,
        pixi_executable: str,
    ) -> Optional[List[Package]]:
        """Return cached packages for ``env_name`` if workspace & prefix timestamps match."""
        raw = self._read_raw(manifest)
        if raw is None:
            return None
        if raw.get("workspace_stamp") != workspace_stamp(manifest, pixi_executable):
            return None
        pkgs_map = raw.get("packages_by_env")
        if not isinstance(pkgs_map, dict):
            return None
        entry = pkgs_map.get(env_name)
        if not isinstance(entry, dict):
            return None
        if entry.get("prefix_stamp") != env_prefix_stamp(prefix):
            return None
        items = entry.get("packages")
        if not isinstance(items, list):
            return None
        try:
            return [_deserialize_package(item) for item in items if isinstance(item, dict)]
        except Exception:
            return None

    def save_workspace(
        self,
        workspace: WorkspaceData,
        pixi_executable: str,
    ) -> None:
        """Persist workspace metadata and any loaded environment package lists."""
        manifest = workspace.manifest
        stamp = workspace_stamp(manifest, pixi_executable)
        existing = self._read_raw(manifest)
        pkgs_map: Dict[str, Any] = {}
        if existing and existing.get("workspace_stamp") == stamp:
            prev = existing.get("packages_by_env")
            if isinstance(prev, dict):
                pkgs_map = dict(prev)

        for env_name, pkgs in workspace.packages_by_env.items():
            if env_name in workspace.package_errors:
                continue
            env_info = workspace.get_env(env_name)
            prefix = env_info.prefix if env_info else ""
            pkgs_map[env_name] = {
                "prefix_stamp": env_prefix_stamp(prefix),
                "packages": [_serialize_package(p) for p in pkgs],
            }

        payload = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "manifest_key": _norm_manifest_key(manifest),
            "workspace_stamp": stamp,
            "meta": {
                "root": str(workspace.root),
                "name": workspace.name,
                "pixi_version": workspace.pixi_version,
                "platform": workspace.platform,
                "envs": [_serialize_env(e) for e in workspace.envs],
                "tasks": [_serialize_task(t) for t in workspace.tasks],
                "task_error": workspace.task_error,
                "lock_state": workspace.lock_state,
            },
            "packages_by_env": pkgs_map,
        }
        self._write_raw(manifest, payload)

    def save_env_packages(
        self,
        manifest: Path,
        env_name: str,
        prefix: str,
        packages: List[Package],
        pixi_executable: str,
    ) -> None:
        """Update cached package list for one environment inside an existing workspace entry."""
        raw = self._read_raw(manifest)
        if raw is None:
            return
        stamp = workspace_stamp(manifest, pixi_executable)
        if raw.get("workspace_stamp") != stamp:
            return
        pkgs_map = dict(raw.get("packages_by_env") or {})
        pkgs_map[env_name] = {
            "prefix_stamp": env_prefix_stamp(prefix),
            "packages": [_serialize_package(p) for p in packages],
        }
        updated = dict(raw)
        updated["packages_by_env"] = pkgs_map
        self._write_raw(manifest, updated)
