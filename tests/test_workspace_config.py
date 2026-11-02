import json
import tempfile
import unittest
from pathlib import Path

from app import workspace_config


class WorkspaceConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manifest = Path(self.temp.name) / "pixi.toml"
        self.manifest.write_text("[workspace]\nname = 'demo'\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_default_removes_config_file(self):
        workspace_config.set_no_links(self.manifest, True)
        self.assertTrue(workspace_config.config_path(self.manifest).is_file())
        self.assertTrue(workspace_config.no_links(self.manifest))
        workspace_config.set_no_links(self.manifest, False)
        self.assertFalse(workspace_config.config_path(self.manifest).exists())

    def test_future_settings_are_preserved(self):
        path = workspace_config.config_path(self.manifest)
        path.write_text(
            json.dumps({"future_setting": "keep", "no_links": True}),
            encoding="utf-8",
        )
        workspace_config.set_no_links(self.manifest, False)
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"future_setting": "keep"})

    def test_no_link_environment(self):
        env = workspace_config.no_link_env()
        self.assertEqual(env["PIXI_NO_HARD_LINKS"], "true")
        self.assertEqual(env["PIXI_NO_SYMBOLIC_LINKS"], "true")
        self.assertEqual(env["PIXI_NO_REF_LINKS"], "true")


if __name__ == "__main__":
    unittest.main()
