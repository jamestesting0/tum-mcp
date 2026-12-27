"""Local regression for the throwaway walkthrough capture."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from environment import capture_environment


class CaptureTest(unittest.TestCase):
    def test_external_overrides_and_redirects(self):
        with TemporaryDirectory() as folder:
            outside = Path(folder)
            sentinel = outside / "lecture-extension.json"
            sentinel.write_text("unchanged")
            root = outside / "capture"
            root.mkdir()
            with patch.dict(os.environ, {"TUM_MCP_CONFIG_DIR": folder, "CODEX_HOME": folder}):
                env = capture_environment(str(root), 88, 30)
                for key in ("CODEX_HOME", "TUM_MCP_CONFIG_DIR", "TUM_MCP_DATA_DIR"):
                    self.assertTrue(Path(env[key]).is_relative_to(root.resolve()))
                config = Path(env["TUM_MCP_CONFIG_DIR"])
                config.mkdir()
                (config / sentinel.name).write_text("synthetic")
                (root / ".codex").symlink_to(outside, target_is_directory=True)
                with self.assertRaises(ValueError):
                    capture_environment(str(root), 88, 30)
            self.assertEqual(sentinel.read_text(), "unchanged")
