import asyncio
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import worktrees as worktrees_mod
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
        with patch("coordinator.log_event", self._log_event), \
             patch("worktrees.log_event", self._log_event):
            wt_a = worktrees_mod.create_specialist_worktree(coord,"coder-a")
            wt_b = worktrees_mod.create_specialist_worktree(coord,"coder-b")
            (wt_a / "alpha.txt").write_text("alpha\n", encoding="utf-8")
            (wt_b / "beta.txt").write_text("beta\n", encoding="utf-8")

            summary = worktrees_mod.merge_specialist_worktrees(coord,{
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
        self.assertEqual(summary["cleanup"]["failures"], [])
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

    def test_cleanup_records_failure_but_continues_with_remaining_targets(self):
        # First target is bogus (worktree not registered); second is real.
        # Expected: the first is recorded as a failure, the second is still
        # removed cleanly. Previous behaviour bailed on the first, leaving
        # the second on disk forever — that's the disk-leak this fixes.
        coord = self._coordinator()
        with patch("coordinator.log_event", self._log_event), \
             patch("worktrees.log_event", self._log_event):
            wt_b = worktrees_mod.create_specialist_worktree(coord,"coder-b")
            result = worktrees_mod.cleanup_merged_specialist_worktrees(coord,[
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

        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["reason"],
                         "worktree is not registered")
        self.assertEqual(len(result["removed"]), 1)
        self.assertEqual(result["removed"][0]["specialist"], "coder-b")
        self.assertFalse(wt_b.exists())
        self.assertTrue(any(
            event["kind"] == "team_cleanup_failed"
            for event in self.events
        ))

    def test_missing_branch_is_detected_before_removing_worktree(self):
        coord = self._coordinator()
        with patch("coordinator.log_event", self._log_event), \
             patch("worktrees.log_event", self._log_event):
            wt_a = worktrees_mod.create_specialist_worktree(coord,"coder-a")
            result = worktrees_mod.cleanup_merged_specialist_worktrees(coord,[
                {
                    "specialist": "coder-a",
                    "agent_id": "coder-a",
                    "workdir": str(wt_a),
                    "branch": "auto/task_cleanup/not-coder-a",
                },
            ])

        self.assertEqual(result["removed"], [])
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["reason"], "branch is not present")
        self.assertTrue(wt_a.exists())
        worktree_list = self._run([
            "git", "-C", str(self.repo), "worktree", "list"
        ]).stdout
        self.assertIn(str(wt_a).replace("\\", "/"), worktree_list)
        self.assertTrue(any(
            event["kind"] == "team_cleanup_failed"
            for event in self.events
        ))

    def test_run_task_allows_team_project_dir_when_worktree_root_is_set(self):
        coord = self._coordinator()

        async def fake_dispatcher(_coord, _description):
            return ("team", {
                "lead": {"role_name": "lead"},
                "available_specialists": ["coder"],
            })

        async def fake_team(_coord, _description, _data):
            wt = worktrees_mod.create_specialist_worktree(coord,"coder-a")
            (wt / "merged.txt").write_text("merged\n", encoding="utf-8")
            worktrees_mod.commit_specialist_worktree(wt, "coder-a", "coder-a")
            summary = worktrees_mod.merge_specialist_worktrees(coord,{
                "coder-a": {
                    "verdict": "PASS",
                    "agent_id": "coder-a",
                    "workdir": str(wt),
                    "branch": "auto/{}/coder-a".format(coord._task_id),
                },
            })
            return "TEAM merged: {}".format(summary)

        async def fake_verifier(_coord, _description, _result, **_kwargs):
            from verification import Verdict
            return Verdict(verdict="pass", summary="runtime check passed")

        with (
            patch("coordinator.create_task", return_value="task_run_task"),
            patch("coordinator.update_task", lambda *args, **kwargs: None),
            patch("coordinator.log_event", self._log_event),
            patch("worktrees.log_event", self._log_event),
            patch("coordinator.dispatch.run_dispatcher", fake_dispatcher),
            patch("coordinator.dispatch.run_team", fake_team),
            patch("coordinator.verification.run_verifier", fake_verifier),
            patch("coordinator.monitor_module.monitor_loop",
                  side_effect=asyncio.CancelledError),
        ):
            result = asyncio.run(coord.run_task("TEAM-shaped merge task"))

        self.assertNotIn("[Refused]", result)
        self.assertIn("TEAM merged:", result)
        self.assertIn("'merged':", result)
        self.assertIn("[Verifier: PASS]", result)
        self.assertTrue((self.repo / "merged.txt").exists())

    def test_run_task_refuses_team_project_dir_without_worktree_root(self):
        coord = Coordinator(CoordinatorConfig(project_dir=self.repo))

        async def fake_dispatcher(_coord, _description):
            return ("team", {
                "lead": {"role_name": "lead"},
                "available_specialists": ["coder"],
            })

        with (
            patch("coordinator.create_task", return_value="task_run_task"),
            patch("coordinator.update_task", lambda *args, **kwargs: None),
            patch("coordinator.log_event", self._log_event),
            patch("worktrees.log_event", self._log_event),
            patch("coordinator.dispatch.run_dispatcher", fake_dispatcher),
            patch("coordinator.monitor_module.monitor_loop",
                  side_effect=asyncio.CancelledError),
        ):
            result = asyncio.run(coord.run_task("TEAM-shaped merge task"))

        self.assertIn("[Refused]", result)
        self.assertTrue(any(
            event["kind"] == "team_refused_in_project_dir"
            for event in self.events
        ))


if __name__ == "__main__":
    unittest.main()
