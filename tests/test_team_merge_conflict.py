"""Integration test: TEAM run with worktree merge that conflicts.

`merge_specialist_worktrees` is the bottleneck where TEAM-mode self-
improvement either lands cleanly or leaves the project tree in a
confusing state. Phase 1g requires a regression test for the case where
two specialists edit the same file in incompatible ways: the merge for
the second one fails, and we have to abort cleanly so the first
specialist's changes still ship and the third specialist can still try.

The TEAM execution path itself (lead spawning, specialist driving) is
exercised by other tests; this test focuses on the merge step.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import worktrees as worktrees_mod
from coordinator import Coordinator, CoordinatorConfig


class TestTeamMergeConflict(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.worktrees = self.root / "worktrees"
        self.events = []
        self._run(["git", "init", str(self.repo)])
        self._run(["git", "-C", str(self.repo), "config", "user.email",
                   "test@example.invalid"])
        self._run(["git", "-C", str(self.repo), "config", "user.name",
                   "Test User"])
        (self.repo / "shared.txt").write_text(
            "base line\n", encoding="utf-8")
        self._run(["git", "-C", str(self.repo), "add", "shared.txt"])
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

    def _log_event(self, kind, *, task_id=None, agent_id=None, payload=None):
        self.events.append({"kind": kind, "task_id": task_id,
                            "agent_id": agent_id, "payload": payload or {}})

    def _coordinator(self):
        return Coordinator(CoordinatorConfig(
            project_dir=self.repo,
            worktree_root=self.worktrees,
        ))

    def test_conflicting_specialists_record_conflict_and_dont_block_others(self):
        coord = self._coordinator()
        coord._task_id = "task_conflict"

        with (patch("coordinator.log_event", self._log_event),
              patch("worktrees.log_event", self._log_event)):
            # Specialist A: rewrites shared.txt
            wt_a = worktrees_mod.create_specialist_worktree(coord, "coder-a")
            (wt_a / "shared.txt").write_text(
                "A's version of shared\n", encoding="utf-8")

            # Specialist B: rewrites shared.txt differently (conflict)
            wt_b = worktrees_mod.create_specialist_worktree(coord, "coder-b")
            (wt_b / "shared.txt").write_text(
                "B's version of shared\n", encoding="utf-8")

            # Specialist C: creates an unrelated file (should still merge)
            wt_c = worktrees_mod.create_specialist_worktree(coord, "coder-c")
            (wt_c / "c_only.txt").write_text("C's file\n", encoding="utf-8")

            summary = worktrees_mod.merge_specialist_worktrees(coord, {
                "coder-a": {
                    "verdict": "PASS", "agent_id": "coder-a",
                    "workdir": str(wt_a),
                    "branch": f"auto/{coord._task_id}/coder-a",
                },
                "coder-b": {
                    "verdict": "PASS", "agent_id": "coder-b",
                    "workdir": str(wt_b),
                    "branch": f"auto/{coord._task_id}/coder-b",
                },
                "coder-c": {
                    "verdict": "PASS", "agent_id": "coder-c",
                    "workdir": str(wt_c),
                    "branch": f"auto/{coord._task_id}/coder-c",
                },
            })

        # A merges first cleanly; B conflicts with A's shared.txt change;
        # C is unrelated and merges cleanly. Order of dict iteration in
        # Python 3.7+ is insertion order, so coder-c is processed third.
        merged_specialists = {item["specialist"] for item in summary["merged"]}
        conflict_specialists = {item["specialist"]
                                for item in summary["conflicts"]}

        self.assertIn("coder-a", merged_specialists)
        self.assertIn("coder-c", merged_specialists,
                      "an unrelated specialist should NOT be blocked by an "
                      "earlier conflict — that was the failure mode this "
                      "test guards.")
        self.assertIn("coder-b", conflict_specialists)

        # B's conflict files should be recorded.
        b_conflict = next(item for item in summary["conflicts"]
                          if item["specialist"] == "coder-b")
        self.assertIn("shared.txt", b_conflict["conflict_files"])

        # And the project tree should be clean after the conflicted merge
        # was aborted — no merge-in-progress state.
        status = self._run([
            "git", "-C", str(self.repo), "status", "--porcelain"])
        self.assertEqual(status.stdout.strip(), "",
                         f"project tree not clean after merge: {status.stdout}")

        # The merged content should reflect A's version (first writer wins,
        # B's conflicting write was aborted), and C's file should exist.
        self.assertEqual(
            (self.repo / "shared.txt").read_text(encoding="utf-8"),
            "A's version of shared\n",
        )
        self.assertTrue((self.repo / "c_only.txt").exists())


if __name__ == "__main__":
    unittest.main()
