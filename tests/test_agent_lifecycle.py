"""Regression tests for agent subprocess lifecycle cleanup."""
import asyncio
import unittest
from unittest.mock import patch

from agent import Agent


class ExitedProc:
    returncode = 0

    def terminate(self):
        raise AssertionError("terminate called for an exited process")


class RunningProc:
    returncode = None

    def __init__(self):
        self.terminated = False
        self.waits = 0

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    async def wait(self):
        self.waits += 1
        if self.returncode is None:
            await asyncio.sleep(10)
        return self.returncode


class TestAgentLifecycle(unittest.TestCase):
    def make_agent(self):
        return Agent(
            agent_id="agent_lifecycle",
            task_id="task_lifecycle",
            role="codex_smoke",
            depth=0,
            prompt="",
            workdir=".",
        )

    def test_kill_does_not_rewrite_exited_agent_status(self):
        agent = self.make_agent()
        agent._proc = ExitedProc()
        updates = []

        with patch("agent.update_agent",
                   lambda *args, **kwargs: updates.append((args, kwargs))):
            asyncio.run(agent.kill())

        self.assertEqual(updates, [])

    def test_finish_accepted_stops_running_process_as_done(self):
        agent = self.make_agent()
        proc = RunningProc()
        agent._proc = proc
        updates = []

        with patch("agent.update_agent",
                   lambda *args, **kwargs: updates.append((args, kwargs))):
            asyncio.run(agent.finish_accepted(timeout=0.01))

        self.assertTrue(proc.terminated)
        self.assertEqual(updates[-1][1]["status"], "done")


if __name__ == "__main__":
    unittest.main()
