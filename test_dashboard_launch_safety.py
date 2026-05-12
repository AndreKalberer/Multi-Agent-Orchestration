import subprocess
import tempfile
import unittest
from pathlib import Path

from dashboard import SCOUT_PROMPT, launch_run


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


if __name__ == "__main__":
    unittest.main()
