import io
import unittest
from unittest.mock import patch

from agent import AgentMessage
from coordinator import Coordinator, CoordinatorConfig


class DummyAgent:
    agent_id = "agent_render"
    role = "solo_coder"
    depth = 1


class TestCoordinatorConsoleRendering(unittest.TestCase):
    def test_render_message_is_safe_on_strict_cp1252_stdout(self):
        coord = Coordinator(CoordinatorConfig())
        buffer = io.BytesIO()
        stdout = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")

        messages = [
            AgentMessage("text", "agent text with unicode ✓ → Δ"),
            AgentMessage(
                "tool_use", "",
                {"name": "Edit", "input": {"file_path": "x" * 100}},
            ),
            AgentMessage("spawn_request", "", {"role": "coder", "task": "do it"}),
            AgentMessage("spawn_batch", "", {"requests": [{"role": "coder"}]}),
            AgentMessage("complete", "done"),
            AgentMessage("escalate", "", {"reason": "needs review"}),
            AgentMessage("dispatch_team", ""),
            AgentMessage("complexity", "", {"score": 7}),
            AgentMessage("error", "failed ✗"),
        ]

        with patch("sys.stdout", stdout):
            for message in messages:
                coord._render_message(DummyAgent(), message)
            stdout.flush()

        rendered = buffer.getvalue().decode("cp1252")
        self.assertIn("[OK] COMPLETE", rendered)
        self.assertIn("SPAWN-> coder", rendered)
        self.assertIn("SPAWN_BATCH->", rendered)
        self.assertIn("DISPATCH -> TEAM", rendered)
        self.assertIn("TOOL Edit", rendered)
        self.assertIn("WARN ESCALATE", rendered)
        self.assertIn("DELTA complexity=7", rendered)
        self.assertIn("ERROR ERROR", rendered)
        self.assertIn("\\u2713", rendered)


if __name__ == "__main__":
    unittest.main()
