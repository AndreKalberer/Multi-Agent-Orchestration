"""Regression tests for coordinator handling of agent startup failures."""
import asyncio
import unittest
from unittest.mock import patch

from coordinator import Coordinator, CoordinatorConfig


class TestCoordinatorSpawnFailure(unittest.TestCase):
    def test_spawn_agent_marks_row_failed_when_subprocess_start_fails(self):
        coord = Coordinator(CoordinatorConfig())
        coord._task_id = "task_spawn_fail"
        updates = []
        events = []

        async def fail_start(_agent):
            raise FileNotFoundError("missing cli")

        with (
            patch("coordinator.get_task", return_value={
                "agent_slots_used": 0,
                "agent_slot_budget": 3,
                "tokens_used": 0,
                "token_budget": 1000,
                "max_depth": 2,
            }),
            patch("coordinator.create_agent", return_value="agent_spawn_fail"),
            patch("coordinator.update_agent",
                  lambda *args, **kwargs: updates.append((args, kwargs))),
            patch("coordinator.log_event",
                  lambda *args, **kwargs: events.append((args, kwargs))),
            patch("coordinator.Agent.start", fail_start),
        ):
            result = asyncio.run(coord._spawn_agent(
                role="codex_smoke",
                prompt="hello",
                depth=0,
                parent_agent_id=None,
            ))

        self.assertIsNone(result)
        self.assertNotIn("agent_spawn_fail", coord._active_agents)
        self.assertTrue(any(
            kwargs.get("status") == "failed"
            for _args, kwargs in updates
        ))
        self.assertTrue(any(
            args and args[0] == "agent_start_failed"
            for args, _kwargs in events
        ))


if __name__ == "__main__":
    unittest.main()
