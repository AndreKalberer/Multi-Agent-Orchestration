"""End-to-end test: spawn `run.py` against a real `claude` subprocess.

CLAUDE.md mandates "test by running, not by parsing." None of the other
tests do this — they patch out the agent stream or mock subprocess.
This one actually invokes the dispatcher against the live claude CLI on
the user's machine, so a regression in CLI flag handling, event stream
parsing, or store-write paths surfaces here even if every unit test
passes.

Skipped automatically if `claude` isn't on PATH so unit-test-only
environments don't fail. To force-run: ensure `claude` is installed and
authenticated, then `py -m unittest tests.test_e2e_run`.

Cost note: each run of this test spawns one dispatcher agent (sonnet)
that hits the FAST_PATH branch — small but non-zero plan-credit cost
per invocation.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
import uuid
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "logs" / "orchestrator.db"


@unittest.skipUnless(shutil.which("claude"),
                     "claude CLI not on PATH; install Claude Code first")
class TestEndToEndRun(unittest.TestCase):
    def test_fast_path_arithmetic_completes_and_writes_to_event_log(self):
        # Unique marker so we can find this run's row without colliding
        # with earlier runs in the shared logs/orchestrator.db.
        marker = f"e2e_test_{uuid.uuid4().hex[:8]}"
        task = f"What is 2+2? (test marker: {marker})"

        env = os.environ.copy()
        env.pop("PROJECT_DIR", None)
        env.pop("ORCHESTRATOR_FORCE_DIRTY", None)
        env["PYTHONUTF8"] = "1"  # avoid cp1252 issues on Windows
        result = subprocess.run(
            [sys.executable, "run.py", task],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )

        self.assertEqual(
            result.returncode, 0,
            f"run.py failed (rc={result.returncode})\n"
            f"stdout={result.stdout[-1500:]}\n"
            f"stderr={result.stderr[-1500:]}",
        )
        # FAST_PATH returns the textual answer; "4" should be somewhere
        # in stdout.
        self.assertIn(
            "4", result.stdout,
            f"expected '4' in stdout; got:\n{result.stdout[-1500:]}",
        )

        # Now verify the run hit the persisted event log.
        self.assertTrue(
            DB_PATH.exists(), f"events DB not created at {DB_PATH}")

        with sqlite3.connect(str(DB_PATH)) as conn:
            row = conn.execute(
                "SELECT id, status, dispatch_decision FROM tasks "
                "WHERE description LIKE ? "
                "ORDER BY created_at DESC LIMIT 1",
                (f"%{marker}%",),
            ).fetchone()
        self.assertIsNotNone(
            row, f"no task row for marker {marker} in {DB_PATH}")
        task_id, status, dispatch = row
        self.assertEqual(
            status, "done",
            f"task did not complete cleanly: status={status}")

        with sqlite3.connect(str(DB_PATH)) as conn:
            kinds = [r[0] for r in conn.execute(
                "SELECT kind FROM events WHERE task_id = ?",
                (task_id,),
            ).fetchall()]
        self.assertIn(
            "task_done", kinds,
            f"task_done event missing; events recorded: {kinds}")


if __name__ == "__main__":
    unittest.main()
