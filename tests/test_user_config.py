"""Tests for the Phase 4b user-config path resolution.

The resolution rules (db_path, workspace_root, user_config_dir) decide
where the SQLite log and per-task workdirs live. Easy to break — pin
them.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TestUserConfigPaths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _clean_env(self):
        # Reset every override env var we care about so each test runs
        # against a deterministic baseline.
        for k in ("ORCHESTRATOR_CONFIG_DIR", "ORCHESTRATOR_DB_PATH",
                  "ORCHESTRATOR_WORKSPACE_ROOT", "WORKSPACE_ROOT"):
            os.environ.pop(k, None)

    def test_config_dir_override_via_env(self):
        from user_config import user_config_dir
        with patch.dict(os.environ, {
            "ORCHESTRATOR_CONFIG_DIR": self.tmp.name,
        }):
            self.assertEqual(user_config_dir(), Path(self.tmp.name))

    def test_db_path_env_override_wins(self):
        from user_config import default_db_path
        target = str(Path(self.tmp.name) / "x.db")
        with patch.dict(os.environ, {"ORCHESTRATOR_DB_PATH": target}):
            self.assertEqual(default_db_path(), Path(target))

    def test_db_path_falls_back_to_repo_logs_when_checkout_exists(self):
        # Running tests from the checkout, repo/logs/ exists, so the
        # default path is repo-local — not the user-config one. This
        # preserves the existing developer flow.
        self._clean_env()
        from user_config import default_db_path
        repo_logs = Path(__file__).resolve().parent.parent / "logs"
        self.assertTrue(repo_logs.exists(),
                        "test assumes a checkout with logs/ present")
        result = default_db_path()
        self.assertEqual(result, repo_logs / "orchestrator.db")

    def test_workspace_root_legacy_env_still_honored(self):
        from user_config import default_workspace_root
        with patch.dict(os.environ, {"WORKSPACE_ROOT": self.tmp.name}):
            self.assertEqual(default_workspace_root(), Path(self.tmp.name))

    def test_init_user_config_creates_dir_and_file(self):
        from user_config import init_user_config
        with patch.dict(os.environ, {
            "ORCHESTRATOR_CONFIG_DIR": self.tmp.name,
        }):
            info = init_user_config()
        self.assertTrue(Path(info["config_dir"]).is_dir())
        self.assertTrue(Path(info["config_file"]).is_file())
        self.assertTrue(info["created_config"])
        # Idempotent — second call doesn't re-create the config file.
        with patch.dict(os.environ, {
            "ORCHESTRATOR_CONFIG_DIR": self.tmp.name,
        }):
            info2 = init_user_config()
        self.assertFalse(info2["created_config"])


if __name__ == "__main__":
    unittest.main()
