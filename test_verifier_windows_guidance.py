"""Regression tests for verifier Windows command guidance."""
import unittest

from coordinator import Coordinator
from roles import get_role


EXPECTED_PYTHON = r"C:\msys64\mingw64\bin\python.exe"


class TestVerifierWindowsGuidance(unittest.TestCase):

    def assert_windows_guidance(self, prompt):
        self.assertIn(EXPECTED_PYTHON, prompt)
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
