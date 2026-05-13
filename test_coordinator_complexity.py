"""Unit tests for COMPLEXITY_UPDATE threshold-based re-dispatch in
coordinator._drive_agent.

Three properties verified:
  1. A COMPLEXITY_UPDATE score below the threshold does NOT trigger re-dispatch.
  2. A score at or above the threshold logs exactly one
     'complexity_redispatch_requested' event and triggers exactly one
     re-dispatch (new dispatcher call + new agent).
  3. A second high-score COMPLEXITY_UPDATE after re-dispatch does NOT trigger
     a second re-dispatch — the _complexity_redispatched guard on the
     Coordinator instance prevents infinite loops.

No real Claude API calls are made; all agents are synchronous fakes.
"""
import asyncio
import unittest
from unittest.mock import patch

from agent import AgentMessage
from coordinator import Coordinator, CoordinatorConfig


# ---------------------------------------------------------------------------
# Fake agents
# ---------------------------------------------------------------------------

class _FakeLowScoreAgent:
    agent_id = "agent_low_001"
    role = "solo_coder"
    depth = 0
    tokens_used = 0
    session_id = None
    full_output = "partial low complexity output"

    async def stream(self):
        yield AgentMessage("complexity", "COMPLEXITY_UPDATE: ...", {"score": 5})
        yield AgentMessage("complete", "done cheap")

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


class _FakeHighScoreAgent:
    """Emits one high-score complexity update then stops (no TASK_COMPLETE).
    The coordinator should break the loop and re-dispatch."""
    agent_id = "agent_high_001"
    role = "solo_coder"
    depth = 0
    tokens_used = 0
    session_id = None
    full_output = "partial high complexity output"

    async def stream(self):
        yield AgentMessage("complexity", "COMPLEXITY_UPDATE: ...", {"score": 9})

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


class _FakeRedispatchedAgent:
    """The agent that runs after the complexity re-dispatch."""
    agent_id = "agent_redispatched_001"
    role = "solo_promoted"
    depth = 0
    tokens_used = 0
    session_id = None
    full_output = "redispatched output"

    async def stream(self):
        yield AgentMessage("complete", "redispatched result")

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


