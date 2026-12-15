"""Tests for timestamp-validated Pixi workspace and package caching."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import List
from unittest import mock

from app.models import Package
from app.pixi import PixiClient
from app.pixi_cache import PixiWorkspaceCache


class PixiCacheTests(unittest.TestCase):
    def _make_workspace(self, root: Path) -> tuple[Path, Path, Path]:
        manifest = root / "pixi.toml"
        manifest.write_text(
            '[workspace]\nname = "demo"\nchannels = ["conda-forge"]\nplatforms = ["win-64"]\n\n[dependencies]\npython = ">=3.11"\n',
            encoding="utf-8",
        )
        lock = root / "pixi.lock"
        lock.write_text("version: 6\n", encoding="utf-8")
        # Make lock newer than manifest so lock_state is "fresh" without running pixi lock --check
        now = manifest.stat().st_mtime + 10.0
        os.utime(lock, (now, now))

        prefix = root / ".pixi" / "envs" / "default"
        (prefix / "conda-meta").mkdir(parents=True, exist_ok=True)
        return manifest, lock, prefix

    def _make_client(self, cache_dir: Path, prefix: Path, calls: List[str]) -> PixiClient:
        cache = PixiWorkspaceCache(cache_dir=cache_dir)
        client = PixiClient(executable="pixi.exe", cache=cache)

        def fake_info(manifest: Path):
            calls.append("info")
            return {
                "version": "0.82.0",
                "platform": "win-64",
                "project_info": {"name": "demo", "manifest_path": str(manifest)},
                "environments_info": [
                    {
                        "name": "default",
                        "prefix": str(prefix),
                        "features": ["default"],
                        "dependencies": ["python"],
                        "pypi_dependencies": [],
                        "tasks": ["hello"],
                        "channels": ["conda-forge"],
                        "resolved_platform": {"name": "win-64"},
                    }
                ],
            }

        def fake_task_list(manifest: Path):
            calls.append("task_list")
            return [
                {
                    "environment": "default",
                    "tasks": [{"name": "hello", "cmd": "echo hi"}],
                    "features": [],
                }
            ]

        def fake_packages(manifest: Path, env: str):
            calls.append(f"packages:{env}")
            return [Package(name="python", version="3.12.0", kind="conda", is_explicit=True)]

        client.info = fake_info  # type: ignore[method-assign]
        client.task_list = fake_task_list  # type: ignore[method-assign]
        client.packages = fake_packages  # type: ignore[method-assign]
        return client

    def test_disk_cache_avoids_pixi_calls_across_restarts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ws"
            root.mkdir()
            cache_dir = Path(td) / "cache"
            manifest, _, prefix = self._make_workspace(root)

            calls_1: List[str] = []
            client_1 = self._make_client(cache_dir, prefix, calls_1)
            ws1 = client_1.workspace(manifest, preferred_env="default")
            self.assertEqual(calls_1, ["info", "task_list", "packages:default"])
            self.assertEqual(ws1.name, "demo")
            self.assertEqual(len(ws1.packages_for_env("default")), 1)

            # Brand-new client (simulating app restart) hits disk cache with 0 CLI calls
            calls_2: List[str] = []
            client_2 = self._make_client(cache_dir, prefix, calls_2)
            ws2 = client_2.workspace(manifest, preferred_env="default")
            self.assertEqual(calls_2, [])
            self.assertEqual(ws2.name, "demo")
            self.assertEqual(ws2.pixi_version, "0.82.0")
            self.assertEqual(ws2.tasks[0].name, "hello")
            self.assertEqual(ws2.packages_for_env("default")[0].version, "3.12.0")

    def test_manifest_timestamp_change_invalidates_workspace_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ws"
            root.mkdir()
            cache_dir = Path(td) / "cache"
            manifest, _, prefix = self._make_workspace(root)

            calls: List[str] = []
            client = self._make_client(cache_dir, prefix, calls)
            client.workspace(manifest, preferred_env="default")
            self.assertEqual(len(calls), 3)

            # Modify manifest -> cache must invalidate
            manifest.write_text(
                manifest.read_text(encoding="utf-8") + "\n# changed\n",
                encoding="utf-8",
            )
            calls.clear()
            client.workspace(manifest, preferred_env="default")
            self.assertEqual(calls, ["info", "task_list", "packages:default"])

    def test_conda_meta_change_refreshes_only_packages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ws"
            root.mkdir()
            cache_dir = Path(td) / "cache"
            manifest, _, prefix = self._make_workspace(root)

            calls: List[str] = []
            client = self._make_client(cache_dir, prefix, calls)
            client.workspace(manifest, preferred_env="default")
            calls.clear()

            # Simulate installing a package into conda-meta (changes conda-meta dir mtime)
            meta_dir = prefix / "conda-meta"
            (meta_dir / "numpy-2.0.json").write_text("{}", encoding="utf-8")
            future = meta_dir.stat().st_mtime + 20.0
            os.utime(meta_dir, (future, future))

            client.workspace(manifest, preferred_env="default")
            # Workspace metadata stays cached; only packages are reloaded!
            self.assertEqual(calls, ["packages:default"])

    def test_force_refresh_bypasses_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ws"
            root.mkdir()
            cache_dir = Path(td) / "cache"
            manifest, _, prefix = self._make_workspace(root)

            calls: List[str] = []
            client = self._make_client(cache_dir, prefix, calls)
            client.workspace(manifest, preferred_env="default")
            calls.clear()

            client.workspace(manifest, preferred_env="default", force_refresh=True)
            self.assertEqual(calls, ["info", "task_list", "packages:default"])


if __name__ == "__main__":
    unittest.main()
