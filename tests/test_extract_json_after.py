"""Tests for the _extract_json_after helper in agent.py."""
import unittest
from agent import _extract_json_after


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


if __name__ == "__main__":
    unittest.main()
