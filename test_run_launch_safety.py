"""Regression tests for CLI project-dir launch safety."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class TestRunLaunchSafety(unittest.TestCase):
    def test_cli_refuses_dirty_project_dir_without_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", str(repo)], check=True,
                           capture_output=True, text=True, timeout=30)
            (repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")

            env = os.environ.copy()
            env["PROJECT_DIR"] = str(repo)
            env.pop("ORCHESTRATOR_FORCE_DIRTY", None)
            result = subprocess.run(
                [sys.executable, "run.py", "should not launch"],
                cwd=Path(__file__).parent,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )

        self.assertEqual(result.returncode, 2)
        self.assertIn("refusing PROJECT_DIR launch", result.stdout)


if __name__ == "__main__":
    unittest.main()
