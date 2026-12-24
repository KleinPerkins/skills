"""Migration and lifecycle acceptance fixtures; no provider or Factory is contacted."""
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT.parents[1] / "tools/product-routing"
sys.path[:0] = [str(ROOT / "model-routing"), str(TOOL / "runtime")]
from factory_seed import baseline, default_selection, read_v1, V1, PRODUCT_INTENTS, permissions


def plugin_root():
    return ROOT


def lifecycle_fixture(plugin):
    catalog = baseline(plugin)
    fixture = json.loads((TOOL / "tests/fixtures/portability-fixture.json").read_text())
    for category, additions in fixture.items():
        assert not additions.keys() & catalog[category].keys()
        catalog[category].update(additions)
    return catalog


def lifecycle_scenario():
    return json.loads((TOOL / "tests/fixtures/lifecycle-example.json").read_text())


class ProductSeed(unittest.TestCase):
    def setUp(self):
        self.plugin = plugin_root()
        self.catalog = baseline(self.plugin)

    def test_real_v1_migration_retains_exact_models_tools_and_symbols(self):
        source = read_v1(self.plugin)
        self.assertEqual(set(source), set(V1))
        for name, fields in source.items():
            profile = self.catalog["profiles"][name + "@1"]
            self.assertEqual(profile["target"], name)
            self.assertEqual(self.catalog["deployments"][profile["deployment"]]["model"], fields["model"])
            self.assertEqual(set(profile["permissions"]), permissions(fields["tools"]))
            self.assertTrue(all(not values for values in profile["settings"].values()))
        self.assertEqual(source["routing-local-review"]["model"], "@model:routing-local-review@")

    def test_rendered_v1_fixture_is_preserved_without_claiming_provider_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.plugin / "model-routing/droids", root / "droids")
            for name in V1:
                path = root / "droids" / (name + ".md")
                path.write_text(path.read_text().replace(f"@model:{name}@", "custom:fixture-local-model"))
            migrated = baseline(root)
            self.assertEqual(migrated["deployments"]["routing-local-review@1"]["model"], "custom:fixture-local-model")

    def test_unsupported_v1_permissions_models_settings_and_roster_are_refused(self):
        cases = [
            ("routing-classifier", "Classify an approved work packet", "Classify a different packet"),
            ("routing-classifier", "Return one JSON object", "Return two JSON objects"),
            ("routing-classifier", 'tools: []', 'tools: ["Execute"]'),
            ("routing-design", 'custom:chatgpt/gpt-5.6-terra', 'custom:unknown/model'),
            ("routing-local-review", 'mcpServers: []', 'mcpServers: ["unknown"]'),
            ("routing-local-simple-code", 'mcpServers: []', 'mcpServers: []\neffort: "high"'),
            ("routing-classifier", 'mcpServers: []', 'mcpServers: []\nmodel: "custom:duplicate"'),
            ("routing-local-flint", '@model:routing-local-flint@', '@model:unknown@'),
        ]
        for name, before, after in cases:
            with self.subTest(name=name, after=after), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shutil.copytree(self.plugin / "model-routing/droids", root / "droids")
                path = root / "droids" / (name + ".md")
                self.assertIn(before, path.read_text())
                path.write_text(path.read_text().replace(before, after))
                with self.assertRaises(ValueError):
                    baseline(root)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(self.plugin / "model-routing/droids", root / "droids")
            (root / "droids/unknown.md").write_text("unexpected")
            with self.assertRaises(ValueError):
                baseline(root)

    def test_shared_definitions_are_editable_data_and_do_not_mutate_source(self):
        from factory_seed import DEFINITIONS
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(DEFINITIONS, root, dirs_exist_ok=True)
            path = root / "roles.json"
            roles = json.loads(path.read_text())
            roles["implementation@1"]["outcome"] = "Owner-customized implementation outcome."
            path.write_text(json.dumps(roles))
            changed = baseline(self.plugin, root)
            self.assertEqual(changed["roles"]["implementation@1"]["outcome"], "Owner-customized implementation outcome.")
            self.assertNotEqual(self.catalog["roles"]["implementation@1"]["outcome"], changed["roles"]["implementation@1"]["outcome"])
            path.write_text('{"duplicate":1,"duplicate":2}')
            with self.assertRaises(ValueError):
                baseline(self.plugin, root)

    def test_every_product_lifecycle_responsibility_has_a_factory_baseline_member(self):
        expected = {"orchestration@1", "requirements-acceptance@1", "product-design@1", "investigation-architecture@1", "implementation@1", "technical-review@1", "user-facing-acceptance@1", "release-delivery@1", "maintenance-feedback@1"}
        slots = self.catalog["fleets"]["factory-baseline@1"]["slots"]
        self.assertTrue(expected <= {slot["role"] for slot in slots.values()})
        for slot in slots.values():
            for member in slot["members"]:
                profile = self.catalog["profiles"][member]
                self.assertEqual(profile["role"], slot["role"])
                self.assertIn(profile["target"], V1.keys() | PRODUCT_INTENTS.keys())
        self.assertNotEqual(slots["review"]["members"], slots["accept"]["members"])
        self.assertNotEqual(slots["review"]["members"], slots["implement"]["members"])
        self.assertIn("the product manager", self.catalog["roles"]["orchestration@1"]["decisions"])
        self.assertIn("never manufacture approval", self.catalog["roles"]["release-delivery@1"]["decisions"])

    def test_representative_requirement_keeps_review_acceptance_and_release_separate(self):
        packet = lifecycle_scenario()
        self.assertIn("fixture-only", packet["evidence_kind"])
        steps = packet["steps"]
        self.assertEqual(steps[0]["role"], "orchestration@1")
        for current, following in zip(steps, steps[1:]):
            self.assertEqual(current["handoff"], following["role"])
            self.assertIn(current["role"], self.catalog["roles"])
        ordered = [step["role"] for step in steps]
        self.assertLess(ordered.index("technical-review@1"), ordered.index("user-facing-acceptance@1"))
        self.assertLess(ordered.index("user-facing-acceptance@1"), ordered.index("release-delivery@1"))
        self.assertIn("the product manager's prioritization", steps[-1]["evidence"])

    def test_portability_fixture_is_labeled_and_leaves_factory_settings_unchanged(self):
        fixture = lifecycle_fixture(self.plugin)
        for ref, original in self.catalog["profiles"].items():
            self.assertEqual(fixture["profiles"][ref], original)
        self.assertEqual(fixture["harnesses"]["fixture-harness@1"]["adapter"], "fixture-only")
        self.assertNotEqual(fixture["deployments"]["fixture-cloud@1"]["provider"], "linked-chatgpt")