class _FakeSecondHighScoreAgent:
    """Redispatched agent that ALSO emits a high score.
    The guard should prevent a second re-dispatch; it should just complete."""
    agent_id = "agent_second_high_001"
    role = "solo_second"
    depth = 0
    tokens_used = 0
    session_id = None
    full_output = "second redispatched output"

    async def stream(self):
        yield AgentMessage("complexity", "COMPLEXITY_UPDATE: ...", {"score": 10})
        yield AgentMessage("complete", "done after second high complexity")

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestComplexityRedispatch(unittest.TestCase):

    def _make_coord(self, threshold: int = 8) -> Coordinator:
        coord = Coordinator(CoordinatorConfig(
            complexity_redispatch_threshold=threshold))
        coord._task_id = "task_complexity_test"
        coord._original_task = "original task description"
        return coord

    # ------------------------------------------------------------------
    # Test 1: low score — no re-dispatch
    # ------------------------------------------------------------------
    def test_low_score_does_not_trigger_redispatch(self):
        """COMPLEXITY_UPDATE below threshold completes normally without
        logging complexity_redispatch_requested or calling _run_dispatcher."""
        coord = self._make_coord()
        agent = _FakeLowScoreAgent()
        coord._active_agents[agent.agent_id] = agent

        events = []
        dispatch_calls = []

        async def fake_run_dispatcher(description):
            dispatch_calls.append(description)
            return ("fast_path", {"answer": "should not be reached"})

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.update_task", lambda *a, **kw: None),
            patch("coordinator.get_task",
                  return_value={"description": "original task description",
                                "tokens_used": 0}),
            patch("coordinator.log_event",
                  lambda *a, **kw: events.append(a[0])),
            patch.object(coord, "_render_message", lambda *a, **kw: None),
            patch.object(coord, "_run_dispatcher", fake_run_dispatcher),
        ):
            result = asyncio.run(coord._drive_agent(agent.agent_id))

        self.assertEqual(result, "done cheap")
        self.assertNotIn("complexity_redispatch_requested", events,
                         "Unexpected complexity_redispatch_requested event for low score")
        self.assertEqual(dispatch_calls, [],
                         "_run_dispatcher should not be called for low score")

    # ------------------------------------------------------------------
    # Test 2: high score — exactly one re-dispatch
    # ------------------------------------------------------------------
    def test_high_score_triggers_one_redispatch(self):
        """COMPLEXITY_UPDATE at or above threshold logs exactly one
        complexity_redispatch_requested event and calls _run_dispatcher once."""
        coord = self._make_coord()
        high_agent = _FakeHighScoreAgent()
        redispatched_agent = _FakeRedispatchedAgent()
        coord._active_agents[high_agent.agent_id] = high_agent

        events = []
        dispatch_calls = []

        async def fake_run_dispatcher(description):
            dispatch_calls.append(description)
            # Verify augmented context contains both the original task and output
            self.assertIn("original task description", description)
            self.assertIn("partial high complexity output", description)
            return ("solo", {
                "role_name": "solo_promoted",
                "system_prompt": "You are a promoted solo agent.",
                "allowed_tools": [],
                "token_budget": 50_000,
            })

        async def fake_spawn_agent(role, prompt, depth, parent_agent_id, **kwargs):
            coord._active_agents[redispatched_agent.agent_id] = redispatched_agent
            return redispatched_agent.agent_id

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.update_task", lambda *a, **kw: None),
            patch("coordinator.get_task",
                  return_value={"description": "original task description",
                                "tokens_used": 0}),
            patch("coordinator.log_event",
                  lambda *a, **kw: events.append(a[0])),
            patch("coordinator.build_solo_role", return_value={
                "system_prompt": "promoted solo",
                "allowed_tools": [],
                "model": "sonnet",
                "_dynamic": True,
            }),
            patch.object(coord, "_render_message", lambda *a, **kw: None),
            patch.object(coord, "_run_dispatcher", fake_run_dispatcher),
            patch.object(coord, "_spawn_agent", fake_spawn_agent),
        ):
            result = asyncio.run(coord._drive_agent(high_agent.agent_id))

        self.assertEqual(result, "redispatched result",
                         "Expected redispatched agent result, got: " + repr(result))
        self.assertEqual(events.count("complexity_redispatch_requested"), 1,
                         f"Expected exactly 1 complexity_redispatch_requested, "
                         f"got {events.count('complexity_redispatch_requested')}. "
                         f"All events: {events}")
        self.assertEqual(len(dispatch_calls), 1,
                         f"Expected _run_dispatcher called once, got {len(dispatch_calls)}")

    # ------------------------------------------------------------------
    # Test 3: second high score after re-dispatch — guard prevents loop
    # ------------------------------------------------------------------
    def test_second_high_score_after_redispatch_does_not_loop(self):
        """Once a complexity re-dispatch has occurred, a subsequent high-score
        COMPLEXITY_UPDATE from the new agent does NOT trigger a second
        re-dispatch — _complexity_redispatched is already True."""
        coord = self._make_coord()
        high_agent = _FakeHighScoreAgent()
        second_high_agent = _FakeSecondHighScoreAgent()
        coord._active_agents[high_agent.agent_id] = high_agent

        events = []
        dispatch_call_count = [0]

        async def fake_run_dispatcher(description):
            dispatch_call_count[0] += 1
            return ("solo", {
                "role_name": "solo_second",
                "system_prompt": "second agent",
                "allowed_tools": [],
                "token_budget": 50_000,
            })

        async def fake_spawn_agent(role, prompt, depth, parent_agent_id, **kwargs):
            coord._active_agents[second_high_agent.agent_id] = second_high_agent
            return second_high_agent.agent_id

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.update_task", lambda *a, **kw: None),
            patch("coordinator.get_task",
                  return_value={"description": "original task description",
                                "tokens_used": 0}),
            patch("coordinator.log_event",
                  lambda *a, **kw: events.append(a[0])),
            patch("coordinator.build_solo_role", return_value={
                "system_prompt": "second agent",
                "allowed_tools": [],
                "model": "sonnet",
                "_dynamic": True,
            }),
            patch.object(coord, "_render_message", lambda *a, **kw: None),
            patch.object(coord, "_run_dispatcher", fake_run_dispatcher),
            patch.object(coord, "_spawn_agent", fake_spawn_agent),
        ):
            result = asyncio.run(coord._drive_agent(high_agent.agent_id))

        self.assertEqual(
            events.count("complexity_redispatch_requested"), 1,
            f"Expected exactly 1 complexity_redispatch_requested total "
            f"(guard must block the second), got "
            f"{events.count('complexity_redispatch_requested')}. "
            f"All events: {events}")
        self.assertEqual(dispatch_call_count[0], 1,
                         f"Expected _run_dispatcher called exactly once, "
                         f"got {dispatch_call_count[0]}")
        self.assertEqual(result, "done after second high complexity",
                         "Second agent should complete normally without re-dispatching")


if __name__ == "__main__":
    unittest.main()
