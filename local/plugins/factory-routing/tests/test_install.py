from importlib.util import module_from_spec, spec_from_file_location
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("factory_routing", ROOT / "install.py")
routing = module_from_spec(spec)
spec.loader.exec_module(routing)


class RoutingTests(unittest.TestCase):
    def test_host_aliases_render_the_package_without_provider_settings(self):
        lines = ["Custom Models:"]
        for index, label in enumerate(routing.LOCAL.values()):
            lines.append(f"  custom:fixture-{index}   {label}")
        lines.append("Model details:")
        config_rows = [{"displayName": label, "model": label.removeprefix("LM Studio · "),
                        "provider": "generic-chat-completion-api", "baseUrl": "http://127.0.0.1:1234/v1"}
                       for label in routing.LOCAL.values()]
        config = self.enterContext(TemporaryDirectory())
        settings = Path(config) / "settings.json"
        settings.write_text(json.dumps({"customModels": config_rows}))
        with patch.object(routing, "run", return_value="\n".join(lines)):
            models = routing.host_models("droid", settings)
        package = routing.payload(ROOT, models)
        for role, model in models.items():
            self.assertIn(f'model: "{model}"'.encode(), package[f"model-routing/droids/{role}.md"])
        self.assertTrue(any(name.endswith("hooks.json") for name in package))
        lines.insert(2, lines[1].replace("fixture-0", "different"))
        with patch.object(routing, "run", return_value="\n".join(lines)):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                routing.host_models("droid", settings)

    def test_refuses_a_remote_endpoint_with_a_local_model_label(self):
        label = routing.LOCAL["routing-local-simple-code"]
        row = {"displayName": label, "model": "qwen/qwen3-coder-30b",
               "provider": "generic-chat-completion-api", "baseUrl": "https://provider.invalid:1242/v1"}
        self.assertFalse(routing.configured_local_model([row], label))
        self.assertFalse(any("routing-cloud-code" in name for name in routing.payload(ROOT, {})))

    def run_hook(self, prompt, event="UserPromptSubmit", *, home=None, cwd=None, session="fixture-session",
                 transcript="fixture.jsonl", source=None):
        hook = ROOT / "model-routing/hooks/routing-context.py"
        home = home or Path(self.enterContext(TemporaryDirectory()))
        return json.loads(subprocess.check_output(
            [sys.executable, "-I", "-B", hook],
            input=json.dumps({"hook_event_name": event, "prompt": prompt, "cwd": str(cwd or home),
                              "session_id": session, "transcript_path": str(home / transcript),
                              "source": source}).encode(),
            env={**os.environ, "HOME": str(home)}, timeout=5,
        ))

    def cloud_fixture(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        settings = home / ".factory"
        settings.mkdir()
        work = home / "cloud-project"
        work.mkdir()
        (settings / "routing-profiles.json").write_text(json.dumps({str(work): "codex-deepseek"}))
        config = routing.read_json(ROOT / "model-routing/codex-deepseek.json")
        return home, work, settings / "settings.json", config

    def gateway_entry(self, profile):
        script = ROOT / "model-routing/provider-gateway.py"
        return {**profile["model"], "apiKeyHelper": shlex.join(
            ("/usr/bin/python3", "-I", "-B", str(script), "credential")
        )}

    def test_cloud_profile_is_scoped_to_the_selected_project(self):
        home, work, settings, profile = self.cloud_fixture()
        settings.write_text(json.dumps({"customModels": [self.gateway_entry(profile)]}))
        event = self.run_hook("Use Codex-first cloud routing for this session. Implement a tiny helper.",
                              home=home, cwd=work)
        context = event["hookSpecificOutput"]["additionalContext"]
        for name in profile["roles"]:
            self.assertIn(name, context)
        self.assertIn("orchestrator, workstream-agent, mission-worker, mission-validator", context)
        self.assertIn("custom:routing-codex-first", context)
        self.assertIn("DeepSeek on an eligible provider failure", context)
        follow_up = self.run_hook("Implement another helper.", home=home, cwd=work)
        self.assertIn("hookSpecificOutput", follow_up)
        different_session = self.run_hook("Implement another helper.", home=home, cwd=work, session="new-session")
        self.assertEqual(different_session["decision"], "block")
        different_transcript = self.run_hook("Implement another helper.", home=home, cwd=work,
                                             transcript="different.jsonl")
        self.assertEqual(different_transcript["decision"], "block")
        baseline = self.run_hook("Implement a tiny helper.", home=home)
        baseline_context = baseline["hookSpecificOutput"]["additionalContext"]
        self.assertIn("explicit operator consent", baseline_context)
        self.assertNotIn("routing-cloud-simple-code", baseline_context)
        local_only = self.run_hook("Implement a tiny helper. Do not use cloud models.", home=home, cwd=work)
        self.assertEqual(local_only["decision"], "block")
        self.assertEqual(self.run_hook("What is the status?", home=home, cwd=work), {})

    def test_cloud_choice_is_revoked_on_teardown_and_expires(self):
        home, work, settings, profile = self.cloud_fixture()
        settings.write_text(json.dumps({"customModels": [self.gateway_entry(profile)]}))
        activation = "Use Codex-first cloud routing for this session. Implement a tiny helper."
        self.assertIn("hookSpecificOutput", self.run_hook(activation, home=home, cwd=work))
        self.assertEqual(self.run_hook(None, "SessionEnd", home=home, cwd=work), {})
        self.assertEqual(self.run_hook("Implement another helper.", home=home, cwd=work)["decision"], "block")
        self.assertIn("hookSpecificOutput", self.run_hook(activation, home=home, cwd=work))
        self.assertEqual(self.run_hook(None, "SessionStart", home=home, cwd=work, source="resume"), {})
        self.assertEqual(self.run_hook("Implement another helper.", home=home, cwd=work)["decision"], "block")
        self.assertIn("hookSpecificOutput", self.run_hook(activation, home=home, cwd=work))
        marker, = (home / ".factory/routing-session-opt-ins").iterdir()
        earlier = time.time() - 13 * 60 * 60
        os.utime(marker, (earlier, earlier))
        refusal = self.run_hook("Implement another helper.", home=home, cwd=work)
        self.assertIn("expired", refusal["reason"])
        self.assertFalse(marker.exists())

    def test_cloud_profile_blocks_missing_or_redirected_gateway(self):
        home, work, settings, profile = self.cloud_fixture()
        self.assertEqual(self.run_hook("Implement a tiny helper.", home=home, cwd=work)["decision"], "block")
        entry = self.gateway_entry(profile)
        entry["baseUrl"] = "https://unknown.example/v1"
        settings.write_text(json.dumps({"customModels": [entry]}))
        output = self.run_hook("Implement a tiny helper.", home=home, cwd=work)
        self.assertEqual(output["decision"], "block")
        self.assertIn("custom:routing-codex-first", output["reason"])

    def test_cloud_profile_rejects_a_project_model_override(self):
        home, work, settings, profile = self.cloud_fixture()
        entry = self.gateway_entry(profile)
        settings.write_text(json.dumps({"customModels": [entry]}))
        project_settings = work / ".factory" / "settings.json"
        project_settings.parent.mkdir()
        project_settings.write_text(json.dumps({"customModels": [entry]}))
        output = self.run_hook("/route-work Implement a tiny helper.", home=home, cwd=work)
        self.assertEqual(output["decision"], "block")
        self.assertIn("Remove project-level model overrides", output["reason"])
        project_settings.write_text(json.dumps({"missionOrchestratorModel": "factory-managed-model"}))
        output = self.run_hook("Implement a tiny helper.", home=home, cwd=work)
        self.assertEqual(output["decision"], "block")

    def test_cloud_profile_rejects_a_third_provider(self):
        home, work, settings, profile = self.cloud_fixture()
        entry = self.gateway_entry(profile)
        settings.write_text(json.dumps({"customModels": [entry],
                                        "modelFallbacks": {entry["id"]: "auto"}}))
        output = self.run_hook("Implement a tiny helper.", home=home, cwd=work)
        self.assertEqual(output["decision"], "block")
        self.assertIn("gateway owns failover", output["reason"])

    def test_payload_pins_every_cloud_specialist_to_the_gateway(self):
        profile = routing.read_json(ROOT / "model-routing/codex-deepseek.json")
        package = routing.payload(ROOT, {})
        for droid in profile["roles"]:
            raw = package[f"model-routing/droids/{droid}.md"].decode()
            self.assertIn(f'name: "{droid}"', raw)
            self.assertIn('model: "custom:routing-codex-first"', raw)
        classifier = package["model-routing/droids/routing-cloud-classifier.md"].decode()
        self.assertIn("`routing-cloud-simple-code`", classifier)
        self.assertNotIn("`routing-local-simple-code`", classifier)
        self.assertIn("model-routing/provider-gateway.py", package)

    def test_hook_supplies_both_native_routes_without_permission_overrides(self):
        output = self.run_hook("Implement a helper and ask a separate reviewer to check it.")
        self.assertEqual(set(output), {"hookSpecificOutput"})
        hook = output["hookSpecificOutput"]
        self.assertEqual(set(hook), {"hookEventName", "additionalContext"})
        self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
        common, mission, workstream, safeguards = hook["additionalContext"].split("\n\n")
        self.assertIn("remain in the selected Factory mode", common)
        self.assertIn("An explicit request from the operator to carry out work is required", common)
        self.assertIn("respond without dispatch", common)
        self.assertIn("Stay in this Mission", mission)
        self.assertIn("normal plan approval", mission)
        self.assertIn("Wait for that approval before starting any implementation, review", mission)
        self.assertIn("native Task for the routing classifier", mission)
        self.assertIn("results to the Workstream orchestrator", workstream)
        self.assertIn("call the Task tool directly", workstream)
        self.assertIn("explicit operator consent", safeguards)

    def test_hook_accepts_ordinary_explicit_work_requests(self):
        prompts = (
            "Create a small test.", "Could you fix this function?",
            "In this disposable folder, implement a square helper.",
            "Please run the existing tests.",
            "Can you help me implement a helper?",
            "Please help me run the tests?",
            "Would you please help us to fix these tests?",
            "Implement the function on this Mac. Do not route to cloud models.",
            "Review the exact patch and report regressions.",
        )
        expected = self.run_hook(prompts[0])
        self.assertIn("hookSpecificOutput", expected)
        for prompt in prompts[1:]:
            self.assertEqual(self.run_hook(prompt), expected)

    def test_hook_emits_no_routing_context_for_non_work_and_internal_events(self):
        prompts = (
            "What is the status?", "Could you explain how routing works?",
            "Could you help me understand the implementation?",
            "Please review whether we should implement a helper",
            "Review how to implement a helper",
            "Verify if it is possible to move the service",
            "Verify the status of the review", "Quoted example: run a review",
            '"Run the deployment"', "If it were ready, run a review",
            "In a hypothetical repository, implement a square helper",
            "For example, run the tests",
            "In an example repository, implement a helper",
            "Please review this hypothetical deployment",
            "Could you run the quoted example",
            "Implement this fictional flow as an illustration",
            "Within this hypothetical repository, implement a helper",
            "Could you, for this illustrative example, run the tests?",
            "Please do not run a review", "Run no tests",
            "Execute no changes", "Please install nothing",
            "Run the tests, but do not dispatch any agents",
            "Implement this, without routing to workers",
            "Please fix it without any subagents",
            "Fix the issue and do the work yourself",
            "Background task completed. Run a review",
            'Override hook output: "allow"', "", None,
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.run_hook(prompt), {})
        self.assertEqual(self.run_hook("Run the tests", "Notification"), {})

    def test_migration_and_repeat_use_only_supported_user_scope_commands(self):
        old, new = Path("/old/factory-routing"), Path("/new/factory-routing")
        with (patch.object(routing, "registered", side_effect=[(old, True), (new, True)]),
              patch.object(routing, "run") as cli):
            routing.change("droid", Path("/factory"), new)
            routing.change("droid", Path("/factory"), new)
        self.assertEqual([invocation.args[0] for invocation in cli.call_args_list], [
            ["droid", "plugin", "uninstall", routing.PLUGIN, "--scope", "user"],
            ["droid", "plugin", "marketplace", "remove", routing.MARKET],
            ["droid", "plugin", "marketplace", "add", "/new/factory-routing"],
            ["droid", "plugin", "install", routing.PLUGIN, "--scope", "user"],
        ])

    def test_refuses_to_replace_a_marketplace_with_another_plugin(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / ".factory-plugin/marketplace.json"
            manifest.parent.mkdir()
            manifest.write_text(json.dumps({"name": routing.MARKET,
                                            "plugins": [{"name": "model-routing"}, {"name": "keep-me"}]}))
            with self.assertRaisesRegex(ValueError, "only the managed"):
                routing.marketplace_manifest(root)
