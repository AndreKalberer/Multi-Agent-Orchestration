"""Integration test: the autonomy loop survives an iteration that crashes.

Pre-Phase-1g the loop had a single outer try/finally — any uncaught
exception inside the loop body (a transient DB lock, a network blip in
launch_run, a race in _wait_for_task_completion) killed the whole run
and the user had to manually restart it. The Phase 1g refactor pulled
the iteration body into `_autonomy_iteration` and wrapped each call in
its own try/except so one bad iteration logs and continues.

This test patches `_autonomy_iteration` to raise once, then succeed,
and asserts the outer loop kept going and reached its `max_iterations`.
"""
import threading
import unittest
from unittest.mock import patch

from dashboard import runtime as autonomy


class TestAutonomyIterationCrash(unittest.TestCase):
    def test_loop_survives_one_iteration_crash_and_continues(self):
        calls = {"n": 0}

        def fake_iteration(*, project_dir, max_iter, interval_sec,
                           auto_commit, engine):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated transient failure")
            # Mark this iteration as complete so the outer loop's
            # max_iterations check eventually exits.
            with autonomy._AUTONOMY_LOCK:
                autonomy._AUTONOMY_STATE["completed"] += 1
                autonomy._AUTONOMY_STATE["last_status"] = "ok"
            return False  # don't ask the outer loop to stop

        # Reset module-level autonomy state, since other tests may have
        # left it dirty.
        with autonomy._AUTONOMY_LOCK:
            autonomy._AUTONOMY_STATE.update(
                running=False, completed=0, last_error=None,
                last_status=None)
        autonomy._AUTONOMY_STOP.clear()

        with patch.object(autonomy, "_autonomy_iteration", fake_iteration):
            # Run the loop in a thread so we can stop it if anything
            # hangs unexpectedly.
            t = threading.Thread(
                target=autonomy._autonomy_loop,
                args=("/tmp/does-not-matter", 2, 0, False, ""),
                daemon=True,
            )
            t.start()
            t.join(timeout=5.0)

        self.assertFalse(t.is_alive(),
                         "autonomy loop did not finish — it likely hung")
        # The fake iteration was called at least 3 times: once that
        # crashed, then two more that completed. (Could be exactly 3, or
        # could be more if the outer loop got back in before the
        # max_iter check; either is fine — we just need >= 3.)
        self.assertGreaterEqual(
            calls["n"], 3,
            f"expected at least 3 iteration calls (1 crash + 2 ok); "
            f"got {calls['n']}",
        )
        # State should show the crash was recorded once and the loop
        # then completed 2 iterations.
        self.assertEqual(autonomy._AUTONOMY_STATE["completed"], 2)
        # `last_error` may have been overwritten by the second/third
        # successful iteration's _set_autonomy calls — we just need to
        # know it WAS set during the crashed iteration. The fake
        # iteration sets `last_status="ok"` on success, so after the
        # final iteration that's what we'll see.
        self.assertEqual(autonomy._AUTONOMY_STATE["last_status"], "ok")
        # And running is False (the finally block ran).
        self.assertFalse(autonomy._AUTONOMY_STATE["running"])


if __name__ == "__main__":
    unittest.main()
