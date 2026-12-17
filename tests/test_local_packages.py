"""Tests for local/editable Pixi package inspection, scanning, and CLI args."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.local_packages import (
    build_add_local_args,
    build_remove_local_args,
    inspect_local_package_dir,
    scan_site_packages_local,
)
from app.manifest import read_manifest_scopes


class LocalPackageTests(unittest.TestCase):
    def test_inspect_pyproject_toml(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg_dir = Path(td) / "my-lib"
            pkg_dir.mkdir()
            (pkg_dir / "pyproject.toml").write_text(
                '[project]\nname = "my-cool-lib"\nversion = "0.2.5"\n',
                encoding="utf-8",
            )
            info = inspect_local_package_dir(pkg_dir)
            self.assertTrue(info.valid)
            self.assertEqual(info.manifest_file, "pyproject.toml")
            self.assertEqual(info.name, "my-cool-lib")
            self.assertEqual(info.version, "0.2.5")

    def test_inspect_setup_py(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg_dir = Path(td) / "legacy"
            pkg_dir.mkdir()
            (pkg_dir / "setup.py").write_text(
                'from setuptools import setup\nsetup(name="legacy-pkg", version="1.0.0")\n',
                encoding="utf-8",
            )
            info = inspect_local_package_dir(pkg_dir)
            self.assertTrue(info.valid)
            self.assertEqual(info.manifest_file, "setup.py")
            self.assertEqual(info.name, "legacy-pkg")
            self.assertEqual(info.version, "1.0.0")

    def test_build_add_and_remove_local_args(self) -> None:
        abs_args = build_add_local_args(
            "imgui-kit", "C:/ws/imgui-kit", editable=True, absolute_path=True
        )
        self.assertEqual(abs_args[:3], ["add", "--pypi", "--editable"])
        self.assertTrue(abs_args[3].startswith("imgui-kit @ file:///"))
        self.assertTrue(abs_args[3].endswith("/ws/imgui-kit"))

        self.assertEqual(
            build_add_local_args(
                "imgui-kit", "C:/ws/imgui-kit", editable=True, absolute_path=False
            ),
            ["add", "--pypi", "imgui-kit", "--path", "C:/ws/imgui-kit", "--editable"],
        )
        self.assertEqual(
            build_add_local_args(
                "imgui-kit",
                "C:/ws/imgui-kit",
                editable=False,
                feature="dev",
                absolute_path=False,
            ),
            ["add", "--pypi", "imgui-kit", "--path", "C:/ws/imgui-kit", "--feature", "dev"],
        )
        self.assertEqual(
            build_remove_local_args("imgui-kit"),
            ["remove", "--pypi", "imgui-kit"],
        )
        self.assertEqual(
            build_remove_local_args("imgui-kit", feature="dev"),
            ["remove", "--pypi", "imgui-kit", "--feature", "dev"],
        )

    def test_manifest_parses_local_path_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "pixi.toml"
            manifest.write_text(
                '[workspace]\nname = "demo"\n\n'
                '[pypi-dependencies]\n'
                'imgui-kit = { path = "../imgui-kit", editable = true }\n'
                'requests = ">=2.30"\n',
                encoding="utf-8",
            )
            scopes = read_manifest_scopes(manifest)
            found = scopes.local_spec_for("imgui_kit")
            self.assertIsNotNone(found)
            scope, spec = found  # type: ignore[misc]
            self.assertEqual(scope, "base")
            self.assertEqual(spec.local_path, "../imgui-kit")
            self.assertTrue(spec.editable)
            self.assertIsNone(scopes.local_spec_for("requests"))

    def test_scan_site_packages_filters_conda_build_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            prefix = Path(td) / "env"
            sp = prefix / "Lib" / "site-packages"
            sp.mkdir(parents=True)

            # Real editable package
            ed = sp / "imgui_kit-0.1.0.dist-info"
            ed.mkdir()
            (ed / "METADATA").write_text("Name: imgui-kit\nVersion: 0.1.0\n", encoding="utf-8")
            (ed / "direct_url.json").write_text(
                json.dumps({"dir_info": {"editable": True}, "url": "file:///C:/ws/imgui-kit"}),
                encoding="utf-8",
            )

            # Conda CI build artifact (must be ignored)
            ci = sp / "numpy-2.0.0.dist-info"
            ci.mkdir()
            (ci / "METADATA").write_text("Name: numpy\nVersion: 2.0.0\n", encoding="utf-8")
            (ci / "direct_url.json").write_text(
                json.dumps(
                    {
                        "dir_info": {},
                        "url": "file:///home/conda/feedstock_root/build_artifacts/numpy_123/work",
                    }
                ),
                encoding="utf-8",
            )

            found = scan_site_packages_local(str(prefix))
            self.assertIn("imgui-kit", found)
            self.assertNotIn("numpy", found)
            self.assertTrue(found["imgui-kit"]["editable"])
            self.assertEqual(found["imgui-kit"]["version"], "0.1.0")


if __name__ == "__main__":
    unittest.main()
