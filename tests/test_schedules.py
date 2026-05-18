"""Tests for the Phase 3f scheduler.

Covers the store-level CRUD + due-query (`store.py`) and the worker's
fire-and-advance logic (`dashboard/runtime._fire_schedule`). Doesn't
exercise the actual launch_run subprocess; that's mocked.
"""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class TestSchedulesStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        self._patches = [patch("store.DB_PATH", self.db_path)]
        for p in self._patches:
            p.start()
        import store
        store.init_db()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_create_and_list(self):
        import store
        sid = store.create_schedule(
            description="run this",
            next_fire_at=time.time() + 60,
            interval_seconds=3600,
        )
        rows = store.list_schedules()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], sid)
        self.assertEqual(rows[0]["description"], "run this")
        self.assertEqual(rows[0]["interval_seconds"], 3600)

    def test_get_due_only_returns_enabled_and_past(self):
        import store
        now = time.time()
        # Past, enabled — should be returned.
        past = store.create_schedule(
            description="past", next_fire_at=now - 10,
            interval_seconds=60)
        # Past, disabled — should NOT be returned.
        store.create_schedule(
            description="past-disabled", next_fire_at=now - 10,
            interval_seconds=60, enabled=False)
        # Future — should NOT be returned.
        store.create_schedule(
            description="future", next_fire_at=now + 600,
            interval_seconds=60)
        due = store.get_due_schedules(now=now)
        self.assertEqual([s["id"] for s in due], [past])

    def test_update_and_delete(self):
        import store
        sid = store.create_schedule(
            description="x", next_fire_at=0.0)
        store.update_schedule(sid, description="y", enabled=False)
        self.assertEqual(store.get_schedule(sid)["description"], "y")
        self.assertEqual(store.get_schedule(sid)["enabled"], 0)
        store.delete_schedule(sid)
        self.assertIsNone(store.get_schedule(sid))


class TestFireSchedule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "orchestrator.db"
        self._patches = [
            patch("store.DB_PATH", self.db_path),
            patch("dashboard.store.DB_PATH", self.db_path),
        ]
        for p in self._patches:
            p.start()
        import store
        store.init_db()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_recurring_schedule_advances_next_fire(self):
        import store
        from dashboard import runtime as rt

        now = time.time()
        sid = store.create_schedule(
            description="recurring", next_fire_at=now - 5,
            interval_seconds=120)

        # Stub the actual subprocess launch — we just want the
        # accounting to advance.
        with patch.object(
                rt, "launch_run",
                return_value={"ok": True, "launch_id": "lnch_abc"}):
            sched = store.get_schedule(sid)
            rt._fire_schedule(sched)

        updated = store.get_schedule(sid)
        # Recurring + enabled stays enabled.
        self.assertEqual(updated["enabled"], 1)
        # next_fire_at should now be in the future.
        self.assertGreater(updated["next_fire_at"], time.time())
        # last_fired_at is set.
        self.assertIsNotNone(updated["last_fired_at"])
        self.assertEqual(updated["last_task_id"], "lnch_abc")

    def test_one_shot_schedule_disables_itself(self):
        import store
        from dashboard import runtime as rt

        sid = store.create_schedule(
            description="one-shot", next_fire_at=time.time() - 5,
            interval_seconds=0)

        with patch.object(
                rt, "launch_run",
                return_value={"ok": True, "launch_id": "lnch_xyz"}):
            rt._fire_schedule(store.get_schedule(sid))

        updated = store.get_schedule(sid)
        self.assertEqual(updated["enabled"], 0,
                         "one-shot schedule should be disabled after firing")


if __name__ == "__main__":
    unittest.main()
