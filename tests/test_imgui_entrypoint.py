"""Tests for desktop UI entrypoint fallback and ImGui font discovery."""

from __future__ import annotations

import builtins
import unittest
from pathlib import Path
from unittest import mock

import pixi_env_manager


class EntrypointTests(unittest.TestCase):
    def test_extract_initial_path_ignores_flags(self) -> None:
        self.assertIsNone(pixi_env_manager._extract_initial_path(["--tk"]))
        self.assertIsNone(pixi_env_manager._extract_initial_path(["--imgui"]))
        self.assertEqual(
            pixi_env_manager._extract_initial_path(["--imgui", "C:/ws/pixi.toml"]),
            Path("C:/ws/pixi.toml"),
        )

    def test_force_tk_calls_tk_runner(self) -> None:
        with mock.patch.object(pixi_env_manager, "_run_tk") as run_tk:
            pixi_env_manager._run_desktop(["--tk"])
            run_tk.assert_called_once_with(None)

    def test_missing_imgui_falls_back_to_tk(self) -> None:
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "imgui_bundle" or name.startswith("app.imgui_ui"):
                raise ImportError("No module named imgui_bundle")
            return real_import(name, *args, **kwargs)

        with (
            mock.patch.object(builtins, "__import__", side_effect=fake_import),
            mock.patch.object(pixi_env_manager, "_run_tk") as run_tk,
        ):
            pixi_env_manager._run_desktop([])
            run_tk.assert_called_once_with(None)

    def test_force_imgui_raises_when_missing(self) -> None:
        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "imgui_bundle" or name.startswith("app.imgui_ui"):
                raise ImportError("No module named imgui_bundle")
            return real_import(name, *args, **kwargs)

        with mock.patch.object(builtins, "__import__", side_effect=fake_import):
            with self.assertRaises(ImportError):
                pixi_env_manager._run_desktop(["--imgui"])


if __name__ == "__main__":
    unittest.main()