class IntegratedSeed(unittest.TestCase):
    """Use the sibling engine; these remain deterministic local fixture tests."""
    def setUp(self):
        from catalog import validate, validate_pair, resolve, choose_slot
        self.validate, self.validate_pair = validate, validate_pair
        self.resolve, self.choose_slot = resolve, choose_slot
        self.plugin = plugin_root()

    def test_seed_and_typed_portability_fixture_validate(self):
        original = baseline(self.plugin)
        self.validate(original)
        self.validate_pair(original, **default_selection())
        fixture = lifecycle_fixture(self.plugin)
        self.validate(fixture)
        resolved = self.resolve(fixture, "fixture-implementation@1")
        self.assertEqual(resolved["settings"], dict(role={"output_style": "evidence"}, deployment={"effort": "low"}, harness={"step_budget": 5}, environment={"disposable": True}))
        fixture["profiles"]["fixture-implementation@1"]["settings"]["deployment"]["effort"] = "unsupported"
        with self.assertRaises(ValueError):
            self.validate(fixture)

    def test_shared_hermes_fleet_does_not_generate_factory_droids(self):
        from factory_seed import generated_targets
        catalog = baseline(self.plugin)
        hermes_refs = {
            member
            for slot in catalog["fleets"]["hermes-codex@1"]["slots"].values()
            for member in slot["members"]
        }
        self.assertEqual(len(hermes_refs), 7)
        without_hermes = copy.deepcopy(catalog)
        for ref in hermes_refs:
            del without_hermes["profiles"][ref]
        self.assertEqual(generated_targets(catalog), generated_targets(without_hermes))

    def test_routing_profiles_switch_without_editing_any_charter(self):
        catalog = baseline(self.plugin)
        roles = copy.deepcopy(catalog["roles"])
        task = dict(intent="implement", complexity="complex", capabilities=[], permissions=[])
        self.assertEqual(self.choose_slot(catalog, "product-balanced@1", task), "implement-complex")
        self.assertEqual(self.choose_slot(catalog, "product-simple@1", task), "implement")
        self.assertIsNone(self.choose_slot(catalog, "product-balanced@1", dict(task, intent="unrecognized")))
        self.assertEqual(roles, catalog["roles"])

    def test_lifecycle_requirement_routes_through_all_roles_with_pinned_selections(self):
        from store import Store
        catalog = baseline(self.plugin)
        self.validate(catalog)
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "fixture.sqlite")
            store.select("theme-fixture", catalog, fleet="factory-baseline@1", router="product-balanced@1")
            role_intents = {"orchestration@1": "orchestrate", "requirements-acceptance@1": "specify", "product-design@1": "design", "investigation-architecture@1": "architecture", "implementation@1": "implement", "technical-review@1": "review", "user-facing-acceptance@1": "accept", "release-delivery@1": "deliver", "maintenance-feedback@1": "maintain"}
            for step in lifecycle_scenario()["steps"]:
                task = dict(intent=role_intents[step["role"]], complexity="routine", capabilities=[], permissions=["respond", "read", "edit", "execute"])
                record = store.begin("theme-fixture", catalog, task)
                self.assertIsNotNone(record["selected"])
                self.assertEqual(record["selected"]["role"], step["role"])
                self.assertEqual(record["selection"]["fleet"], "factory-baseline@1")
                store.finish(record["assignment"], record["attempt"])


if __name__ == "__main__":
    unittest.main()
