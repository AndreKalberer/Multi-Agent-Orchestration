"""Tests for crash-recovery on Coordinator startup.

The Coordinator can't resume from a crashed prior run (in-memory state
is lost), but it CAN notice that a task is stuck in 'running' /
'dispatching' from a prior process and mark it 'abandoned' so the
dashboard stops claiming it's live. These tests exercise that path.
"""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class TestStoreCrashRecovery(unittest.TestCase):
    def setUp(self):
        # ignore_cleanup_errors: SQLite WAL files hang around briefly on
        # Windows after the connection closes, and we can't easily force
        # them released from Python. Don't fail teardown over it.
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        # Point store.DB_PATH at our temp file BEFORE importing init_db
        # so the schema lands there.
        self._patches = [patch("store.DB_PATH", self.db_path)]
        for p in self._patches:
            p.start()
        import store
        store.init_db()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _insert_task(self, *, status: str, updated_at_offset: float) -> str:
        """Helper: insert a task with the given status and a manual
        updated_at offset (negative = older)."""
        import store
        tid = f"task_{int(time.time() * 1000)}_{updated_at_offset:.0f}"
        now = time.time()
        with store.conn() as c:
            c.execute(
                "INSERT INTO tasks (id, description, status, token_budget, "
                "agent_slot_budget, max_depth, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tid, "test", status, 1000, 5, 2, now, now + updated_at_offset),
            )
        return tid

    def test_old_running_task_is_marked_abandoned(self):
        import store
        tid = self._insert_task(status="running", updated_at_offset=-3600)

        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)

        self.assertEqual(abandoned, [tid])
        task = store.get_task(tid)
        self.assertEqual(task["status"], "abandoned")
        self.assertIn("abandoned", (task["result"] or "").lower())

    def test_recent_running_task_is_left_alone(self):
        # Threshold is 600s, this task was updated 100s ago — concurrent
        # live coordinator, do NOT abandon.
        import store
        tid = self._insert_task(status="running", updated_at_offset=-100)

        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)

        self.assertEqual(abandoned, [])
        task = store.get_task(tid)
        self.assertEqual(task["status"], "running")

    def test_already_done_task_is_left_alone(self):
        import store
        tid = self._insert_task(status="done", updated_at_offset=-7200)
        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)
        self.assertEqual(abandoned, [])
        task = store.get_task(tid)
        self.assertEqual(task["status"], "done")

    def test_stale_dispatching_task_is_abandoned(self):
        import store
        tid = self._insert_task(status="dispatching", updated_at_offset=-3600)
        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)
        self.assertEqual(abandoned, [tid])

    def test_abandoned_task_emits_event(self):
        import store
        tid = self._insert_task(status="running", updated_at_offset=-3600)
        store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)
        # Check the event was logged
        with sqlite3.connect(str(self.db_path)) as c:
            c.row_factory = sqlite3.Row
            row = c.execute(
                "SELECT kind FROM events WHERE task_id = ?", (tid,)
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["kind"], "task_abandoned_at_startup")


if __name__ == "__main__":
    unittest.main()
