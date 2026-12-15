"""Thin, testable wrapper around the Pixi command line interface."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from functools import cmp_to_key
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import workspace_config
from .manifest import read_manifest_scopes
from .models import EnvInfo, Package, TaskInfo, WorkspaceData, parse_packages, parse_tasks
from .pixi_cache import PixiWorkspaceCache
from .versions import compare_versions


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_CREATE_FLAGS = CREATE_NO_WINDOW if os.name == "nt" else 0


class PixiError(RuntimeError):
    def __init__(
        self,
        message: str,
        command: Optional[Sequence[str]] = None,
        returncode: Optional[int] = None,
        stdout: str = "",
        stderr: str = "",
    ):
        super().__init__(message)
        self.command = list(command or [])
        self.returncode = returncode
        self.stdout = stdout or ""
        self.stderr = stderr or ""

    @property
    def details(self) -> str:
        parts: List[str] = []
        if self.command:
            parts.append("Command: " + subprocess.list2cmdline(self.command))
        if self.returncode is not None:
            parts.append("Exit code: {}".format(self.returncode))
        if self.stderr.strip():
            parts.append("stderr:\n" + self.stderr.strip())
        if self.stdout.strip():
            parts.append("stdout:\n" + self.stdout.strip())
        return "\n\n".join(parts)


def find_pixi(override: str = "") -> Optional[str]:
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(override)
        if found:
            return found
    found = shutil.which("pixi")
    if found:
        return found
    # A common location used by the standalone Pixi installer.
    home = Path.home()
    for candidate in (
        home / ".pixi" / "bin" / "pixi.exe",
        home / ".pixi" / "bin" / "pixi",
        Path(os.environ.get("LOCALAPPDATA", "")) / "pixi" / "pixi.exe",
    ):
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _child_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    if extra:
        env.update({str(key): str(value) for key, value in extra.items()})
    env["PIXI_NO_PROGRESS"] = "true"
    env["PIXI_COLOR"] = "never"
    env["NO_COLOR"] = "1"
    env["CLICOLOR"] = "0"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _extract_json(text: str) -> Any:
    text = (text or "").lstrip("\ufeff").strip()
    if not text:
        raise ValueError("Command returned no JSON output")
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character not in "[{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
            return value
        except ValueError:
            continue
    raise ValueError("Could not parse JSON from output")


def _version_from_change(name: str, record: Any) -> str:
    if not isinstance(record, dict):
        return ""
    version = record.get("version")
    if version:
        return str(version)
    for key in ("conda", "pypi", "url"):
        raw = record.get(key)
        if not raw:
            continue
        text = str(raw)
        # A conda URL looks like:
        # .../win-64/numpy-2.5.4-py315h...conda
        base = text.rsplit("/", 1)[-1]
        base = re.sub(r"\.(conda|tar\.bz2)$", "", base)
        marker = name + "-"
        if marker in base:
            rest = base.split(marker, 1)[1]
            candidate = rest.split("-", 1)[0]
            if candidate:
                return candidate
    return ""


def latest_conda_version(
    data: Any, package_name: str, platform: str
) -> str:
    """Pick the newest conda version from a ``pixi search --json`` payload.

    Pixi reports platform-specific and ``noarch`` records separately.  For
    pure-Python packages the current release is often only present in
    ``noarch`` while the selected platform still has old builds (for example
    ``awkward``: win-64 tops out at 1.10.3, noarch at 2.14.0).  Both sets must
    be considered.
    """

    if not isinstance(data, dict):
        return ""
    keys: List[str] = []
    if platform:
        keys.append(platform)
    if "noarch" not in keys:
        keys.append("noarch")

    records: List[Dict[str, Any]] = []
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            records.extend(item for item in value if isinstance(item, dict))
    if not records:
        for value in data.values():
            if isinstance(value, list):
                records.extend(item for item in value if isinstance(item, dict))

    wanted = (package_name or "").lower()
    versions = {
        str(item.get("version"))
        for item in records
        if str(item.get("name", "")).lower() == wanted and item.get("version")
    }
    if not versions:
        return ""
    return sorted(versions, key=cmp_to_key(compare_versions), reverse=True)[0]


class PixiClient:
    def __init__(
        self,
        executable: Optional[str] = None,
        cache: Optional[PixiWorkspaceCache] = None,
    ):
        self.executable = executable or find_pixi()
        self.extra_env: Dict[str, str] = {}
        self._help_cache: Dict[tuple, str] = {}
        self._version_cache: Dict[tuple, str] = {}
        self.cache: PixiWorkspaceCache = (
            cache if cache is not None else PixiWorkspaceCache()
        )

    @property
    def available(self) -> bool:
        return bool(self.executable and Path(self.executable).is_file())

    def require(self) -> str:
        if not self.available:
            raise PixiError(
                "Pixi executable not found. Set pixi.exe in Settings or add Pixi to PATH."
            )
        return str(self.executable)

    def command_line(self, args: Sequence[str]) -> str:
        executable = self.executable or "pixi"
        return subprocess.list2cmdline([executable] + [str(item) for item in args])

    def _run(
        self,
        args: Sequence[str],
        cwd: Optional[Path] = None,
        timeout: Optional[float] = 180,
    ) -> subprocess.CompletedProcess:
        executable = self.require()
        command = [executable] + [str(item) for item in args]
        try:
            return subprocess.run(
                command,
                cwd=str(cwd) if cwd else None,
                env=_child_env(self.extra_env),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_CREATE_FLAGS,
            )
        except FileNotFoundError as exc:
            raise PixiError("Could not start pixi: {}".format(exc), command=command) from exc
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            raise PixiError(
                "pixi command timed out after {} seconds".format(timeout),
                command=command,
                stdout=stdout,
                stderr=stderr,
            ) from exc
        except OSError as exc:
            raise PixiError("Could not run pixi: {}".format(exc), command=command) from exc

    def capture(
        self,
        args: Sequence[str],
        cwd: Optional[Path] = None,
        timeout: Optional[float] = 180,
        check: bool = True,
    ) -> str:
        result = self._run(args, cwd=cwd, timeout=timeout)
        if check and result.returncode != 0:
            message = (result.stderr or result.stdout or "pixi command failed").strip()
            raise PixiError(
                message,
                command=[self.executable or "pixi"] + list(args),
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
            )
        return result.stdout

    def capture_json(
        self,
        args: Sequence[str],
        cwd: Optional[Path] = None,
        timeout: Optional[float] = 180,
    ) -> Any:
        output = self.capture(args, cwd=cwd, timeout=timeout)
        try:
            return _extract_json(output)
        except ValueError as exc:
            raise PixiError(
                "pixi returned invalid JSON: {}".format(exc),
                command=[self.executable or "pixi"] + list(args),
                stdout=output,
            ) from exc

    def version(self) -> str:
        exe = str(self.executable or "")
        try:
            mtime = Path(exe).stat().st_mtime_ns if exe else 0
        except OSError:
            mtime = 0
        key = (os.path.normcase(exe), mtime)
        if key in self._version_cache:
            return self._version_cache[key]
        try:
            output = self.capture(["--version"], timeout=30)
        except PixiError:
            return ""
        ver = output.strip().splitlines()[0] if output.strip() else ""
        if ver:
            self._version_cache[key] = ver
        return ver

    # ------------------------------------------------------------------
    # Workspace data
    # ------------------------------------------------------------------
    def info(self, manifest: Path) -> Dict[str, Any]:
        data = self.capture_json(
            ["info", "--manifest-path", str(manifest), "--json"], timeout=90
        )
        if not isinstance(data, dict):
            raise PixiError("pixi info returned an unexpected data format.")
        return data

    def task_list(self, manifest: Path) -> Any:
        return self.capture_json(
            ["task", "list", "--manifest-path", str(manifest), "--json"], timeout=90
        )

    def feature_names(self, manifest: Path) -> List[str]:
        """Return feature names from Pixi's human-readable feature listing."""
        try:
            output = self.capture(
                [
                    "workspace",
                    "feature",
                    "list",
                    "--manifest-path",
                    str(manifest),
                ],
                timeout=60,
            )
        except PixiError:
            return ["default"]
        names: List[str] = []
        in_features = False
        for line in output.splitlines():
            if line.strip() == "Features:":
                in_features = True
                continue
            if not in_features:
                continue
            match = re.match(r"^- (.+?):\s*$", line)
            if match:
                names.append(match.group(1).strip())
        return names or ["default"]

    def packages(self, manifest: Path, environment: str) -> List[Package]:
        data = self.capture_json(
            [
                "list",
                "--manifest-path",
                str(manifest),
                "--environment",
                environment,
                "--json",
            ],
            timeout=120,
        )
        return parse_packages(data)

    def workspace(
        self,
        manifest: Path,
        preferred_env: str = "",
        include_packages: bool = True,
        force_refresh: bool = False,
    ) -> WorkspaceData:
        manifest = Path(manifest)
        exe = str(self.executable or "")

        if not force_refresh:
            cached_ws = self.cache.load_workspace_meta(manifest, exe)
            if cached_ws is not None:
                cached_ws.scopes = read_manifest_scopes(manifest)
                cached_ws.no_links = workspace_config.no_links(manifest)
                selected = preferred_env
                if not selected or selected not in cached_ws.env_names:
                    default_env = cached_ws.default_env()
                    selected = default_env.name if default_env else "default"
                if include_packages:
                    targets = [selected]
                    if selected != "default" and "default" in cached_ws.env_names:
                        targets.append("default")
                    for env_name in targets:
                        env_info = cached_ws.get_env(env_name)
                        prefix = env_info.prefix if env_info else ""
                        cached_pkgs = self.cache.load_env_packages(
                            manifest, env_name, prefix, exe
                        )
                        if cached_pkgs is not None:
                            cached_ws.packages_by_env[env_name] = cached_pkgs
                        else:
                            try:
                                pkgs = self.packages(manifest, env_name)
                                cached_ws.packages_by_env[env_name] = pkgs
                                self.cache.save_env_packages(
                                    manifest, env_name, prefix, pkgs, exe
                                )
                            except PixiError as exc:
                                cached_ws.package_errors[env_name] = str(exc)
                return cached_ws

        info = self.info(manifest)
        project = info.get("project_info") or {}
        root = Path(project.get("manifest_path") or manifest).parent
        workspace = WorkspaceData(
            manifest=Path(manifest),
            root=root,
            name=str(project.get("name") or root.name),
            pixi_version=str(info.get("version") or ""),
            platform=str(info.get("platform") or ""),
        )

        for raw in info.get("environments_info") or []:
            if not isinstance(raw, dict):
                continue
            resolved = raw.get("resolved_platform") or {}
            platform = str(resolved.get("name") or resolved.get("subdir") or "")
            workspace.envs.append(
                EnvInfo(
                    name=str(raw.get("name") or "default"),
                    prefix=str(raw.get("prefix") or ""),
                    features=[str(item) for item in raw.get("features") or []],
                    dependencies=[
                        str(item) for item in raw.get("dependencies") or []
                    ],
                    pypi_dependencies=[
                        str(item) for item in raw.get("pypi_dependencies") or []
                    ],
                    tasks=[str(item) for item in raw.get("tasks") or []],
                    channels=[str(item) for item in raw.get("channels") or []],
                    platform=platform,
                )
            )

        if not workspace.envs:
            workspace.envs.append(EnvInfo(name="default"))
        if not workspace.platform:
            workspace.platform = workspace.envs[0].platform
        workspace.scopes = read_manifest_scopes(manifest)
        workspace.no_links = workspace_config.no_links(manifest)

        try:
            tasks_data = self.task_list(manifest)
            workspace.tasks = parse_tasks(tasks_data, workspace.envs)
        except PixiError as exc:
            # A broken task table should not prevent the rest of the workspace
            # from opening.  The UI shows the empty task list plus the error.
            workspace.tasks = []
            workspace.task_error = str(exc)

        selected = preferred_env
        if not selected or selected not in workspace.env_names:
            default_env = workspace.default_env()
            selected = default_env.name if default_env else "default"

        if include_packages:
            try:
                workspace.packages_by_env[selected] = self.packages(
                    manifest, selected
                )
            except PixiError as exc:
                workspace.package_errors[selected] = str(exc)
            if selected != "default" and "default" in workspace.env_names:
                try:
                    workspace.packages_by_env["default"] = self.packages(
                        manifest, "default"
                    )
                except PixiError as exc:
                    workspace.package_errors["default"] = str(exc)

        try:
            workspace.lock_state = self.lock_state(manifest)
        except PixiError:
            workspace.lock_state = "unknown"
        self.cache.save_workspace(workspace, exe)
        return workspace

    def lock_state(self, manifest: Path) -> str:
        """Return missing/fresh/stale/unknown for the workspace lock file.

        Modification times alone are not reliable: ``pixi lock`` does not
        rewrite a lock file whose content is already current.  When the
        manifest looks newer, ask Pixi's authoritative ``--check`` command
        instead of showing a false "stale lock" warning.
        """
        lock_path = manifest.parent / "pixi.lock"
        if not lock_path.is_file():
            return "missing"
        try:
            if manifest.stat().st_mtime <= lock_path.stat().st_mtime:
                return "fresh"
        except OSError:
            return "unknown"

        result = self._run(
            ["lock", "--manifest-path", str(manifest), "--check"],
            timeout=300,
        )
        if result.returncode == 0:
            return "fresh"
        if result.returncode == 1:
            return "stale"
        return "unknown"

    def load_packages(
        self,
        manifest: Path,
        environment: str,
        prefix: str = "",
        force_refresh: bool = False,
    ) -> List[Package]:
        manifest = Path(manifest)
        exe = str(self.executable or "")
        if not force_refresh and prefix:
            cached = self.cache.load_env_packages(manifest, environment, prefix, exe)
            if cached is not None:
                return cached
        pkgs = self.packages(manifest, environment)
        if prefix:
            self.cache.save_env_packages(manifest, environment, prefix, pkgs, exe)
        return pkgs

    # ------------------------------------------------------------------
    # Latest versions
    # ------------------------------------------------------------------
    def latest_conda(
        self, package: Package, platform: str, manifest: Path
    ) -> str:
        args = [
            "search",
            package.name,
            "--manifest-path",
            str(manifest),
            "--json",
        ]
        if platform:
            args.extend(["--platform", platform])
        data = self.capture_json(args, timeout=180)
        latest = latest_conda_version(data, package.name, platform)
        if not latest:
            raise PixiError("Package “{}” was not found in the configured channels.".format(package.name))
        return latest

    def latest_pypi(self, package: Package) -> str:
        source = (package.source or "").lower()
        if source and "pypi.org" not in source and "pythonhosted.org" not in source:
            raise PixiError(
                "This package comes from a custom PyPI source; its latest version cannot be checked via the public pypi.org API."
            )
        normalized = re.sub(r"[-_.]+", "-", package.name).lower()
        url = "https://pypi.org/pypi/{}/json".format(
            urllib.parse.quote(normalized, safe="-")
        )
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "PixiEnvManager/0.1 (+https://pypi.org/)",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise PixiError("Package “{}” was not found on PyPI.".format(package.name)) from exc
            raise PixiError("PyPI query failed (HTTP {}).".format(exc.code)) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise PixiError("PyPI query failed: {}".format(exc)) from exc
        version = ((payload or {}).get("info") or {}).get("version")
        if not version:
            raise PixiError("PyPI returned no version number.")
        return str(version)

    def latest_for(self, package: Package, platform: str, manifest: Path) -> str:
        if package.kind.lower() == "pypi":
            return self.latest_pypi(package)
        return self.latest_conda(package, platform, manifest)

    def compatible_updates(self, manifest: Path, environment: str) -> Dict[str, str]:
        data = self.capture_json(
            [
                "update",
                "--manifest-path",
                str(manifest),
                "--environment",
                environment,
                "--dry-run",
                "--json",
            ],
            timeout=300,
        )
        result: Dict[str, str] = {}
        if not isinstance(data, dict):
            return result
        environments = data.get("environment") or {}
        if not isinstance(environments, dict):
            return result
        for platform_map in environments.values():
            if not isinstance(platform_map, dict):
                continue
            for changes in platform_map.values():
                if not isinstance(changes, list):
                    continue
                for change in changes:
                    if not isinstance(change, dict):
                        continue
                    name = str(change.get("name") or "")
                    if not name or change.get("before") is None:
                        # ``before`` is null for a package that would be
                        # installed for the first time, not an update.
                        continue
                    after = change.get("after")
                    version = _version_from_change(name, after)
                    if version:
                        result[name] = version
        return result

    # ------------------------------------------------------------------
    # Help
    # ------------------------------------------------------------------
    def help_text(self, command: Sequence[str]) -> str:
        key = tuple(command)
        if key in self._help_cache:
            return self._help_cache[key]
        args = list(command) + ["--help"]
        try:
            text = self.capture(args, timeout=30)
        except PixiError as exc:
            text = str(exc)
            if exc.stdout.strip():
                text += "\n\n" + exc.stdout.strip()
        self._help_cache[key] = text
        return text


def normalize_pypi_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()
