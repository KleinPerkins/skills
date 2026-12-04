from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOK = Path(__file__).resolve().parents[1] / "model-routing/hooks/validation-slot.py"


class ValidationSlotTests(unittest.TestCase):
    def run_hook(self, directory, session, role, label, event="PreToolUse"):
        result = subprocess.run(
            [sys.executable, "-I", "-B", HOOK],
            input=json.dumps({
                "hook_event_name": event,
                "tool_name": "Task",
                "tool_input": {"subagent_type": role, "description": label, "prompt": label},
                "session_id": session,
            }),
            env={**os.environ, "TMPDIR": str(directory)},
            capture_output=True, text=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_only_one_native_task_can_start_and_the_other_can_retry(self):
        roles = {
            "first": "scrutiny-feature-reviewer",
            "second": "user-testing-flow-validator",
        }
        with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(2) as executor:
            def call(label, event="PreToolUse"):
                return self.run_hook(directory, "validator", roles[label], label, event)

            results = dict(zip(roles, executor.map(call, roles), strict=True))
            admitted, = (label for label, decision in results.items() if decision == {})
            deferred, = (label for label in roles if label != admitted)
            decision = results[deferred]["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "deny")
            self.assertIn("retry this deferred Task by itself", decision["permissionDecisionReason"])

            # Completion for different inputs cannot release the admitted call.
            call(deferred, "PostToolUse")
            self.assertEqual(call(deferred), results[deferred])

            call(admitted, "PostToolUse")
            self.assertEqual(call(deferred), {})

    def test_other_roles_and_validator_sessions_do_not_take_the_same_slot(self):
        role = "scrutiny-feature-reviewer"
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.run_hook(directory, "a", "routing-local-review", "first"), {})
            self.assertEqual(self.run_hook(directory, "a", role, "first"), {})
            self.assertEqual(self.run_hook(directory, "b", role, "second"), {})
            self.assertEqual(self.run_hook(directory, "a", "worker", "other"), {})


if __name__ == "__main__":
    unittest.main()
