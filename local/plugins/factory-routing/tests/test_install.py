from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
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

    def test_hook_supplies_context_and_delegates_to_the_regular_agent(self):
        raw = subprocess.check_output([ROOT / "model-routing/hooks/workstream-routing.sh"],
                                      input=b'{"prompt":"Use the normal route"}', timeout=5)
        hook = json.loads(raw)["hookSpecificOutput"]
        self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
        self.assertIn("call the Task tool directly", hook["additionalContext"])
        self.assertIn("explicit operator consent", hook["additionalContext"])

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
