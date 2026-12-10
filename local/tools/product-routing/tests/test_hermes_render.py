"""Check the Hermes projection from the shared catalog without a live Hermes home."""

import copy
import json
from pathlib import Path
import sys
import unittest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE / "adapters/hermes"))

from render import FLEET, ROUTER, render, render_source
from catalog import choose_slot, load_definitions, read_json, resolve


class HermesRenderTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_definitions(CORE / "definitions")
        self.tiers = read_json(CORE / "definitions/reasoning-tiers.json")
        self.bundle = render_source()

    def test_seven_named_profiles_with_reusable_provider_bindings(self):
        agents = self.bundle["profiles"]
        self.assertEqual(set(agents), {
            "codex-orchestrator", "codex-classifier", "codex-engineer", "codex-reviewer",
            "codex-architect", "codex-designer", "codex-delivery",
        })
        self.assertEqual(len(self.catalog["fleets"][FLEET]["slots"]), 7)
        self.assertTrue(all(p["config.yaml"]["model"]["provider"] == "openai-codex" for p in agents.values()))
        self.assertEqual(agents["codex-architect"]["config.yaml"]["model"]["default"], "gpt-6.2-astra")
        self.assertEqual(agents["codex-designer"]["config.yaml"]["model"]["default"], "gpt-6.1-terra")
        self.assertIn("Keep the exact candidate untouched", agents["codex-reviewer"]["SOUL.md"])
        self.assertNotIn("api_key", json.dumps(self.bundle))
        self.assertEqual(render_source(), self.bundle)

    def test_model_map_pins_efforts_without_creating_tier_profiles(self):
        orchestrator = self.bundle["profiles"][self.bundle["orchestrator"]]
        config = orchestrator["config.yaml"]
        self.assertEqual(config["plugins"]["enabled"], ["advanced-delegation"])
        self.assertEqual(config["delegation"]["backend"], "model_map")
        self.assertEqual(config["delegation"]["max_concurrent_children"], 4)
        options = config["delegation"]["backends"]["model_map"]["options"]
        self.assertEqual({(row["model"], row["reasoning_effort"]) for row in options}, {
            ("gpt-6-luna", "low"), ("gpt-6.2-sol", "low"), ("gpt-6.2-sol", "medium"),
            ("gpt-6.2-sol", "high"), ("gpt-6.2-astra", "high"), ("gpt-6.1-terra", "medium"),
            ("gpt-6.1-terra", "high"),
        })
        self.assertEqual(len(options), 7)
        self.assertTrue(all(row["fallback_providers"] == [] for row in options))
        soul = orchestrator["SOUL.md"]
        self.assertIn("| review | codex-reviewer | sol-medium | sol-low, sol-high |", soul)
        self.assertIn("| implement | codex-engineer | sol-medium | sol-low, sol-high |", soul)
        self.assertIn("Include the selected role's", soul)
        self.assertIn("fresh task", soul)

    def test_intents_reuse_specialists_and_roles_resolve_on_another_harness(self):
        for intent, slot in (("implement", "engineer"), ("maintain", "engineer"),
                             ("tooling", "engineer"), ("review", "review"),
                             ("architecture", "architect"), ("specify", "architect"),
                             ("design", "design"), ("accept", "design"), ("deliver", "deliver")):
            task = {"intent": intent, "complexity": "routine", "capabilities": [], "permissions": []}
            self.assertEqual(choose_slot(self.catalog, ROUTER, task), slot)
        candidate = copy.deepcopy(self.catalog["profiles"]["hermes-codex-reviewer@1"])
        self.catalog["harnesses"]["fixture-harness@1"] = {
            **self.catalog["harnesses"][candidate["harness"]], "adapter": "fixture-adapter",
        }
        candidate.update(harness="fixture-harness@1", target="fixture-reviewer")
        self.catalog["profiles"]["fixture-reviewer@1"] = candidate
        reused = resolve(self.catalog, "fixture-reviewer@1")
        self.assertEqual(reused["role"], "technical-review@1")
        self.assertEqual(reused["model"], "gpt-6.2-sol")
        self.assertEqual(reused["settings"]["deployment"], {"reasoning_effort": "medium"})

    def test_renderer_refuses_when_the_deployment_cannot_apply_requested_effort(self):
        self.catalog["deployments"]["openai-codex-sol@1"]["settings"]["reasoning_effort"]["choices"].remove("high")
        with self.assertRaisesRegex(ValueError, "cannot apply a requested effort"):
            render(self.catalog, self.tiers, "Test instructions.")
