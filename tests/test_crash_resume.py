"""Phase 4d tests: stale task → abandoned with recovered partial → resumable.

The pieces:
  - `store.reconstruct_task_partial_output` walks the event log and
    returns the best partial-output text it can.
  - `store.mark_stale_running_tasks_abandoned` embeds that partial
    into the task's `result` so the dashboard shows something useful
    and `orchestrator resume` can pick it up.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class TestReconstructPartial(unittest.TestCase):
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

    def _insert_event(self, *, task_id, kind, payload):
        import store
        with store.conn() as c:
            c.execute(
                "INSERT INTO events (ts, task_id, kind, payload) "
                "VALUES (?, ?, ?, ?)",
                (time.time(), task_id, kind, json.dumps(payload)),
            )

    def test_reconstruct_returns_empty_for_unknown_task(self):
        import store
        self.assertEqual(store.reconstruct_task_partial_output("nope"), "")

    def test_reconstruct_prefers_task_done_result(self):
        import store
        self._insert_event(task_id="t1", kind="child_completed",
                           payload={"child_agent_id": "agent_abcdef",
                                    "result_preview": "child said hi"})
        self._insert_event(task_id="t1", kind="task_done",
                           payload={"result": "FINAL ANSWER"})
        self.assertEqual(
            store.reconstruct_task_partial_output("t1"),
            "FINAL ANSWER",
        )

    def test_reconstruct_assembles_children_when_no_task_done(self):
        import store
        self._insert_event(task_id="t2", kind="child_completed",
                           payload={"child_agent_id": "agent_aaa111",
                                    "result_preview": "module A done"})
        self._insert_event(task_id="t2", kind="child_completed",
                           payload={"child_agent_id": "agent_bbb222",
                                    "result_preview": "module B done"})
        out = store.reconstruct_task_partial_output("t2")
        self.assertIn("module A done", out)
        self.assertIn("module B done", out)
        # Per-child preserves the agent id (last 6 chars) so the user
        # can correlate against the event log.
        self.assertIn("aaa111", out)
        self.assertIn("bbb222", out)


class TestMarkStaleEmbedsPartial(unittest.TestCase):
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

    def test_stale_task_gets_partial_baked_into_result(self):
        import store
        now = time.time()
        with store.conn() as c:
            c.execute(
                "INSERT INTO tasks (id, description, status, "
                "token_budget, agent_slot_budget, max_depth, "
                "created_at, updated_at) "
                "VALUES (?, ?, 'running', 1000, 5, 2, ?, ?)",
                ("task_stale", "do the thing", now - 3600, now - 3600),
            )
            c.execute(
                "INSERT INTO events (ts, task_id, kind, payload) "
                "VALUES (?, ?, 'child_completed', ?)",
                (now - 3550, "task_stale",
                 json.dumps({"child_agent_id": "agent_abcdef",
                             "result_preview": "got partway through"})),
            )

        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)

        self.assertEqual(abandoned, ["task_stale"])
        task = store.get_task("task_stale")
        self.assertEqual(task["status"], "abandoned")
        # The partial output got embedded in the abandonment note.
        self.assertIn("got partway through", task["result"] or "")
        self.assertIn("orchestrator resume task_stale", task["result"] or "")

    def test_stale_task_without_events_still_marked_clean(self):
        import store
        now = time.time()
        with store.conn() as c:
            c.execute(
                "INSERT INTO tasks (id, description, status, "
                "token_budget, agent_slot_budget, max_depth, "
                "created_at, updated_at) "
                "VALUES (?, ?, 'running', 1000, 5, 2, ?, ?)",
                ("task_blank", "early death", now - 3600, now - 3600),
            )

        abandoned = store.mark_stale_running_tasks_abandoned(
            stale_threshold_seconds=600.0)

        self.assertEqual(abandoned, ["task_blank"])
        task = store.get_task("task_blank")
        self.assertEqual(task["status"], "abandoned")
        # No partial → no "recovered" preamble.
        self.assertNotIn("recovered partial output", task["result"] or "")


if __name__ == "__main__":
    unittest.main()
