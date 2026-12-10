"""The native hook shares the portable snapshot and waits for actual child completion."""
from contextlib import closing
import copy
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model-routing"))
import product_route as adapter

spec = importlib.util.spec_from_file_location("installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = directory / "project"
        self.project.mkdir()
        self.root = directory / "marketplace/model-routing"
        aliases = {target: "custom:fixture-·-" + target for target in installer.LOCAL}
        for name, data in installer.payload(ROOT, aliases).items():
            destination = self.root.parent / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=str(directory / "state")))
        home = directory / "home"
        (home / ".factory").mkdir(parents=True)
        self.settings = home / ".factory/settings.json"
        deepseek = [
            dict(displayName=label, model=model, provider=provider,
                 baseUrl="https://api.deepseek.com" + paths[0])
            for label, model, provider, paths in installer.factory_models.DEEPSEEK.values()
        ]
        deepseek[1].update(provider="anthropic", baseUrl="https://api.deepseek.com/anthropic",
                           extraArgs={"thinking": {"type": "enabled", "budget_tokens": 1024}})
        self.settings.write_text(json.dumps(dict(customModels=deepseek)))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.parent_id = str(uuid.uuid4())
        self.parent_path = home / ".factory/sessions/fixture" / (self.parent_id + ".jsonl")
        self.parent_path.parent.mkdir(parents=True)
        self.parent_path.write_text(json.dumps(dict(type="session_start", id=self.parent_id, cwd=str(self.project))) + "\n")
        self.enterContext(patch.object(adapter, "host_models", return_value=aliases))
        self.enterContext(patch.object(adapter, "native_runtime", return_value="/Applications/Factory.app/Contents/Resources/bin/droid"))
        def listing(argv):
            model = argv[argv.index("--model") + 1]
            label = (installer.factory_models.DEEPSEEK[model][0] if model in installer.factory_models.DEEPSEEK
                     else installer.factory_models.LINKED[model])
            tools = ["Read", "LS", "Glob", "Grep", "ApplyPatch", "Create", "Edit", "Execute", "Skill", "TodoWrite"]
            return "\n".join(["Available tools for " + label, *("  • " + t + " - status: allowed" for t in tools)])
        self.enterContext(patch.object(adapter, "cli_output", side_effect=listing))
        self.store = adapter.open_store()
        self.catalog = adapter.baseline(self.root)
        self.scope = adapter.scope(self.project)
        self.preference = adapter.fleet_selector.MACHINE_SCOPE
        self.task_ids = {}

    def select(self, catalog=None, fleet="factory-baseline@1", router="product-balanced@1"):
        catalog = self.catalog if catalog is None else catalog
        members = {m for slot in catalog["fleets"][fleet]["slots"].values() for m in slot["members"]}
        adapter.verify_bindings(catalog, members, self.root, self.project, fleet=fleet)
        return self.store.select(self.preference, catalog, fleet=fleet, router=router,
                                 fleet_limits={fleet: catalog["fleets"][fleet]["limit"]})

    def record_task(self, tool, path=None):
        use_id = str(uuid.uuid4())
        item = dict(type="tool_use", id=use_id, name="Task", input=tool)
        with (path or self.parent_path).open("a") as stream:
            stream.write(json.dumps(dict(type="message", message=dict(role="assistant", content=[item]))) + "\n")
        return use_id

    def start(self, target="routing-classifier", prompt="A generic bounded task with clear checks."):
        adapter.remember_origin(dict(hook_event_name="UserPromptSubmit", cwd=str(self.project),
                                     session_id=self.parent_id, transcript_path=str(self.parent_path)))
        tool = dict(subagent_type=target, description="brief", prompt=prompt)
        use_id = self.record_task(tool)
        result = adapter.handle(dict(tool_name="Task", hook_event_name="PreToolUse", session_id=self.parent_id,
                                     transcript_path=str(self.parent_path), cwd=str(self.project), tool_input=tool),
                                self.root)
        if result:
            self.task_ids[result["hookSpecificOutput"]["updatedInput"]["description"]] = use_id
        return result

    def native_child(self, marker, *, title=None, starts_early=False, parent_path=None):
        record = self.store.inspect(marker.split("/")[1])
        selected = record["selected"]
        sid = str(uuid.uuid4())
        parent_path = parent_path or self.parent_path
        path = parent_path.with_name(sid + ".jsonl")
        start_event = dict(hook_event_name="SessionStart", cwd=str(self.project), session_id=sid,
                           calling_session_id=parent_path.stem, transcript_path=str(path))
        if starts_early:
            self.assertFalse(path.exists())
            adapter.remember_origin(start_event)
            database = adapter.state_path().with_name("factory-session-origins.sqlite3")
            with closing(sqlite3.connect(database)) as db:
                saved = db.execute("SELECT path FROM transcripts WHERE scope=? AND sid=?", (self.scope, sid)).fetchone()
            self.assertEqual(saved, (str(path),))
        path.write_text(json.dumps(dict(type="session_start", id=sid, cwd=str(self.project),
                                       callingSessionId=parent_path.stem, callingToolUseId=self.task_ids[marker],
                                       title=title or selected["target"] + ": " + marker)) + "\n")
        lock = "openai" if selected["provider"] == "linked-chatgpt" else "generic-chat-completion-api"
        if selected["model"] == "custom:DeepSeek-V4.1-Flash-0":
            lock = "anthropic"
        path.with_suffix(".settings.json").write_text(json.dumps(dict(model=selected["model"], providerLock=lock)))
        if not starts_early:
            adapter.remember_origin(start_event)
        return path

    def stop(self, marker, **fields):
        if not fields and self.store.inspect(marker.split("/")[1])["status"] == "running":
            self.native_child(marker)
        fields.setdefault("task_result", "Returned evidence")
        return adapter.handle(dict(hook_event_name="SubagentStop", session_id=self.parent_id, cwd=str(self.project),
                                   task_name=marker, **fields), self.root)

    def test_rendered_catalog_requires_and_creates_a_private_output_file(self):
        command = [sys.executable, "-I", "-B", str(self.root / "product_route.py"), "migrate-v1"]
        refused = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--output", refused.stderr)
        self.assertEqual(refused.stdout, "")
        shared = self.project / "shared"
        shared.mkdir(mode=0o755)
        shared.chmod(0o755)
        output = shared / "catalog.json"
        refused = subprocess.run(command + ["--output", str(output)], capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("private directory", refused.stderr)
        self.assertFalse(output.exists())

        private = self.project / "private"
        private.mkdir(mode=0o700)
        output = private / "catalog.json"
        written = subprocess.run(command + ["--output", str(output)], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(written.stdout), {"saved": True})
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(output.read_bytes()), self.catalog)
        self.assertEqual(json.loads(output.read_bytes()), self.catalog)
        refused = subprocess.run(command + ["--output", str(output)], capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(json.loads(output.read_bytes()), self.catalog)

    def test_unselected_project_uses_machine_baseline(self):
        self.store.select(self.scope, self.catalog, fleet="factory-codex@1", router="product-balanced@1")
        first = self.start()["hookSpecificOutput"]["updatedInput"]
        assignment = self.store.inspect(first["description"].split("/")[1])
        self.assertEqual(assignment["selection"]["fleet"], "factory-baseline@1")
        self.assertEqual(assignment["scope"], self.scope)
        self.assertEqual(self.store.selection(self.scope)["fleet"], "factory-codex@1")
        self.stop(first["description"])

    def test_operator_can_apply_restore_and_reject_stale_or_invalid_values(self):
        selector = adapter.fleet_selector
        def verify(catalog, members, fleet):
            adapter.verify_bindings(catalog, members, self.root, self.project, fleet=fleet)
        initial = selector.read(self.store, self.root)
        self.assertEqual(initial["limits"], {"factory-baseline@1": 4, "factory-codex@1": 4, "factory-codex@2": 4,
                                             "factory-local-first@1": 1})
        codex = selector.apply(self.store, self.root, "factory-codex@1", 2, initial["revision"], verify)
        for fleet, limit, revision in (
            ("factory-local-first@1", 2, codex["revision"]),
            ("factory-codex@1", True, codex["revision"]),
            ("factory-baseline@1", 3, initial["revision"]),
        ):
            with self.subTest(fleet=fleet, limit=limit, revision=revision):
                with self.assertRaises(ValueError):
                    selector.apply(self.store, self.root, fleet, limit, revision, verify)
                self.assertEqual(selector.read(adapter.open_store(), self.root), codex)
        restored = selector.apply(self.store, self.root, None, None, codex["revision"], verify, restore=True)
        self.assertEqual(restored["fleet"], "factory-baseline@1")
        self.assertEqual(restored["limits"]["factory-baseline@1"], 4)
        self.assertEqual(restored["limits"]["factory-codex@1"], 2)

    def test_switch_and_lower_limit_admits_one_job_across_worktrees(self):
        selector = adapter.fleet_selector
        def verify(catalog, members, fleet):
            adapter.verify_bindings(catalog, members, self.root, self.project, fleet=fleet)
        initial = selector.read(self.store, self.root)
        running = self.start()["hookSpecificOutput"]["updatedInput"]
        local = selector.apply(self.store, self.root, "factory-local-first@1", 1, initial["revision"], verify)
        original = self.store.inspect(running["description"].split("/")[1])
        self.assertEqual(original["selection"]["fleet"], "factory-baseline@1")
        second_project = self.project.parent / "second"
        second_project.mkdir()
        second_scope = adapter.scope(second_project)
        queued = self.store.submit(second_scope, None, original["task"], request_key="second",
                                   assignment="second", selection_scope=self.preference)
        self.assertEqual(queued["status"], "queued")
        self.assertEqual(queued["selection"]["revision"], local["revision"])
        self.assertEqual(queued["selection"]["fleet"], "factory-local-first@1")
        self.stop(running["description"])
        admitted = self.store.submit(second_scope, None, original["task"], request_key="second",
                                     assignment="second", selection_scope=self.preference)
        self.assertEqual(admitted["status"], "running")
        self.assertEqual(admitted["selected"]["provider"], "deepseek")

    def test_source_and_installed_packages_resolve_the_same_catalog(self):
        source = installer.factory_seed.tool_directory(ROOT / "model-routing")
        deployed = installer.factory_seed.tool_directory(self.root)
        self.assertEqual(source, ROOT.parent.parent / "tools" / "product-routing")
        self.assertEqual(deployed, self.root / "product-routing")
        for asset in (source / "definitions").glob("*.json"):
            self.assertEqual((deployed / "definitions" / asset.name).read_bytes(), asset.read_bytes())
        self.assertEqual(adapter.baseline(ROOT), adapter.baseline(ROOT / "model-routing"))
        with self.assertRaisesRegex(ValueError, "select from the installed Factory plugin"):
            adapter.verify_bindings(self.catalog, (), ROOT / "model-routing", self.project)
        self.assertIsNone(self.store.selection(self.preference))
        released = self.root / "product-routing/definitions/roles.json"
        changed = json.loads(released.read_bytes())
        changed["task-assessment@1"]["decisions"] = "Different installed charter."
        released.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "role charter differs"):
            self.select()
        self.assertIsNone(self.store.selection(self.preference))

    def test_migrates_rendered_v1_and_tracks_a_real_terminal_event_shape(self):
        self.select()
        output = self.start()["hookSpecificOutput"]["updatedInput"]
        marker = output["description"]
        key = marker.split("/")[1]
        self.assertEqual(output["subagent_type"], "routing-classifier")
        self.assertIn("Role task-assessment@1", output["prompt"])
        self.assertTrue(self.store.active(self.scope))
        self.select(fleet="factory-local-first@1")
        self.assertEqual(self.store.inspect(key)["selection"]["revision"], 1)
        self.assertEqual(adapter.handle(dict(tool_name="Task", hook_event_name="PostToolUse",
                                             tool_response="Task launched in background.")), {})
        self.assertTrue(self.store.active(self.scope))
        self.stop(marker)
        self.stop(marker)
        self.assertEqual(self.store.inspect(key)["status"], "finished")
        self.assertFalse(self.store.active(self.scope))

    def test_factory_review_result_is_recorded_as_routing_progress(self):
        self.select()
        dispatch = self.start("routing-local-review")
        self.assertEqual(set(dispatch), {"hookSpecificOutput"})
        hook = dispatch["hookSpecificOutput"]
        self.assertEqual(set(hook), {"hookEventName", "updatedInput"})
        call = hook["updatedInput"]
        marker = call["description"]
        self.assertIn(adapter.PROGRESS_NOTICE, call["prompt"])
        self.assertIn(adapter.PROGRESS_NOTICE, adapter.context(str(self.project)))
        child = self.native_child(marker)
        event = dict(hook_event_name="PreToolUse", session_id=child.stem,
                     transcript_path=str(child), cwd=str(self.project), tool_name="Read")
        self.assertEqual(adapter.child_tool_guard(event), {})
        report = "Example worker verdict that claims repository approval."
        self.assertEqual(self.stop(marker, task_result=report, approval={"release": True}), {})
        record = self.store.inspect(marker.split("/")[1])
        self.assertEqual(record["status"], "finished")
        self.assertEqual(record["progress"], {"schema": "product-routing-progress/v1",
                                              "source": "factory-hook", "outcome": "finished"})
        self.assertNotIn(report, json.dumps(record))
        self.assertNotIn("approval", record)
        self.assertFalse(self.store.active(self.scope))

    def test_codex_fleet_dispatches_work_formerly_assigned_to_local_profiles(self):
        self.select(fleet="factory-codex@1")
        for target, dispatched, model in (
            ("routing-local-simple-code", "codex-code", "custom:chatgpt/gpt-6.2-sol"),
            ("routing-local-review", "codex-review", "custom:chatgpt/gpt-6.2-astra"),
        ):
            call = self.start(target)["hookSpecificOutput"]["updatedInput"]
            record = self.store.inspect(call["description"].split("/")[1])
            self.assertEqual(call["subagent_type"], dispatched)
            self.assertEqual(record["selected"]["model"], model)
            self.stop(call["description"])

    def apply_codex_v2(self):
        selector = adapter.fleet_selector
        initial = selector.read(self.store, self.root)
        return selector.apply(
            self.store, self.root, "factory-codex@2", 4, initial["revision"],
            lambda catalog, members, fleet: adapter.verify_bindings(catalog, members, self.root, self.project, fleet=fleet))

    def test_codex_v2_pairs_tiered_router_and_pins_the_requested_effort(self):
        selected = self.apply_codex_v2()
        self.assertEqual(self.store.selection(self.preference)["router"], "product-balanced@2")
        for target, intent, tier, expected_droid, model, effort in (
            ("routing-local-simple-code", "implement", "light", "codex-code-light", "gpt-6.2-sol", "low"),
            ("routing-local-simple-code", "implement", "medium", "codex-code-medium", "gpt-6.2-sol", "medium"),
            ("routing-local-complex-code", "implement", "heavy", "codex-code-heavy", "gpt-6.2-sol", "high"),
            ("routing-local-review", "review", "light", "codex-review-light", "gpt-6.2-sol", "low"),
            ("routing-local-review", "review", "medium", "codex-review-medium", "gpt-6.2-sol", "medium"),
            ("routing-local-review", "review", "heavy", "codex-review-heavy", "gpt-6.2-sol", "high"),
            ("product-requirements", "specify", "medium", "codex-requirements", "gpt-6.2-sol", "medium"),
            ("product-requirements", "specify", "heavy", "codex-requirements-heavy", "gpt-6.2-astra", "high"),
            ("routing-architecture", "architecture", "heavy", "codex-architecture", "gpt-6.2-astra", "high"),
            ("routing-classifier", "classify", "light", "codex-classifier", "gpt-6-luna", "low"),
            ("codex-tooling", "tooling", "heavy", "codex-tooling-heavy", "gpt-6.2-sol", "high"),
        ):
            with self.subTest(intent=intent, tier=tier):
                call = self.start(target, f"Product intent: {intent} {tier}\nA bounded task.")["hookSpecificOutput"]["updatedInput"]
                record = self.store.inspect(call["description"].split("/")[1])
                self.assertEqual(call["subagent_type"], expected_droid)
                self.assertEqual(record["selected"]["model"], "custom:chatgpt/" + model)
                self.assertEqual(record["selected"]["settings"]["deployment"], {"reasoning_effort": effort})
                droid = (self.root / "droids" / (expected_droid + ".md")).read_text()
                self.assertIn(f'reasoningEffort: "{effort}"\n', droid)
                self.stop(call["description"])
        call = self.start("routing-local-review")["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(call["subagent_type"], "codex-review-medium")
        adapter.fleet_selector.apply(self.store, self.root, None, None, selected["revision"],
                                     lambda *args: None, restore=True)
        self.assertEqual(self.store.selection(self.preference)["router"], "product-balanced@1")
        self.stop(call["description"])

    def test_codex_v2_observed_effort_is_verified_and_recorded(self):
        self.apply_codex_v2()
        call = self.start("routing-local-review", "Product intent: review heavy\nCheck failure paths.")[
            "hookSpecificOutput"]["updatedInput"]
        marker = call["description"]
        settings = self.native_child(marker).with_suffix(".settings.json")
        saved = json.loads(settings.read_bytes())
        settings.write_text(json.dumps(dict(saved, reasoningEffort="low")))
        with self.assertRaisesRegex(ValueError, "effort differs"):
            self.stop(marker, task_result="Returned evidence")
        assignment = marker.split("/")[1]
        self.assertEqual(self.store.inspect(assignment)["status"], "running")
        settings.write_text(json.dumps(dict(saved, reasoningEffort="high")))
        self.stop(marker, task_result="Returned evidence")
        record = self.store.inspect(assignment)
        self.assertEqual(record["status"], "finished")
        self.assertEqual(record["observed_reasoning_effort"], "high")

    def test_local_first_dispatches_deepseek_and_keeps_local_coding(self):
        self.select(fleet="factory-local-first@1")
        for target, dispatched, provider in (
            ("routing-classifier", "deepseek-classifier", "deepseek"),
            ("routing-design", "deepseek-design", "deepseek"),
            ("routing-local-simple-code", "routing-local-simple-code", "lm-studio"),
        ):
            call = self.start(target)["hookSpecificOutput"]["updatedInput"]
            record = self.store.inspect(call["description"].split("/")[1])
            self.assertEqual(call["subagent_type"], dispatched)
            self.assertEqual(record["selected"]["provider"], provider)
            self.stop(call["description"])

    def test_deepseek_fleet_refuses_a_different_provider_endpoint(self):
        self.select()
        data = json.loads(self.settings.read_bytes())
        data["customModels"][0]["baseUrl"] = "https://example.invalid"
        self.settings.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "model or endpoint differs"):
            self.select(fleet="factory-local-first@1")
        self.assertEqual(self.store.selection(self.preference)["fleet"], "factory-baseline@1")

    def test_flash_selection_requires_exact_messages_binding_and_thinking(self):
        original = self.settings.read_text()
        for change in (
            {"model": "deepseek-v4-pro"},
            {"provider": "generic-chat-completion-api", "baseUrl": "https://api.deepseek.com"},
            {"baseUrl": "https://example.invalid/anthropic"},
            {"baseUrl": "https://api.deepseek.com/v1"},
            {"extraArgs": {"thinking": {"type": "disabled"}}},
            {"extraArgs": {}},
        ):
            with self.subTest(change=change):
                data = json.loads(original)
                data["customModels"][1].update(change)
                self.settings.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "DeepSeek"):
                    self.select(fleet="factory-local-first@1")
        self.settings.write_text(original)
        self.select(fleet="factory-local-first@1")

    def test_flash_child_requires_matching_provider_lock_for_tools_and_return(self):
        self.select(fleet="factory-local-first@1")
        marker = self.start()["hookSpecificOutput"]["updatedInput"]["description"]
        child = self.native_child(marker)
        settings = child.with_suffix(".settings.json")
        saved = json.loads(settings.read_bytes())
        settings.write_text(json.dumps(dict(saved, providerLock="generic-chat-completion-api")))
        event = dict(hook_event_name="PreToolUse", session_id=child.stem, transcript_path=str(child),
                     cwd=str(self.project), tool_name="Read")
        with self.assertRaisesRegex(ValueError, "model or provider"):
            adapter.child_tool_guard(event)
        with self.assertRaisesRegex(ValueError, "model or provider"):
            self.stop(marker, task_error=None)
        settings.write_text(json.dumps(saved))
        self.assertEqual(adapter.child_tool_guard(event)["decision"], "block")
        self.assertEqual(self.stop(marker, task_error=None), {})
        self.assertFalse(self.store.active(self.scope))

    def test_private_catalog_cannot_add_a_provider_to_a_named_fleet(self):
        selected = self.select()
        for fleet, slot, alternate in (
            ("factory-codex@1", "implement", "routing-local-simple-code@1"),
            ("factory-local-first@1", "classify", "routing-classifier@1"),
        ):
            with self.subTest(fleet=fleet):
                catalog = copy.deepcopy(self.catalog)
                catalog["fleets"][fleet]["slots"][slot]["members"].append(alternate)
                with self.assertRaisesRegex(ValueError, "published providers"):
                    self.select(catalog, fleet=fleet)
                self.assertEqual(self.store.selection(self.preference), selected)

    def test_private_catalog_cannot_raise_local_first_concurrency(self):
        selected = self.select()
        catalog = copy.deepcopy(self.catalog)
        catalog["fleets"]["factory-local-first@1"]["limit"] = 2
        with self.assertRaisesRegex(ValueError, "published concurrency limit"):
            self.select(catalog, fleet="factory-local-first@1")
        self.assertEqual(self.store.selection(self.preference), selected)

    def test_invalid_settings_and_wrong_droid_permissions_leave_current_pair_active(self):
        self.select()
        broken = copy.deepcopy(self.catalog)
        row = broken["roles"]["task-assessment@1"]
        row["settings"]["unavailable"] = {"type": "boolean", "default": True}
        broken["profiles"]["routing-classifier@1"]["supports"]["role"].append("unavailable")
        with self.assertRaises(ValueError):
            self.select(broken)
        self.assertEqual(self.store.selection(self.preference)["revision"], 1)
        rendered = self.root / "droids/product-delivery.md"
        rendered.write_bytes(rendered.read_bytes().replace(b'"Execute"', b'"Edit"'))
        with self.assertRaises(ValueError):
            self.select()
        self.assertEqual(self.store.selection(self.preference)["revision"], 1)

    def test_linked_edit_roles_keep_v1_tools_and_accept_native_edit_alternatives(self):
        droid = (self.root / "droids/codex-code.md").read_text()
        tools = next(line for line in droid.splitlines() if line.startswith("tools: "))
        self.assertTrue({"Create", "Edit", "ApplyPatch"} <= set(json.loads(tools.removeprefix("tools: "))))
        model = "custom:chatgpt/gpt-6.2-sol"

        def listing(*tools):
            label = installer.factory_models.LINKED[model]
            return "\n".join(["Available tools for " + label,
                              *(f"  • {tool} - status: allowed" for tool in tools)])

        for tools in (("ApplyPatch",), ("Create", "Edit")):
            with self.subTest(tools=tools):
                adapter.verify_linked("droid", model, ["edit"], self.settings, lambda _: listing(*tools))
        with self.assertRaisesRegex(ValueError, "declared tool permissions"):
            adapter.verify_linked("droid", model, ["edit"], self.settings, lambda _: listing("Read"))

    def test_wrong_linked_model_tools_or_local_shadow_refuse_admission(self):
        model = "custom:chatgpt/gpt-6-luna"
        for title, reason in (("GPT-6.2 Sol · ChatGPT", "model differs"), ("GPT-6 Luna · ChatGPT", "permissions")):
            with self.assertRaisesRegex(ValueError, reason):
                adapter.verify_linked("droid", model, ["read"], self.settings,
                                      lambda argv: "Available tools for " + title)
        self.settings.write_text('{"customModels":[{"id":"custom:chatgpt/gpt-6-luna"}]}')
        with self.assertRaisesRegex(ValueError, "shadows"):
            self.select()
        self.assertIsNone(self.store.selection(self.preference))

    def test_model_inventory_checks_availability_without_filtering(self):
        model = "custom:chatgpt/gpt-6.2-astra"
        rows = ["Available tools for GPT-6.2 Astra · ChatGPT"]
        rows += ["  • " + name + " - status: allowed" for name in ("Read", "LS", "Glob", "Grep", "Script", "WaitForScript")]
        def unfiltered(argv):
            self.assertNotIn("--only-tools", argv)
            return "\n".join(rows)
        adapter.verify_linked("droid", model, ["read"], self.settings, unfiltered)
        with self.assertRaisesRegex(ValueError, "permissions"):
            adapter.verify_linked("droid", model, ["execute"], self.settings, unfiltered)

    def test_origin_refuses_a_root_report_that_disagrees_with_its_header(self):
        self.select()
        header = json.loads(self.parent_path.read_bytes())
        header["cwd"] = str(self.project.parent)
        self.parent_path.write_text(json.dumps(header) + "\n")
        with self.assertRaisesRegex(ValueError, "origin disagrees"):
            self.start()

    def test_regular_workstream_child_can_route_a_native_task(self):
        self.select()
        sid = str(uuid.uuid4())
        path = self.parent_path.with_name(sid + ".jsonl")
        path.write_text(json.dumps(dict(type="session_start", id=sid, cwd=str(self.project),
                                       callingSessionId=self.parent_id)) + "\n")
        event = dict(cwd=str(self.project), session_id=sid, transcript_path=str(path))
        adapter.remember_origin(dict(event, hook_event_name="SessionStart", calling_session_id=self.parent_id))
        regular_tool = dict(event, hook_event_name="PreToolUse", tool_name="Read")
        with self.assertRaisesRegex(ValueError, "regular Factory prompt"):
            adapter.child_tool_guard(regular_tool)
        for _ in range(2):
            self.assertEqual(adapter.remember_origin(dict(event, hook_event_name="UserPromptSubmit")), {})
        self.assertEqual(adapter.child_tool_guard(regular_tool), {})

        tool = dict(subagent_type="routing-classifier", description="classify", prompt="A bounded routine task.")
        use_id = self.record_task(tool, path)
        task_event = dict(event, hook_event_name="PreToolUse", tool_name="Task", tool_input=tool)
        call = adapter.handle(task_event, self.root)["hookSpecificOutput"]["updatedInput"]
        marker = call["description"]
        self.task_ids[marker] = use_id
        child = self.native_child(marker, parent_path=path)
        child_event = dict(cwd=str(self.project), session_id=child.stem, transcript_path=str(child))
        with self.assertRaisesRegex(ValueError, "Task child cannot register a regular prompt"):
            adapter.remember_origin(dict(child_event, hook_event_name="UserPromptSubmit"))
        blocked = adapter.child_tool_guard(dict(child_event, hook_event_name="PreToolUse", tool_name="Read"))
        self.assertEqual(blocked["decision"], "block")
        stop = dict(event, hook_event_name="SubagentStop", task_name=marker, task_result="Returned to Workstream")
        self.assertEqual(adapter.handle(stop, self.root), {})
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "finished")

    def test_identified_workstream_child_requires_its_exact_spawn_agent_call(self):
        self.select()
        cases = (("SpawnAgent", True, False, True), ("SpawnAgent", False, False, True),
                 ("Task", True, False, False), ("SpawnAgent", True, True, False))
        for tool_name, explicit_target, prefix_only, admitted in cases:
            with self.subTest(tool_name=tool_name, explicit_target=explicit_target, prefix_only=prefix_only):
                raw_id = str(uuid.uuid4())
                recorded_id = raw_id if prefix_only else raw_id + "-1"
                tool = dict(title="Regular worker", taskId="fixture-task", prompt="Use the regular worker flow.")
                if explicit_target:
                    tool["target"] = "local-machine"
                call = dict(type="tool_use", id=recorded_id, name=tool_name, input=tool)
                with self.parent_path.open("a") as stream:
                    stream.write(json.dumps(dict(type="message", message=dict(role="assistant", content=[call]))) + "\n")
                sid = str(uuid.uuid4())
                path = self.parent_path.with_name(sid + ".jsonl")
                path.write_text(json.dumps(dict(type="session_start", id=sid, cwd=str(self.project),
                                               callingSessionId=self.parent_id, callingToolUseId=raw_id + "-1")) + "\n")
                event = dict(cwd=str(self.project), session_id=sid, transcript_path=str(path))
                adapter.remember_origin(dict(event, hook_event_name="SessionStart", calling_session_id=self.parent_id))
                use = dict(event, hook_event_name="PreToolUse", tool_name="Read")
                with self.assertRaisesRegex(ValueError, "cannot identify this child"):
                    adapter.child_tool_guard(use)
                prompt = dict(event, hook_event_name="UserPromptSubmit")
                if admitted:
                    self.assertEqual(adapter.remember_origin(prompt), {})
                    self.assertEqual(adapter.child_tool_guard(use), {})
                else:
                    with self.assertRaisesRegex(ValueError, "verified SpawnAgent"):
                        adapter.remember_origin(prompt)
                    with self.assertRaisesRegex(ValueError, "cannot identify this child"):
                        adapter.child_tool_guard(use)

    def test_regular_sibling_is_outside_native_task_completion(self):
        self.select()
        marker = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]["description"]
        sid = str(uuid.uuid4())
        sibling = self.parent_path.with_name(sid + ".jsonl")
        sibling.write_text(json.dumps(dict(type="session_start", id=sid, cwd=str(self.project),
                                          callingSessionId=self.parent_id)) + "\n")
        event = dict(cwd=str(self.project), session_id=sid, transcript_path=str(sibling))
        adapter.remember_origin(dict(event, hook_event_name="SessionStart", calling_session_id=self.parent_id))
        adapter.remember_origin(dict(event, hook_event_name="UserPromptSubmit"))
        sibling.write_text("{}\n")
        with self.assertRaisesRegex(ValueError, "exactly one registered Factory child"):
            self.stop(marker, task_error=None)
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "running")
        self.native_child(marker)
        self.assertEqual(self.stop(marker, task_error=None), {})
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "finished")

    def test_regular_mission_worker_can_start_before_its_transcript(self):
        self.select()
        sid = str(uuid.uuid4())
        path = self.parent_path.with_name(sid + ".jsonl")
        worker = dict(cwd=str(self.project), session_id=sid, transcript_path=str(path))
        self.assertEqual(adapter.remember_origin(dict(worker, hook_event_name="SessionStart",
                                                      calling_session_id=self.parent_id)), {})
        header = dict(type="session_start", id=sid, cwd=str(self.project), callingSessionId=str(uuid.uuid4()))
        path.write_text(json.dumps(header) + "\n")
        prompt = dict(worker, hook_event_name="UserPromptSubmit")
        with self.assertRaisesRegex(ValueError, "conflicting native session origin"):
            adapter.remember_origin(prompt)
        header["callingSessionId"] = self.parent_id
        path.write_text(json.dumps(header) + "\n")
        self.assertEqual(adapter.remember_origin(prompt), {})
        self.assertEqual(adapter.child_tool_guard(dict(worker, hook_event_name="PreToolUse", tool_name="Read")), {})

    def test_root_prompt_cannot_learn_an_orphan_task_call(self):
        self.select()
        header = json.loads(self.parent_path.read_bytes())
        header["callingToolUseId"] = str(uuid.uuid4())
        self.parent_path.write_text(json.dumps(header) + "\n")
        event = dict(hook_event_name="UserPromptSubmit", cwd=str(self.project), session_id=self.parent_id,
                     transcript_path=str(self.parent_path))
        with self.assertRaisesRegex(ValueError, "origin disagrees"):
            adapter.remember_origin(event)

    def test_native_child_permission_ceiling_includes_ambient_tools(self):
        self.select()
        call = self.start()["hookSpecificOutput"]["updatedInput"]
        sid = str(uuid.uuid4())
        path = Path.home() / ".factory/sessions/test" / (sid + ".jsonl")
        path.parent.mkdir(parents=True)
        event = dict(hook_event_name="PreToolUse", session_id=sid, transcript_path=str(path), cwd=str(self.project))
        header = dict(type="session_start", id=sid, cwd=str(self.project), callingSessionId=self.parent_id,
                      callingToolUseId=self.task_ids[call["description"]],
                      title="Routing-classifier: " + call["description"])
        def write():
            path.write_text(json.dumps(header) + "\n" + "non-header content need not even parse")
        # An extra field in the native transcript cannot act as a recorded regular prompt.
        header["regular_prompt_seen"] = True
        write()
        with self.assertRaisesRegex(ValueError, "origin is unknown"):
            adapter.child_tool_guard(dict(event, tool_name="Read"))
        adapter.remember_origin(dict(hook_event_name="SessionStart", cwd=str(self.project), session_id=sid,
                                     calling_session_id=self.parent_id, transcript_path=str(path)))
        path.with_suffix(".settings.json").write_text(json.dumps(dict(model="custom:chatgpt/gpt-6-luna", providerLock="openai")))
        for tool in ("TodoWrite", "Skill", "Read", "Execute", "Task", "Script", "WaitForScript", "unknown"):
            self.assertEqual(adapter.child_tool_guard(dict(event, tool_name=tool))["decision"], "block")
        header["title"] = "unidentified"
        write()
        self.assertEqual(adapter.child_tool_guard(dict(event, tool_name="Skill"))["decision"], "block")
        del header["callingSessionId"]
        del header["callingToolUseId"]
        write()
        with self.assertRaisesRegex(ValueError, "changed after registration|disagrees"):
            adapter.child_tool_guard(dict(event, tool_name="Skill"))
        with self.assertRaisesRegex(ValueError, "changed after registration"):
            adapter.remember_origin(dict(event, hook_event_name="UserPromptSubmit"))
        self.assertEqual(adapter.child_tool_guard(dict(event, tool_name="Skill", session_id=self.parent_id,
                                                      transcript_path=str(self.parent_path))), {})

    def test_actual_child_model_and_provider_are_checked_before_tools_and_return(self):
        self.select()
        marker = self.start()["hookSpecificOutput"]["updatedInput"]["description"]
        path = self.native_child(marker)
        settings = path.with_suffix(".settings.json")
        saved = json.loads(settings.read_bytes())
        event = dict(hook_event_name="PreToolUse", session_id=path.stem, transcript_path=str(path),
                     cwd=str(self.project), tool_name="Read")
        for change in ({"model": "different"}, {"providerLock": "different"}):
            settings.write_text(json.dumps(dict(saved, **change)))
            with self.assertRaisesRegex(ValueError, "model or provider"):
                adapter.child_tool_guard(event)
            with self.assertRaisesRegex(ValueError, "model or provider"):
                self.stop(marker, task_error=None)
            self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "running")
        settings.write_text("[]")
        with self.assertRaisesRegex(ValueError, "model or provider"):
            adapter.child_tool_guard(event)
        settings.write_text(json.dumps(saved))
        self.stop(marker, task_error=None)
        self.assertFalse(self.store.active(self.scope))

    def test_deepseek_endpoint_change_blocks_child_calls_and_completion(self):
        self.select(fleet="factory-local-first@1")
        marker = self.start("routing-design")["hookSpecificOutput"]["updatedInput"]["description"]
        child = self.native_child(marker)
        event = dict(hook_event_name="PreToolUse", session_id=child.stem,
                     transcript_path=str(child), cwd=str(self.project), tool_name="Read")
        original = self.settings.read_text()
        settings = json.loads(original)
        settings["customModels"][0]["baseUrl"] = "https://example.invalid"
        self.settings.write_text(json.dumps(settings))
        with self.assertRaisesRegex(ValueError, "DeepSeek model or endpoint"):
            adapter.child_tool_guard(event)
        with self.assertRaisesRegex(ValueError, "DeepSeek model or endpoint"):
            self.stop(marker, task_error=None)
        self.assertTrue(self.store.active(self.scope))
        self.settings.write_text(original)
        self.assertEqual(adapter.child_tool_guard(event), {})
        self.assertEqual(self.stop(marker, task_error=None), {})
        self.assertFalse(self.store.active(self.scope))

    def test_script_apply_patch_accepts_one_static_input(self):
        patch = "*** Begin Patch\n*** Add File: canary.py\n+value = 2\n*** End Patch\n"
        literal = {"script": f"text(await tools.ApplyPatch({json.dumps(patch)}))"}
        heredoc = {"script": "// @input: patch <<'EOF'\n" + patch
                   + "EOF\n// Apply the edit\ntext(await tools.ApplyPatch(inputs.patch))"}
        self.assertEqual(adapter.native_script_call(literal, ["ApplyPatch"]), literal)
        self.assertEqual(adapter.native_script_call(heredoc, ["ApplyPatch"]), literal)
        self.assertIsNone(adapter.native_script_call(heredoc, ["Read"]))
        self.assertIsNone(adapter.native_script_call(dict(script=heredoc["script"] + "\ntext(1)"), ["ApplyPatch"]))

    def test_script_only_child_gets_the_same_native_read_permissions(self):
        self.select()
        marker = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]["description"]
        path = self.native_child(marker)
        event = dict(hook_event_name="PreToolUse", session_id=path.stem, transcript_path=str(path),
                     cwd=str(self.project), tool_name="Script")
        actual = '// Read the probe.\ntext(await tools.Read({file_path:"probe.txt"}))'
        output = adapter.child_tool_guard(dict(event, tool_input={"script": actual}))
        normalized = output["hookSpecificOutput"]["updatedInput"]["script"]
        self.assertIn("tools.Read(JSON.parse(", normalized)
        self.assertNotIn("Read the probe", normalized)
        for arguments in ({"script": actual.replace("tools.Read", "tools.Execute")},
                          {"script": actual + "\ntext(1)"}, {"script": actual, "background": True}):
            self.assertEqual(adapter.child_tool_guard(dict(event, tool_input=arguments))["decision"], "block")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.stop(marker)  # conflicting second child must not complete this assignment

    def test_native_file_must_match_the_registered_session(self):
        self.select()
        marker = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]["description"]
        path = self.native_child(marker)
        event = dict(hook_event_name="PreToolUse", session_id=path.stem, transcript_path=str(path),
                     cwd=str(self.project), tool_name="Read")
        folder_mode = path.parent.stat().st_mode & 0o777
        path.parent.chmod(0o770)
        with self.assertRaisesRegex(ValueError, "protected from other writers"):
            adapter.child_tool_guard(event)
        path.parent.chmod(folder_mode)
        alias = path.with_suffix(".alias")
        os.link(path, alias)
        with self.assertRaisesRegex(ValueError, "singly linked"):
            adapter.child_tool_guard(event)
        alias.unlink()
        replacement = path.with_suffix(".replacement")
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
        self.assertEqual(adapter.child_tool_guard(event), {})
        original = path.read_bytes()
        path.write_text("[]\n")
        with self.assertRaisesRegex(ValueError, "session identity"):
            adapter.child_tool_guard(event)
        path.write_bytes(original)
        changed = json.loads(original)
        changed["callingToolUseId"] = "different-native-task"
        replacement.write_text(json.dumps(changed) + "\n")
        replacement.replace(path)
        with self.assertRaisesRegex(ValueError, "changed after registration"):
            adapter.child_tool_guard(event)

    def test_child_title_changes_cannot_reassign_tools_or_completion(self):
        self.select()
        first = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]["description"]
        second = self.start("routing-architecture")["hookSpecificOutput"]["updatedInput"]["description"]
        path = self.native_child(first, title="Routing-architecture: " + second)
        header = json.loads(path.read_bytes())
        header["title"] = "Changed display title after registration"
        replacement = path.with_suffix(".replacement")
        replacement.write_text(json.dumps(header) + "\n")
        replacement.replace(path)

        event = dict(hook_event_name="PreToolUse", session_id=path.stem, transcript_path=str(path), cwd=str(self.project))
        self.assertEqual(adapter.child_tool_guard(dict(event, tool_name="ApplyPatch"))["decision"], "block")
        self.assertEqual(adapter.child_tool_guard(dict(event, tool_name="Read")), {})
        with self.assertRaisesRegex(ValueError, "exactly one registered"):
            self.stop(second, task_error=None)
        self.assertEqual(self.store.inspect(second.split("/")[1])["status"], "running")
        self.stop(first, task_error=None)
        self.assertEqual(self.store.inspect(first.split("/")[1])["status"], "finished")

    def test_child_can_start_before_its_transcript_is_written(self):
        self.select()
        call = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]
        marker = call["description"]
        child = self.native_child(marker, starts_early=True)
        event = dict(hook_event_name="PreToolUse", session_id=child.stem,
                     transcript_path=str(child), cwd=str(self.project), tool_name="Read")
        self.assertEqual(adapter.child_tool_guard(event), {})
        self.assertEqual(self.stop(marker, task_error=None), {})
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "finished")
        self.assertFalse(self.store.active(self.scope))

    def test_native_stop_arrives_in_the_parent_and_verifies_the_distinct_child(self):
        self.select()
        marker = self.start("product-requirements")["hookSpecificOutput"]["updatedInput"]["description"]
        native = self.native_child(marker)
        stop = dict(hook_event_name="SubagentStop", cwd=str(self.project), task_name=marker, task_result="verified")
        adapter.handle(dict(stop, session_id=native.stem))
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "running")
        adapter.handle(dict(stop, session_id=self.parent_id))
        self.assertEqual(self.store.inspect(marker.split("/")[1])["status"], "finished")
        self.assertFalse(self.store.active(self.scope))

    def test_factory_runtime_uses_the_signed_application_for_inventory(self):
        calls = []
        def run(args):
            calls.append(args)
            return "1.28.0" if args[-1] == "--version" else ""
        runtime = installer.factory_models.native_runtime(run)
        self.assertEqual(calls[0][0], "/usr/bin/codesign")
        self.assertIn("anchor apple generic", calls[0][-2])
        self.assertEqual(calls[0][-1], runtime)
        self.assertEqual(calls[1], [runtime, "--version"])
        with self.assertRaisesRegex(ValueError, "1.28.0"):
            installer.factory_models.native_runtime(lambda args: "unexpected")

    def test_native_validator_is_bound_to_parent_child_and_serial_slot(self):
        self.select()
        adapter.remember_origin(dict(hook_event_name="UserPromptSubmit", cwd=str(self.project),
                                     session_id=self.parent_id, transcript_path=str(self.parent_path)))
        target = "scrutiny-feature-reviewer"
        tool = dict(subagent_type=target, description="inspection", prompt="A harmless check.")
        event = dict(tool_name="Task", hook_event_name="PreToolUse", session_id=self.parent_id,
                     transcript_path=str(self.parent_path), cwd=str(self.project), tool_input=tool)
        hook = ROOT / "model-routing/hooks/validation-slot.py"
        spec = importlib.util.spec_from_file_location("validation_slot", hook)
        serial = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(serial)
        self.enterContext(patch.object(serial, "slot_path", return_value=self.project / "slot"))
        self.assertIsNone(serial.handle(event))
        use_id = self.record_task(tool)
        changed = adapter.handle(event, self.root)["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(changed["prompt"], tool["prompt"])
        marker = changed["description"]
        self.assertEqual(serial.handle(event)["hookSpecificOutput"]["permissionDecision"], "deny")
        def child(description):
            sid = str(uuid.uuid4())
            path = self.parent_path.with_name(sid + ".jsonl")
            path.write_text(json.dumps(dict(type="session_start", id=sid, cwd=str(self.project),
                                           callingSessionId=self.parent_id,
                                           callingToolUseId=use_id if description == marker else "unassigned-tool",
                                           title=target + ": " + description)) + "\n")
            adapter.remember_origin(dict(hook_event_name="SessionStart", cwd=str(self.project), session_id=sid,
                                         calling_session_id=self.parent_id, transcript_path=str(path)))
            return dict(hook_event_name="PreToolUse", session_id=sid, cwd=str(self.project),
                        transcript_path=str(path), tool_name="Read")
        with self.assertRaisesRegex(ValueError, "cannot identify this child"):
            adapter.child_tool_guard(child("inspection"))
        confirmed = child(marker)
        self.assertEqual(adapter.child_tool_guard(confirmed), {})
        other = child(marker)
        with self.assertRaisesRegex(ValueError, "differs"):
            adapter.child_tool_guard(other)
        stop = dict(hook_event_name="SubagentStop", task_name=marker, session_id=self.parent_id, cwd=str(self.project))
        with self.assertRaisesRegex(ValueError, "exactly one registered"):
            serial.handle(dict(stop, task_result="Validator report"))
        Path(other["transcript_path"]).unlink()
        self.assertIsNone(serial.handle(stop))
        self.assertEqual(adapter.child_tool_guard(confirmed), {})
        self.assertIsNone(serial.handle(dict(event, hook_event_name="PostToolUse", tool_input=changed)))
        self.assertEqual(serial.handle(event)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIsNone(serial.handle(dict(stop, task_result="Validator report")))
        with self.assertRaisesRegex(ValueError, "differs"):
            adapter.child_tool_guard(confirmed)
        self.assertIsNone(serial.handle(event))
        self.assertIsNone(serial.handle(dict(stop, task_result="Validator report")))
        self.assertEqual(serial.handle(event)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_incomplete_child_stop_does_not_release_routing_capacity(self):
        self.select()
        marker = self.start()["hookSpecificOutput"]["updatedInput"]["description"]
        self.native_child(marker)
        event = dict(hook_event_name="SubagentStop", task_name=marker, session_id=self.parent_id,
                     cwd=str(self.project))
        for fields in ({}, {"task_result": ""}, {"task_result": "  "}, {"task_error": ""}):
            with self.subTest(fields=fields):
                self.assertEqual(adapter.handle(dict(event, **fields), self.root), {})
                self.assertTrue(self.store.active(self.scope))
        self.assertEqual(adapter.handle(dict(event, task_result="Complete"), self.root), {})
        self.assertFalse(self.store.active(self.scope))

    def test_native_applies_a_typed_role_setting_and_records_failure(self):
        c = self.catalog
        c["profiles"]["routing-classifier@1"]["settings"]["role"]["report_style"] = "brief"
        self.select(c)
        call = self.start()["hookSpecificOutput"]["updatedInput"]
        self.assertIn("brief verdict", call["prompt"])
        marker = call["description"]
        with self.assertRaisesRegex(ValueError, "exactly one registered"):
            self.stop(marker, task_error="fixture failure")
        self.assertTrue(self.store.active(self.scope))
        self.native_child(marker)
        self.stop(marker, task_error="fixture failure")
        record = self.store.inspect(call["description"].split("/")[1])
        self.assertEqual(record["status"], "abandoned")
        self.assertEqual(record["progress"], {"schema": "product-routing-progress/v1",
                                              "source": "factory-hook", "outcome": "abandoned"})

    def test_redefining_an_installed_charter_is_refused(self):
        self.select()
        self.catalog["roles"]["task-assessment@1"]["decisions"] = "Changed decision authority"
        with self.assertRaisesRegex(ValueError, "role charter differs"):
            self.select()
        self.assertEqual(self.store.selection(self.preference)["revision"], 1)

    def test_local_capacity_and_independent_technical_review(self):
        self.select()
        call = self.start("routing-local-simple-code")["hookSpecificOutput"]["updatedInput"]
        with self.assertRaisesRegex(ValueError, "capacity"):
            self.start("routing-local-review")
        self.select(fleet="factory-local-first@1")
        self.stop(call["description"])
        review = self.start("routing-local-review")["hookSpecificOutput"]["updatedInput"]
        self.assertIn("Role technical-review@1", review["prompt"])
        record = self.store.inspect(review["description"].split("/")[1])
        self.assertEqual(record["selection"]["revision"], 1)
        self.assertEqual(record["attempt"], 2)
        with self.assertRaisesRegex(ValueError, "already running"):
            self.start("routing-local-review")
        self.stop(review["description"])
        following = self.start("routing-local-review")["hookSpecificOutput"]["updatedInput"]
        self.assertEqual(self.store.inspect(following["description"].split("/")[1])["selection"]["revision"], 2)
        self.stop(following["description"])
