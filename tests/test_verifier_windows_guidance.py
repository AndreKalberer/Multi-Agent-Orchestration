"""Regression tests for verifier Windows command guidance."""
import unittest

from coordinator import Coordinator
from roles import get_role


EXPECTED_PYTHON_HINT = "`py` for Python checks"


class TestVerifierWindowsGuidance(unittest.TestCase):

    def assert_windows_guidance(self, prompt):
        # Either the verifier role prompt (long form) or the
        # build_verifier_prompt summary (short form) must recommend `py`.
        self.assertTrue(
            EXPECTED_PYTHON_HINT in prompt or 'py for Python' in prompt,
            'no `py` recommendation in prompt',
        )
        self.assertNotIn(r'C:\msys64', prompt)
        self.assertNotIn("\b", prompt)
        self.assertIn("git diff --check", prompt)
        self.assertIn("PowerShell-native commands", prompt)
        self.assertIn("Do not run literal", prompt)
        self.assertIn("bash -lc", prompt)

    def test_verifier_role_prompt_has_windows_guidance(self):
        prompt = get_role("verifier")["system_prompt"]

        self.assert_windows_guidance(prompt)
        self.assertIn("Do not run literal `bash -lc`", prompt)

    def test_dynamic_verifier_prompt_has_windows_guidance(self):
        prompt = Coordinator.build_verifier_prompt(
            "Add the feature",
            "TASK_COMPLETE: implemented and verified",
        )

        self.assert_windows_guidance(prompt)
        self.assertIn("Do not run literal bash -lc", prompt)


if __name__ == "__main__":
    unittest.main()
