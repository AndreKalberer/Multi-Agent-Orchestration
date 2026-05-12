"""Regression tests for the creative task-scout role."""
import asyncio
import unittest

from coordinator import Coordinator, CoordinatorConfig
from dashboard import INDEX_HTML, SCOUT_PROMPT
from roles import get_role


class RecordingCoordinator(Coordinator):
    async def _spawn_agent(self, role, prompt, depth, parent_agent_id=None,
                           workdir_override=None):
        self.spawned = {
            "role": role,
            "prompt": prompt,
            "depth": depth,
            "parent_agent_id": parent_agent_id,
            "workdir_override": workdir_override,
        }
        return "agent_test"

    async def _drive_agent(self, agent_id):
        return "TASK_COMPLETE: test"


class TestCreativeTaskScout(unittest.TestCase):
    def test_role_is_registered_for_codex_task_generation(self):
        role = get_role("creative_task_scout")

        self.assertEqual(role["engine"], "codex")
        self.assertIn("Write", role["allowed_tools"])
        self.assertIn("logs/ideas.md", role["system_prompt"])
        self.assertIn("Diverge", role["system_prompt"])
        self.assertIn("Converge", role["system_prompt"])

    def test_autonomy_scout_prompt_requests_creative_task_scout(self):
        self.assertIn("creative_task_scout", SCOUT_PROMPT)
        self.assertIn("logs/ideas.md", SCOUT_PROMPT)
        self.assertIn("8 to 15", SCOUT_PROMPT)

    def test_dashboard_exposes_manual_idea_generation(self):
        self.assertIn('id="ideas-generate"', INDEX_HTML)
        self.assertIn("/api/ideas/generate", INDEX_HTML)
        self.assertIn("Generate ideas", INDEX_HTML)

    def test_solo_path_uses_registered_creative_task_scout_role(self):
        coord = RecordingCoordinator(CoordinatorConfig())

        result = asyncio.run(coord._run_solo(
            "make tasks",
            {
                "role_name": "creative_task_scout",
                "system_prompt": "this dynamic prompt should not shadow role",
                "allowed_tools": [],
                "token_budget": 1,
            },
        ))

        self.assertEqual(result, "TASK_COMPLETE: test")
        self.assertEqual(coord.spawned["role"], "creative_task_scout")
        self.assertNotIn("creative_task_scout", coord._dynamic_roles)


if __name__ == "__main__":
    unittest.main()
