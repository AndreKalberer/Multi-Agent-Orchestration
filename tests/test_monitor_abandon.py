"""Integration test: monitor abandons itself after N consecutive failures.

Before Phase 0 this code path was a bare `except Exception` that
silently swallowed errors and retried forever — the worst kind of
silent-failure mode for the autonomy safety story. Now the monitor:
  (a) logs the full traceback to the event log
  (b) counts consecutive failures
  (c) abandons (loudly) after the configured threshold

This test exercises (b) and (c) by making `_spawn_agent` raise every
call, then verifying that `monitor_loop` returns after
MONITOR_MAX_CONSECUTIVE_FAILURES iterations and emits a
`monitor_abandoned` event.
"""
import asyncio
import unittest
from unittest.mock import patch

import monitor as monitor_module
from coordinator import Coordinator, CoordinatorConfig


class FailingSpawnCoordinator(Coordinator):
    """Coordinator whose `_spawn_agent` always raises — simulates a
    persistent failure mode (DB locked, role registry broken, etc.)."""

    async def _spawn_agent(self, *args, **kwargs):
        raise RuntimeError("simulated spawn failure")


class TestMonitorAbandon(unittest.TestCase):
    def test_monitor_abandons_after_threshold_consecutive_failures(self):
        # Tight config so the test runs fast: 1s interval, 3 failures
        # before abandon, instead of the production 90s / 5.
        config = CoordinatorConfig(
            monitor_interval=0.05,
            monitor_max_consecutive_failures=3,
        )
        coord = FailingSpawnCoordinator(config)
        coord._task_id = "task_test_monitor_abandon"

        # Fake event log so we can inspect what was emitted.
        events = []

        def fake_log_event(kind, *, task_id=None, agent_id=None, payload=None):
            events.append({"kind": kind, "payload": payload or {}})

        # Fake get_task that returns "running" status forever so the
        # loop doesn't exit on the status-check branch.
        def fake_get_task(_tid):
            return {"status": "running", "description": "t",
                    "created_at": 0.0, "tokens_used": 0,
                    "token_budget": 1000, "agent_slots_used": 0,
                    "agent_slot_budget": 10, "complexity_score": None}

        with (patch.object(monitor_module, "log_event", fake_log_event),
              patch.object(monitor_module, "get_task", fake_get_task),
              patch.object(monitor_module, "list_agents_for_task",
                           lambda tid: []),
              patch.object(monitor_module, "recent_events",
                           lambda tid, limit=100: [])):
            # asyncio.wait_for limits the test to a few seconds in case
            # the abandon mechanism is broken — we'd hang otherwise.
            asyncio.run(asyncio.wait_for(
                monitor_module.monitor_loop(coord),
                timeout=5.0,
            ))

        # The loop should have abandoned after exactly the threshold
        # number of failures. Check the abandon event was logged.
        kinds = [e["kind"] for e in events]
        self.assertIn("monitor_abandoned", kinds,
                      f"monitor never abandoned; events: {kinds}")
        # And several monitor_error events should have preceded it.
        error_count = sum(1 for k in kinds if k == "monitor_error")
        self.assertGreaterEqual(error_count, 3,
                                f"expected >=3 monitor_error before abandon; "
                                f"got {error_count} (events: {kinds})")

        # Abandon event carries the threshold-exceeded reason and a
        # traceback.
        abandon_evt = next(e for e in events if e["kind"] == "monitor_abandoned")
        self.assertIn("consecutive failures", abandon_evt["payload"]["reason"])
        self.assertIn("last_traceback", abandon_evt["payload"])


if __name__ == "__main__":
    unittest.main()
