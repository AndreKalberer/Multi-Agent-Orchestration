"""Regression tests for the creative task-scout role."""
import asyncio
import unittest
from unittest.mock import patch

import dispatch
from coordinator import Coordinator, CoordinatorConfig
from dashboard import INDEX_HTML, SCOUT_PROMPT
from dashboard.frontend import STATIC_DIR
from roles import get_role


# After Phase 3a the dashboard frontend is split: HTML shell in
# index.html, behaviour in app.js, styles in app.css. Tests that
# previously grepped INDEX_HTML for JS-side identifiers now grep
# the combined bundle.
APP_JS = (STATIC_DIR / "app.js").read_text(encoding="utf-8")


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


async def _fake_drive_agent(coord, agent_id, **kwargs):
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
        self.assertIn('id="ideas-generate"', APP_JS)
        self.assertIn("/api/ideas/generate", APP_JS)
        self.assertIn("Generate ideas", APP_JS)

    def test_solo_path_uses_registered_creative_task_scout_role(self):
        coord = RecordingCoordinator(CoordinatorConfig())

        # dispatch.run_solo late-imports drive_agent from agent_driver;
        # patch the source so dispatch.run_solo's local import picks it up.
        with patch("agent_driver.drive_agent", _fake_drive_agent):
            result = asyncio.run(dispatch.run_solo(
                coord,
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
