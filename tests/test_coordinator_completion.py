import asyncio
import unittest
from unittest.mock import patch

import agent_driver
from agent import AgentMessage
from coordinator import Coordinator, CoordinatorConfig


class HangingAfterCompleteAgent:
    agent_id = "agent_complete"
    role = "solo_coder"
    depth = 0
    tokens_used = 0
    full_output = "TASK_COMPLETE: finished"

    async def stream(self):
        yield AgentMessage("complete", "finished")
        raise AssertionError("coordinator kept reading after TASK_COMPLETE")


class TestCoordinatorCompletion(unittest.TestCase):
    def test_drive_agent_returns_immediately_on_task_complete(self):
        coord = Coordinator(CoordinatorConfig())
        coord._task_id = "task_complete"
        coord._active_agents["agent_complete"] = HangingAfterCompleteAgent()

        with (
            patch("agent_driver.update_task", lambda *args, **kwargs: None),
            patch("agent_driver.log_event", lambda *args, **kwargs: None),
            patch.object(coord, "_render_message", lambda *args, **kwargs: None),
        ):
            result = asyncio.run(
                agent_driver.drive_agent(coord, "agent_complete"))

        self.assertEqual(result, "finished")


if __name__ == "__main__":
    unittest.main()
