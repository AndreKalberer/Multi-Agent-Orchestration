"""Tests for _extract_json_after and _parse_protocol_text in agent.py."""
import unittest
from agent import _extract_json_after, _parse_protocol_text, AgentMessage


class TestExtractJsonAfter(unittest.TestCase):

    def test_plain_marker_with_json_object(self):
        result = _extract_json_after('MARKER: {"a": 1}', "MARKER:", "{")
        self.assertEqual(result, {"a": 1})

    def test_marker_not_present_returns_none(self):
        result = _extract_json_after('no marker here {"a": 1}', "MARKER:", "{")
        self.assertIsNone(result)

    def test_json_inside_code_fence_after_marker(self):
        text = 'MARKER:\n```json\n{"b": 2}\n```'
        result = _extract_json_after(text, "MARKER:", "{")
        self.assertEqual(result, {"b": 2})

    def test_multiline_json_after_marker(self):
        text = 'MARKER:\n{\n  "x": 10,\n  "y": 20\n}'
        result = _extract_json_after(text, "MARKER:", "{")
        self.assertEqual(result, {"x": 10, "y": 20})

    def test_preamble_before_marker_is_tolerated(self):
        text = 'Some preamble text\nand more text\nMARKER: {"key": "val"}'
        result = _extract_json_after(text, "MARKER:", "{")
        self.assertEqual(result, {"key": "val"})

    def test_trailing_text_after_json_is_tolerated(self):
        text = 'MARKER: {"z": 3} some trailing text that should be ignored'
        result = _extract_json_after(text, "MARKER:", "{")
        self.assertEqual(result, {"z": 3})

    def test_json_array_opener(self):
        text = 'MARKER: [1, 2, 3]'
        result = _extract_json_after(text, "MARKER:", "[")
        self.assertEqual(result, [1, 2, 3])

    def test_malformed_json_returns_none(self):
        result = _extract_json_after('MARKER: {bad json!!}', "MARKER:", "{")
        self.assertIsNone(result)


class TestParseProtocolText(unittest.TestCase):
    """Verify that _parse_protocol_text yields the correct AgentMessage kind
    for every protocol marker and falls back to 'text' for unrecognised input.
    Both _handle_event (Claude) and _handle_codex_event call this helper, so
    these cases cover both code paths."""

    # --- text fallback ---

    def test_plain_text_returns_text_kind(self):
        msg = _parse_protocol_text("hello world")
        self.assertEqual(msg.kind, "text")
        self.assertEqual(msg.content, "hello world")

    # --- TASK_COMPLETE ---

    def test_task_complete(self):
        text = "TASK_COMPLETE: all done here"
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "complete")
        self.assertEqual(msg.content, "all done here")

    def test_task_complete_with_preamble(self):
        text = "I finished the work.\nTASK_COMPLETE: success"
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "complete")
        self.assertEqual(msg.content, "success")

    # --- FAST_PATH ---

    def test_fast_path(self):
        text = "FAST_PATH: the answer is 42"
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "dispatch_fast_path")
        self.assertEqual(msg.content, "the answer is 42")

    # --- SPAWN_REQUEST ---

    def test_spawn_request(self):
        text = 'SPAWN_REQUEST: {"role": "coder", "prompt": "write tests"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "spawn_request")
        self.assertEqual(msg.data, {"role": "coder", "prompt": "write tests"})

    def test_spawn_request_code_fence(self):
        text = 'SPAWN_REQUEST:\n```json\n{"role": "researcher", "prompt": "find stuff"}\n```'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "spawn_request")
        self.assertEqual(msg.data["role"], "researcher")

    # --- SPAWN_BATCH ---

    def test_spawn_batch_list(self):
        text = 'SPAWN_BATCH: [{"role": "coder"}, {"role": "writer"}]'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "spawn_batch")
        self.assertEqual(msg.data["requests"], [{"role": "coder"}, {"role": "writer"}])

    def test_spawn_batch_multiline_json(self):
        text = 'SPAWN_BATCH:\n[\n  {"role": "coder"},\n  {"role": "writer"}\n]'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "spawn_batch")
        self.assertEqual(len(msg.data["requests"]), 2)

    def test_spawn_batch_dict_yields_protocol_error(self):
        # _extract_json_after uses opener="[" so a dict body doesn't match
        # SPAWN_BATCH's array-shape contract. The marker is present though,
        # so the parser surfaces this as protocol_error rather than silently
        # falling through to text — otherwise the agent's attempted spawn
        # would just vanish.
        text = 'SPAWN_BATCH: {"role": "coder"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "protocol_error")
        self.assertEqual(msg.data["marker"], "SPAWN_BATCH:")

    def test_spawn_batch_wins_over_spawn_request(self):
        # SPAWN_BATCH is checked first; if both markers appear, SPAWN_BATCH wins.
        text = 'SPAWN_BATCH: [{"role": "a"}]\nSPAWN_REQUEST: {"role": "b"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "spawn_batch")

    # --- ESCALATE ---

    def test_escalate(self):
        text = 'ESCALATE: {"reason": "too complex"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "escalate")
        self.assertEqual(msg.data, {"reason": "too complex"})

    # --- dispatcher SOLO / TEAM ---

    def test_dispatch_solo(self):
        text = 'SOLO: {"role": "coder", "prompt": "build it"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "dispatch_solo")
        self.assertEqual(msg.data["role"], "coder")

    def test_dispatch_team(self):
        text = 'TEAM: {"lead": "architect", "available_specialists": ["coder"]}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "dispatch_team")
        self.assertEqual(msg.data["lead"], "architect")

    # --- monitor ---

    def test_monitor_hard_stop(self):
        text = 'HARD_STOP: {"reason": "budget exceeded"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "monitor_hard_stop")
        self.assertEqual(msg.data["reason"], "budget exceeded")

    def test_monitor_advisory(self):
        text = 'ADVISORY: {"note": "agent seems slow"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "monitor_advisory")
        self.assertEqual(msg.data["note"], "agent seems slow")

    def test_monitor_healthy(self):
        text = "HEALTHY: all systems nominal"
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "monitor_healthy")
        self.assertEqual(msg.content, "all systems nominal")

    # --- COMPLEXITY_UPDATE ---

    def test_complexity_update(self):
        text = 'COMPLEXITY_UPDATE: {"score": 9, "reason": "many unknowns"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "complexity")
        self.assertEqual(msg.data["score"], 9)

    # --- VERIFY_PASS / VERIFY_FAIL ---

    def test_verify_pass(self):
        text = 'VERIFY_PASS: {"summary": "all tests pass"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "verify_pass")
        self.assertEqual(msg.data["summary"], "all tests pass")

    def test_verify_fail(self):
        text = 'VERIFY_FAIL: {"summary": "test_foo failed"}'
        msg = _parse_protocol_text(text)
        self.assertEqual(msg.kind, "verify_fail")
        self.assertEqual(msg.data["summary"], "test_foo failed")

    # --- AgentMessage type returned ---

    def test_returns_agent_message_instance(self):
        msg = _parse_protocol_text("plain text")
        self.assertIsInstance(msg, AgentMessage)


if __name__ == "__main__":
    unittest.main()
