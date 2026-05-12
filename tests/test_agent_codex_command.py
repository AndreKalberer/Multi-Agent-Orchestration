import unittest
from pathlib import Path

from agent import Agent


class TestAgentCodexCommand(unittest.TestCase):
    def test_codex_no_tool_role_uses_read_only_sandbox(self):
        agent = Agent(
            agent_id="agent_codex_ro",
            task_id="task_codex",
            role="codex_smoke",
            depth=0,
            prompt="say hello",
            workdir=Path("."),
        )

        cmd = agent._build_codex_command()

        self.assertIn("--sandbox", cmd)
        self.assertIn("read-only", cmd)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", cmd)

    def test_codex_tool_role_uses_explicit_bypass(self):
        agent = Agent(
            agent_id="agent_codex_write",
            task_id="task_codex",
            role="codex_writer",
            depth=0,
            prompt="write a file",
            workdir=Path("."),
            dynamic_roles={
                "codex_writer": {
                    "system_prompt": "You may write files.",
                    "allowed_tools": ["Write"],
                    "can_request_agents": [],
                    "engine": "codex",
                    "model": "sonnet",
                },
            },
        )

        cmd = agent._build_codex_command()

        self.assertIn("--dangerously-bypass-approvals-and-sandbox", cmd)
        self.assertNotIn("read-only", cmd)


if __name__ == "__main__":
    unittest.main()
