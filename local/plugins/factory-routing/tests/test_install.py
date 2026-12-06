import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("factory_routing", ROOT / "install.py")
routing = module_from_spec(spec)
spec.loader.exec_module(routing)

import selector_install


class RoutingTests(unittest.TestCase):
    def test_selector_replaces_only_its_managed_link_and_is_idempotent(self):
        with TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            releases = home / "releases"
            selector = selector_install
            link = home / "Applications" / selector.APP
            old = releases / "old" / selector.APP
            new = releases / "new" / selector.APP
            old.mkdir(parents=True)
            new.mkdir(parents=True)
            selector.publish(link, old)
            self.assertEqual(selector.previous_target(link, releases), old)
            selector.publish(link, new)
            inode = link.lstat().st_ino
            selector.publish(link, new)
            self.assertEqual(link.lstat().st_ino, inode)
            self.assertEqual(selector.previous_target(link, releases), new)
            self.assertTrue(old.is_dir())
            link.unlink()
            link.mkdir()
            with self.assertRaisesRegex(ValueError, "Move the existing"):
                selector.previous_target(link, releases)

    def test_factory_doctor_checks_both_the_cache_and_the_signed_app(self):
        with TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            plugin = home / ".factory/plugins"
            settings = plugin.parent / "settings.json"
            settings.parent.mkdir()
            settings.write_text(json.dumps({"customModels": []}))
            revision = "a" * 40
            args = ["install.py", "--doctor", "--revision", revision, "--source-repo", directory]
            selector = selector_install
            store = home / ".local/share/factory-routing"
            cache_hash = hashlib.sha256(json.dumps({}, sort_keys=True).encode()).hexdigest()
            release = store / "releases" / f"{revision}-{cache_hash}"
            app = release / selector.APP
            app.mkdir(parents=True)
            selector.publish(home / "Applications" / selector.APP, app)
            with patch.object(sys, "argv", args), patch.object(Path, "home", return_value=home), \
                 patch.object(routing, "verify_release"), patch.object(routing, "host_models", return_value={}), \
                 patch.object(routing, "payload", return_value={}), patch.object(routing, "verify") as verify_plugin, \
                 patch.object(routing, "verify_selector") as verify_app:
                routing.main()
                verify_plugin.assert_called_once()
                self.assertEqual(verify_plugin.call_args.args[1:], (plugin, release / routing.MARKET, {}))
                verify_app.assert_called_once_with(app, revision)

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

    def test_bootstrap_renders_factory_and_core_from_the_published_commit(self):
        workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        primary = workspace / "skills"
        primary.mkdir()
        (primary / "global").mkdir()
        (primary / "global/README.md").write_text("Fixture source\n")
        source = ROOT.parents[2]
        shutil.copy2(source / "bootstrap.sh", primary)
        plugin = primary / "local/plugins/factory-routing"
        core = primary / "local/tools/product-routing"
        shutil.copytree(ROOT, plugin)
        shutil.copytree(source / "local/tools/product-routing", core)
        roles = core / "definitions/roles.json"
        recorded = hashlib.sha256(roles.read_bytes()).hexdigest()
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=primary, env=env, text=True).strip()

        git("init", "-q", "--template=")
        git("remote", "add", "origin", "https://github.com/KleinPerkins/skills.git")
        git("add", "bootstrap.sh", "global", "local")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Factory release fixture")
        revision = git("rev-parse", "HEAD")
        roles.write_text("{}")

        # The real bootstrap and installer wrapper run up to the registration boundary.
        # Intercept Python to exercise the archived renderer with synthetic model aliases.
        probe = workspace / "render.py"
        probe.write_text('''import hashlib
import importlib.util
import json
from pathlib import Path
import sys
assert sys.argv[1:3] == ["-I", "-B"]
installer = Path(sys.argv[3])
assert sys.argv[4:6] == ["--apply", "--revision"]
spec = importlib.util.spec_from_file_location("archived_installer", installer)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
assert sys.argv[7] == "--source-repo"
module.verify_release(installer.parent, Path(sys.argv[8]), sys.argv[6])
alias = "custom:fixture-model"
files = module.payload(installer.parent, dict.fromkeys(module.LOCAL, alias))
print(json.dumps(dict(revision=sys.argv[6],
    roles_sha256=hashlib.sha256(files["model-routing/product-routing/definitions/roles.json"]).hexdigest(),
    local_model=alias in files["model-routing/droids/routing-local-review.md"].decode())))
''')
        shim_dir = workspace / "bin"
        shim_dir.mkdir()
        shim = shim_dir / "python3"
        shim.write_text('#!/bin/bash\nexec "$FACTORY_TEST_PYTHON" -I -B "$FACTORY_TEST_PROBE" "$@"\n')
        shim.chmod(0o700)
        env.update(PATH=str(shim_dir) + os.pathsep + env.get("PATH", ""),
                   FACTORY_TEST_PYTHON=sys.executable, FACTORY_TEST_PROBE=str(probe))
        install = ["bash", "bootstrap.sh", "--install-factory-routing", revision]
        refused = subprocess.run(install, cwd=primary, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("published Skills main revision", refused.stdout + refused.stderr)
        git("update-ref", "refs/remotes/origin/main", revision)
        expected = dict(revision=revision, roles_sha256=recorded, local_model=True)
        result = subprocess.check_output(install, cwd=primary, env=env, text=True, timeout=10)
        self.assertEqual(json.loads(result), expected)

        linked = workspace / "linked Skills checkout"
        git("worktree", "add", "--quiet", "--detach", str(linked), revision)
        self.assertEqual(git("-C", str(linked), "rev-parse", "--show-toplevel"), str(linked))
        self.assertEqual(git("-C", str(linked), "worktree", "list", "--porcelain").splitlines()[0],
                         f"worktree {primary}")
        result = subprocess.check_output(install, cwd=linked, env=env, text=True, timeout=10)
        self.assertEqual(json.loads(result), expected)

        for item, message in (("global", "durable primary worktree unavailable"),
                              (".git", "unable to resolve the durable primary worktree")):
            with self.subTest(missing_primary_item=item):
                original, displaced = primary / item, workspace / "displaced"
                original.rename(displaced)
                try:
                    result = subprocess.run(install, cwd=linked, env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(result.stdout, "")
                finally:
                    displaced.rename(original)
        direct = [sys.executable, "-I", "-B", str(plugin / "install.py"), "--apply",
                  "--revision", revision, "--source-repo", str(primary)]
        refused = subprocess.run(direct, cwd=primary, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("export differs from the selected revision", refused.stderr)
        direct[direct.index("--revision") + 1] = "0" * 40
        refused = subprocess.run(direct, cwd=primary, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("selected published Skills main revision", refused.stderr)
        git("remote", "set-url", "origin", "https://example.invalid/fixture/skills.git")
        refused = subprocess.run(install, cwd=primary, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("requires the public Skills checkout", refused.stdout + refused.stderr)
        direct[direct.index("--revision") + 1] = revision
        refused = subprocess.run(direct, cwd=primary, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("requires the public Skills checkout", refused.stderr)

    def test_configured_flash_is_checked_before_marketplace_writes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / ".factory/settings.json"
            settings.parent.mkdir()
            model = dict(displayName="DeepSeek V4.1 Flash", model="deepseek-flash",
                         baseUrl="https://api.deepseek.com/anthropic", provider="anthropic")
            settings.write_text(json.dumps(dict(customModels=[model])))
            args = ["install.py", "--apply", "--revision", "a" * 40, "--source-repo", directory]
            with patch.object(sys, "argv", args), patch.object(Path, "home", return_value=root), \
                    patch.object(routing, "verify_release"), patch.object(routing, "host_models") as host:
                with self.assertRaises(SystemExit) as error:
                    routing.main()
                self.assertEqual(error.exception.code, 1)
                host.assert_not_called()
                self.assertFalse((root / ".local/share/factory-routing").exists())
            model["extraArgs"] = {"thinking": {"type": "enabled"}}
            settings.write_text(json.dumps(dict(customModels=[model])))
            routing.factory_models.check_configured_flash(settings)
            files = routing.payload(ROOT, {})
            droid = files["model-routing/droids/deepseek-classifier.md"]
            self.assertIn(b'model: "custom:DeepSeek-V4.1-Flash-0"\n', droid)
            model["displayName"] = "Separate Flash model"
            model.pop("extraArgs")
            settings.write_text(json.dumps(dict(customModels=[model])))
            routing.factory_models.check_configured_flash(settings)

    def test_refuses_a_remote_endpoint_with_a_local_model_label(self):
        label = routing.LOCAL["routing-local-simple-code"]
        row = {"displayName": label, "model": "qwen/qwen3-coder-30b",
               "provider": "generic-chat-completion-api", "baseUrl": "https://provider.invalid:1242/v1"}
        self.assertFalse(routing.configured_local_model([row], label))
        self.assertFalse(any("routing-cloud-code" in name for name in routing.payload(ROOT, {})))

    def run_hook(self, prompt, event="UserPromptSubmit"):
        hook = ROOT / "model-routing/hooks/routing-context.py"
        return json.loads(subprocess.check_output(
            [sys.executable, "-I", "-B", hook],
            input=json.dumps({"hook_event_name": event, "prompt": prompt}).encode(), timeout=5,
        ))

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
