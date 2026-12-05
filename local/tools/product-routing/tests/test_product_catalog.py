"""Catalog contract tests; portable/ is supplied on sys.path by the runner."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))

from catalog import choose_slot, read_json, resolve, validate, validate_pair


def fixture_catalog():
    groups = ("role", "deployment", "harness", "environment")
    return {
        "schema": "product-routing/v1",
        "roles": {"builder@1": {
            "outcome": "Implement accepted requirements", "invoke": "Accepted change",
            "inputs": ["acceptance"], "decisions": "Implementation choices",
            "actions": ["edit"], "evidence": ["test results"],
            "completion": "Acceptance checks pass", "escalation": "Scope changes",
            "handoff": "Independent reviewer",
            "examples": {"success": "Deliver a fix", "handoff": "Send tested patch",
                         "boundary": "Ask PM to resolve ambiguity"},
            "settings": {"strict": {"type": "boolean", "default": True}},
        }},
        "deployments": {"local@1": {
            "provider": "lmstudio", "model": "fixture-model",
            "capabilities": ["code", "tests"],
            "settings": {"effort": {"type": "enum", "choices": ["low", "high"], "default": "low"}},
        }},
        "harnesses": {"factory@1": {
            "adapter": "factory", "capabilities": ["code", "tests"],
            "permissions": ["edit", "read"],
            "settings": {"max_turns": {"type": "integer", "min": 1, "max": 20, "default": 5}},
        }},
        "environments": {"mini@1": {
            "resource": "mini-local-models", "limit": 1, "permissions": ["edit", "read"],
            "settings": {"sandbox": {"type": "boolean", "default": True}},
        }},
        "profiles": {"coder@1": {
            "role": "builder@1", "deployment": "local@1", "harness": "factory@1",
            "environment": "mini@1", "target": "custom:fixture-model",
            "capabilities": ["code"], "permissions": ["edit"],
            "supports": {"role": ["strict"], "deployment": ["effort"],
                         "harness": ["max_turns"], "environment": ["sandbox"]},
            "settings": {group: {} for group in groups},
        }},
        "fleets": {"local-team@1": {
            "limit": 2, "slots": {"implement": {"role": "builder@1", "members": ["coder@1"]}},
        }},
        "routers": {"default@1": {"rules": [
            {"intent": "build", "complexity": "any", "slot": "implement"},
        ]}},
    }


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = fixture_catalog()
        self.task = {"intent": "build", "complexity": "routine",
                     "capabilities": ["code"], "permissions": ["edit"]}

    def test_valid_catalog_unchanged(self):
        before = copy.deepcopy(self.catalog)
        self.assertIs(validate(self.catalog), self.catalog)
        self.assertEqual(self.catalog, before)
        self.assertIsNone(validate_pair(self.catalog, "local-team@1", "default@1"))

    def test_defaults_and_overrides_are_resolved_without_aliases(self):
        self.catalog["profiles"]["coder@1"]["settings"]["deployment"]["effort"] = "high"
        result = resolve(self.catalog, "coder@1")
        self.assertEqual(result["settings"], {
            "role": {"strict": True}, "deployment": {"effort": "high"},
            "harness": {"max_turns": 5}, "environment": {"sandbox": True},
        })
        self.assertEqual(result["profile"], "coder@1")
        self.assertEqual(result["model"], "fixture-model")
        self.assertEqual(result["resource_limit"], 1)
        self.assertEqual(result["target"], "custom:fixture-model")
        result["capabilities"].append("mutated")
        self.assertEqual(self.catalog["profiles"]["coder@1"]["capabilities"], ["code"])
        json.dumps(result)

    def test_nested_duplicate_json_keys_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text('{"outer":{"a":1,"a":2}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                read_json(path)
            path.write_text('{"value":NaN}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_json(path)
            path.write_text(json.dumps(self.catalog), encoding="utf-8")
            self.assertEqual(read_json(path), self.catalog)

    def test_closed_objects_at_every_definition_level(self):
        paths = [(), ("roles", "builder@1"), ("deployments", "local@1"),
                 ("harnesses", "factory@1"), ("environments", "mini@1"),
                 ("profiles", "coder@1"), ("fleets", "local-team@1"),
                 ("routers", "default@1")]
        for path in paths:
            with self.subTest(path=path):
                catalog = copy.deepcopy(self.catalog)
                target = catalog
                for part in path:
                    target = target[part]
                target["unexpected"] = True
                with self.assertRaisesRegex(ValueError, "incorrect fields"):
                    validate(catalog)

    def test_versioned_references_and_slot_ids(self):
        for reference in ("builder", "builder@0", "builder@01", "Builder@1", "builder@-1"):
            with self.subTest(reference=reference):
                catalog = copy.deepcopy(self.catalog)
                catalog["roles"][reference] = catalog["roles"].pop("builder@1")
                with self.assertRaises(ValueError):
                    validate(catalog)
        self.catalog["fleets"]["local-team@1"]["slots"]["invalid@1"] = {
            "role": "builder@1", "members": ["coder@1"]}
        with self.assertRaises(ValueError):
            validate(self.catalog)

    def test_role_charter_requires_nonempty_distinct_examples(self):
        for field, value in (("outcome", " "), ("inputs", []), ("actions", ["edit", "edit"]),
                             ("evidence", [""])):
            with self.subTest(field=field):
                catalog = copy.deepcopy(self.catalog)
                catalog["roles"]["builder@1"][field] = value
                with self.assertRaises(ValueError):
                    validate(catalog)
        self.catalog["roles"]["builder@1"]["examples"]["handoff"] = "Deliver a fix"
        with self.assertRaises(ValueError):
            validate(self.catalog)

    def test_missing_reference_in_each_binding_group(self):
        for group in ("role", "deployment", "harness", "environment"):
            with self.subTest(group=group):
                catalog = copy.deepcopy(self.catalog)
                catalog["profiles"]["coder@1"][group] = "missing@1"
                with self.assertRaisesRegex(ValueError, "unknown"):
                    validate(catalog)

    def test_exact_binding_cannot_widen_declared_contracts(self):
        mutations = [
            ("capabilities", ["network"]), ("permissions", ["edit", "network"]),
            ("permissions", ["read"]),
        ]
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                catalog = copy.deepcopy(self.catalog)
                catalog["profiles"]["coder@1"][field] = value
                with self.assertRaises(ValueError):
                    validate(catalog)
        for category, reference, field in (("deployments", "local@1", "capabilities"),
                                            ("harnesses", "factory@1", "capabilities"),
                                            ("harnesses", "factory@1", "permissions"),
                                            ("environments", "mini@1", "permissions")):
            with self.subTest(category=category, field=field):
                catalog = copy.deepcopy(self.catalog)
                catalog[category][reference][field] = []
                with self.assertRaises(ValueError):
                    validate(catalog)

    def test_unsupported_defaults_are_rejected(self):
        self.catalog["profiles"]["coder@1"]["supports"]["deployment"] = []
        with self.assertRaisesRegex(ValueError, "unsupported"):
            validate(self.catalog)

    def test_support_and_overrides_cannot_name_undeclared_settings(self):
        for field, value in (("supports", ["invented"]), ("settings", {"invented": True})):
            with self.subTest(field=field):
                catalog = copy.deepcopy(self.catalog)
                catalog["profiles"]["coder@1"][field]["role"] = value
                with self.assertRaises(ValueError):
                    validate(catalog)

    def test_setting_has_exactly_one_owner(self):
        self.catalog["roles"]["builder@1"]["settings"]["effort"] = {
            "type": "enum", "choices": ["low"], "default": "low"}
        self.catalog["profiles"]["coder@1"]["supports"]["role"].append("effort")
        with self.assertRaisesRegex(ValueError, "owned by both"):
            validate(self.catalog)

    def test_setting_types_ranges_defaults_and_names(self):
        bad_specs = [
            {"type": "float", "default": 1.2},
            {"type": "integer", "min": 2, "max": 1, "default": 2},
            {"type": "integer", "min": 1, "max": 3, "default": True},
            {"type": "boolean", "default": 0},
            {"type": "enum", "choices": ["low", "low"], "default": "low"},
            {"type": "enum", "choices": ["low"], "default": "high"},
            {"type": "boolean", "default": True, "extra": False},
        ]
        for spec in bad_specs:
            with self.subTest(spec=spec):
                catalog = copy.deepcopy(self.catalog)
                catalog["roles"]["builder@1"]["settings"]["strict"] = spec
                with self.assertRaises(ValueError):
                    validate(catalog)
        self.catalog["roles"]["builder@1"]["settings"]["BadName"] = {"type": "boolean", "default": True}
        with self.assertRaises(ValueError):
            validate(self.catalog)

    def test_setting_override_types_and_ranges(self):
        for group, name, value in (("role", "strict", 1), ("deployment", "effort", "max"),
                                   ("harness", "max_turns", 21), ("harness", "max_turns", True)):
            with self.subTest(group=group, name=name, value=value):
                catalog = copy.deepcopy(self.catalog)
                catalog["profiles"]["coder@1"]["settings"][group][name] = value
                with self.assertRaises(ValueError):
                    validate(catalog)

    def test_limits_are_positive_integers(self):
        for category, reference in (("fleets", "local-team@1"), ("environments", "mini@1")):
            for value in (0, -1, True, 1.5):
                with self.subTest(category=category, value=value):
                    catalog = copy.deepcopy(self.catalog)
                    catalog[category][reference]["limit"] = value
                    with self.assertRaises(ValueError):
                        validate(catalog)

    def test_target_is_symbolic(self):
        for value in ("", "python script.py", "$(command)", "model;command", "../ model"):
            with self.subTest(value=value):
                catalog = copy.deepcopy(self.catalog)
                catalog["profiles"]["coder@1"]["target"] = value
                with self.assertRaises(ValueError):
                    validate(catalog)

    def test_fleet_members_must_exist_be_unique_and_match_role(self):
        for members in ([], ["missing@1"], ["coder@1", "coder@1"]):
            with self.subTest(members=members):
                catalog = copy.deepcopy(self.catalog)
                catalog["fleets"]["local-team@1"]["slots"]["implement"]["members"] = members
                with self.assertRaises(ValueError):
                    validate(catalog)
        self.catalog["roles"]["other@1"] = copy.deepcopy(self.catalog["roles"]["builder@1"])
        self.catalog["fleets"]["local-team@1"]["slots"]["implement"]["role"] = "other@1"
        with self.assertRaisesRegex(ValueError, "role does not match"):
            validate(self.catalog)

    def test_pair_requires_all_rule_slots_without_mutating_selection(self):
        self.catalog["routers"]["default@1"]["rules"].append({
            "intent": "design", "complexity": "any", "slot": "design"})
        validate(self.catalog)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            validate_pair(self.catalog, "local-team@1", "default@1")
        with self.assertRaises(ValueError):
            validate_pair(self.catalog, "missing@1", "default@1")

    def test_exact_complexity_wins_regardless_of_rule_order(self):
        self.catalog["routers"]["default@1"]["rules"].append({
            "intent": "build", "complexity": "complex", "slot": "architecture"})
        self.assertEqual(choose_slot(self.catalog, "default@1", self.task), "implement")
        self.task["complexity"] = "complex"
        self.assertEqual(choose_slot(self.catalog, "default@1", self.task), "architecture")
        self.task["intent"] = "unknown-task"
        self.assertIsNone(choose_slot(self.catalog, "default@1", self.task))

    def test_duplicate_rules_and_invalid_complexities_rejected(self):
        for rule in ({"intent": "build", "complexity": "any", "slot": "other"},
                     {"intent": "build", "complexity": "easy", "slot": "implement"}):
            with self.subTest(rule=rule):
                catalog = copy.deepcopy(self.catalog)
                catalog["routers"]["default@1"]["rules"].append(rule)
                with self.assertRaises(ValueError):
                    validate(catalog)

    def test_task_is_closed_typed_and_has_unique_constraints(self):
        for field, value in (("intent", "Bad Intent"), ("complexity", "any"),
                             ("capabilities", ["code", "code"]),
                             ("permissions", "edit"), ("permissions", [""])):
            with self.subTest(field=field, value=value):
                task = copy.deepcopy(self.task)
                task[field] = value
                with self.assertRaises(ValueError):
                    choose_slot(self.catalog, "default@1", task)
        self.task["target"] = "arbitrary"
        with self.assertRaises(ValueError):
            choose_slot(self.catalog, "default@1", self.task)


if __name__ == "__main__":
    unittest.main()
