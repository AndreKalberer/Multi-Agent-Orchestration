import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard import SCOUT_PROMPT, launch_run, runtime as dashboard_runtime


class TestDashboardLaunchSafety(unittest.TestCase):
    def test_idea_generation_prompt_does_not_force_dirty_repo_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", str(repo)], check=True,
                           capture_output=True, text=True, timeout=30)
            (repo / "user_work.txt").write_text("uncommitted\n",
                                                encoding="utf-8")

            result = launch_run(
                SCOUT_PROMPT,
                project_dir=str(repo),
                force=False,
                auto_commit=False,
                engine="codex",
            )

        self.assertFalse(result["ok"])
        self.assertTrue(result["blocking"])
        self.assertEqual(result["kind"], "dirty")

    def test_launch_run_returns_unique_launch_ids_and_logs(self):
        class DummyPopen:
            _next_pid = 100

            def __init__(self, *args, **kwargs):
                self.pid = DummyPopen._next_pid
                DummyPopen._next_pid += 1

        dashboard_runtime._LAUNCH_TIMES.clear()
        with patch("dashboard.runtime.subprocess.Popen", DummyPopen):
            first = launch_run("first")
            second = launch_run("second")

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertNotEqual(first["launch_id"], second["launch_id"])
        self.assertNotEqual(first["stderr_log"], second["stderr_log"])


if __name__ == "__main__":
    unittest.main()
