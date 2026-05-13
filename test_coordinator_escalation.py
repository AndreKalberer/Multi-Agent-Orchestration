"""Unit tests for ESCALATE auto-promotion in coordinator._drive_agent.

When a solo agent emits ESCALATE with suggested_topology=team the coordinator
should re-run the dispatcher (with the original task + partial output) and
continue on the new path rather than returning a partial result.
"""
import asyncio
import unittest
from unittest.mock import patch

from agent import AgentMessage
from coordinator import Coordinator, CoordinatorConfig


class _FakeEscalatingAgent:
    agent_id = "agent_esc_001"
    role = "solo_coder"
    depth = 0
    tokens_used = 10
    session_id = None
    full_output = "Partial work: step 1 done"

    async def stream(self):
        yield AgentMessage("escalate", "ESCALATE: ...", {
            "reason": "task too complex for solo",
            "suggested_topology": "team",
        })

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


class _FakePromotedAgent:
    agent_id = "agent_promoted_001"
    role = "solo_promoted"
    depth = 0
    tokens_used = 50
    session_id = None
    full_output = "Promoted result"

    async def stream(self):
        yield AgentMessage("complete", "Promoted result")

    async def finish_accepted(self, status="done", timeout=2.0):
        pass

    async def kill(self):
        pass


class TestEscalateAutoPromotion(unittest.TestCase):

    def test_escalate_team_triggers_redispatch_and_continues(self):
        """ESCALATE{suggested_topology:team} re-dispatches and returns the
        promoted agent's result, not a partial-output error string."""
        coord = Coordinator(CoordinatorConfig())
        coord._task_id = "task_esc_test"

        esc_agent = _FakeEscalatingAgent()
        promoted_agent = _FakePromotedAgent()
        coord._active_agents[esc_agent.agent_id] = esc_agent

        events = []

        async def fake_run_dispatcher(description):
            assert "Partial output so far" in description, (
                "_run_dispatcher was not called with augmented context")
            assert "Original complex task" in description
            return ("solo", {
                "role_name": "solo_promoted",
                "system_prompt": "You are a promoted solo agent.",
                "allowed_tools": [],
                "token_budget": 50_000,
            })

        async def fake_spawn_agent(role, prompt, depth, parent_agent_id, **kwargs):
            coord._active_agents[promoted_agent.agent_id] = promoted_agent
            return promoted_agent.agent_id

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.get_task", return_value={
                "description": "Original complex task",
                "tokens_used": 0,
            }),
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
            result = asyncio.run(coord._drive_agent(esc_agent.agent_id))

        self.assertEqual(result, "Promoted result",
                         "Expected promoted agent result, got: " + repr(result))
        self.assertIn("escalate_request", events,
                      "escalate_request event not logged")
        self.assertIn("escalate_auto_promotion_started", events,
                      "escalate_auto_promotion_started event not logged")
        self.assertIn("escalate_auto_promotion_dispatched", events,
                      "escalate_auto_promotion_dispatched event not logged")

    def test_escalate_without_team_suggestion_returns_partial(self):
        """ESCALATE without suggested_topology=team keeps the original
        partial-output-and-stop behavior."""
        coord = Coordinator(CoordinatorConfig())
        coord._task_id = "task_esc_nopromotion"

        class _FakeNoTeamAgent:
            agent_id = "agent_nopromote"
            role = "solo_coder"
            depth = 0
            tokens_used = 0
            session_id = None
            full_output = "some partial output"

            async def stream(self):
                yield AgentMessage("escalate", "ESCALATE: ...", {
                    "reason": "too hard",
                })

            async def finish_accepted(self, status="done", timeout=2.0):
                pass

            async def kill(self):
                pass

        coord._active_agents["agent_nopromote"] = _FakeNoTeamAgent()

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.get_task", return_value={
                "description": "task", "tokens_used": 0}),
            patch("coordinator.log_event", lambda *a, **kw: None),
            patch.object(coord, "_render_message", lambda *a, **kw: None),
        ):
            result = asyncio.run(coord._drive_agent("agent_nopromote"))

        self.assertIn("[escalation requested:", result)
        self.assertIn("some partial output", result)

    def test_escalate_team_inside_escalation_round_returns_partial(self):
        """A nested ESCALATE (already in _escalation_round) must not loop —
        it falls through to the partial-output path."""
        coord = Coordinator(CoordinatorConfig())
        coord._task_id = "task_esc_nested"

        class _FakeNestedEscAgent:
            agent_id = "agent_nested_esc"
            role = "solo_coder"
            depth = 0
            tokens_used = 0
            session_id = None
            full_output = "nested partial output"

            async def stream(self):
                yield AgentMessage("escalate", "ESCALATE: ...", {
                    "reason": "still too complex",
                    "suggested_topology": "team",
                })

            async def finish_accepted(self, status="done", timeout=2.0):
                pass

            async def kill(self):
                pass

        coord._active_agents["agent_nested_esc"] = _FakeNestedEscAgent()

        with (
            patch("coordinator.update_agent", lambda *a, **kw: None),
            patch("coordinator.increment_task_tokens", lambda *a, **kw: None),
            patch("coordinator.get_task", return_value={
                "description": "task", "tokens_used": 0}),
            patch("coordinator.log_event", lambda *a, **kw: None),
            patch.object(coord, "_render_message", lambda *a, **kw: None),
        ):
            result = asyncio.run(
                coord._drive_agent("agent_nested_esc", _escalation_round=True))

        self.assertIn("[escalation requested:", result)
        self.assertIn("nested partial output", result)


if __name__ == "__main__":
    unittest.main()
