import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coordinator import Coordinator, CoordinatorConfig


class TestCoordinatorWorktreeCleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.worktrees = self.root / "worktrees"
        self.events = []
        self._run(["git", "init", str(self.repo)])
        self._run(["git", "-C", str(self.repo), "config", "user.email",
                   "test@example.invalid"])
        self._run(["git", "-C", str(self.repo), "config", "user.name",
                   "Test User"])
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self._run(["git", "-C", str(self.repo), "add", "README.md"])
        self._run(["git", "-C", str(self.repo), "commit", "-m", "base"])

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, args):
        result = subprocess.run(args, capture_output=True, text=True,
                                timeout=30)
        self.assertEqual(
            result.returncode, 0,
            f"{args} failed\nstdout={result.stdout}\nstderr={result.stderr}",
        )
        return result

    def _coordinator(self):
        coord = Coordinator(CoordinatorConfig(
            project_dir=self.repo,
            worktree_root=self.worktrees,
        ))
        coord._task_id = "task_cleanup"
        return coord

    def _log_event(self, kind, *, task_id=None, agent_id=None, payload=None):
        self.events.append({
            "kind": kind,
            "task_id": task_id,
            "agent_id": agent_id,
            "payload": payload or {},
        })

    def test_successful_merge_removes_worktrees_and_branches(self):
        coord = self._coordinator()
        with patch("coordinator.log_event", self._log_event):
            wt_a = coord._create_specialist_worktree("coder-a")
            wt_b = coord._create_specialist_worktree("coder-b")
            (wt_a / "alpha.txt").write_text("alpha\n", encoding="utf-8")
            (wt_b / "beta.txt").write_text("beta\n", encoding="utf-8")

            summary = coord._merge_specialist_worktrees({
                "coder-a": {
                    "verdict": "PASS",
                    "agent_id": "coder-a",
                    "workdir": str(wt_a),
                    "branch": "auto/task_cleanup/coder-a",
                },
                "coder-b": {
                    "verdict": "PASS",
                    "agent_id": "coder-b",
                    "workdir": str(wt_b),
                    "branch": "auto/task_cleanup/coder-b",
                },
            })

        self.assertEqual(len(summary["merged"]), 2)
        self.assertIsNone(summary["cleanup"]["failed"])
        self.assertEqual(len(summary["cleanup"]["removed"]), 2)
        self.assertFalse(wt_a.exists())
        self.assertFalse(wt_b.exists())
        self.assertTrue((self.repo / "alpha.txt").exists())
        self.assertTrue((self.repo / "beta.txt").exists())

        worktree_list = self._run([
            "git", "-C", str(self.repo), "worktree", "list"
        ]).stdout.splitlines()
        self.assertEqual(len(worktree_list), 1, worktree_list)

        branches = self._run([
            "git", "-C", str(self.repo), "branch", "--list", "auto/*"
        ]).stdout
        self.assertEqual(branches.strip(), "")

    def test_cleanup_failure_logs_event_and_leaves_remaining_worktrees(self):
        coord = self._coordinator()
        with patch("coordinator.log_event", self._log_event):
            wt_b = coord._create_specialist_worktree("coder-b")
            result = coord._cleanup_merged_specialist_worktrees([
                {
                    "specialist": "coder-a",
                    "agent_id": "coder-a",
                    "workdir": str(self.root / "missing-worktree"),
                    "branch": "auto/task_cleanup/coder-a",
                },
                {
                    "specialist": "coder-b",
                    "agent_id": "coder-b",
                    "workdir": str(wt_b),
                    "branch": "auto/task_cleanup/coder-b",
                },
            ])

        self.assertEqual(result["removed"], [])
        self.assertEqual(result["failed"]["reason"], "worktree is not registered")
        self.assertTrue(wt_b.exists())
        self.assertTrue(any(
            event["kind"] == "team_cleanup_failed"
            for event in self.events
        ))

    def test_missing_branch_is_detected_before_removing_worktree(self):
        coord = self._coordinator()
        with patch("coordinator.log_event", self._log_event):
            wt_a = coord._create_specialist_worktree("coder-a")
            result = coord._cleanup_merged_specialist_worktrees([
                {
                    "specialist": "coder-a",
                    "agent_id": "coder-a",
                    "workdir": str(wt_a),
                    "branch": "auto/task_cleanup/not-coder-a",
                },
            ])

        self.assertEqual(result["removed"], [])
        self.assertEqual(result["failed"]["reason"], "branch is not present")
        self.assertTrue(wt_a.exists())
        worktree_list = self._run([
            "git", "-C", str(self.repo), "worktree", "list"
        ]).stdout
        self.assertIn(str(wt_a).replace("\\", "/"), worktree_list)
        self.assertTrue(any(
            event["kind"] == "team_cleanup_failed"
            for event in self.events
        ))


if __name__ == "__main__":
    unittest.main()
