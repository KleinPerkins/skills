#!/usr/bin/env python3
"""Render a source-owned Hermes fleet as a JSON bundle for inspection or staging."""

import argparse
import json
from pathlib import Path
import sys

ADAPTER = Path(__file__).resolve().parent
CORE = ADAPTER.parents[1]
sys.path.insert(0, str(CORE / "runtime"))

from catalog import load_definitions, read_json, resolve, validate_pair


FLEET = "hermes-codex@1"
ROUTER = "product-consolidated@1"
FAMILY_PREFIX = "openai-codex-"
# These slots expose an effort choice in Hermes. Profile defaults own the other slots.
ADDITIONAL_TIERS = {"engineer": ("light", "heavy"), "review": ("light", "heavy"),
                    "design": ("heavy",)}
PROGRESS = (
    "Return checks performed, evidence, limitations, and any escalation. "
    "Use repository-owned processes for protected review, merge, signing, and release."
)


def charter_text(role):
    return "\n".join([
        role["outcome"],
        "Decisions — " + role["decisions"],
        "Allowed actions — " + ", ".join(role["actions"]),
        "Required evidence — " + ", ".join(role["evidence"]),
        "Completion — " + role["completion"],
        "Escalate — " + role["escalation"],
        "Handoff — " + role["handoff"],
    ])


def native_name(binding):
    if binding["adapter"] != "hermes-delegation" or binding["provider"] != "openai-codex":
        raise ValueError("expected a Hermes profile with an OpenAI Codex deployment")
    deployment, _, _ = binding["deployment"].partition("@")
    if not deployment.startswith(FAMILY_PREFIX):
        raise ValueError(f"unsupported Hermes deployment {deployment}")
    return deployment.removeprefix(FAMILY_PREFIX)


def profile_config(binding):
    permissions = set(binding["permissions"])
    toolsets = []
    if permissions & {"read", "edit"}:
        toolsets.append("file")
    if "execute" in permissions:
        toolsets.append("terminal")
    if set(binding["capabilities"]) & {"design", "product-acceptance"}:
        toolsets.append("vision")
    return {
        "model": {"provider": binding["provider"], "default": binding["model"]},
        "agent": {"reasoning_effort": binding["settings"]["deployment"]["reasoning_effort"]},
        "fallback_providers": [],
        "memory": {"memory_enabled": False, "user_profile_enabled": False},
        "platform_toolsets": {"cli": toolsets},
    }


def render(catalog, tiers, instructions):
    validate_pair(catalog, FLEET, ROUTER)
    if set(tiers) != {"light", "medium", "heavy"} or any(not isinstance(value, str) for value in tiers.values()):
        raise ValueError("unsupported reasoning tier contract")
    fleet = catalog["fleets"][FLEET]
    if not ADDITIONAL_TIERS.keys() <= fleet["slots"].keys():
        raise ValueError("Hermes fleet is missing a tiered role")
    profiles = {}
    by_slot = {}
    options = {}
    slot_options = {}
    for slot, row in fleet["slots"].items():
        ref, = row["members"]
        binding = resolve(catalog, ref)
        family = native_name(binding)
        name = binding["target"]
        if name in profiles or not name.startswith("codex-") or not name.removeprefix("codex-").isalpha():
            raise ValueError(f"duplicate or unsupported Hermes target {name!r}")
        role = catalog["roles"][binding["role"]]
        config = profile_config(binding)
        soul = f"# {name}\n\n{charter_text(role)}\n\n{PROGRESS}\n"
        if slot == "review":
            soul += "\nKeep the exact candidate untouched. Report findings with file references and distinguish executed checks from supplied evidence.\n"
        if slot == "classify":
            soul += "\nReturn one proposed intent, light/medium/heavy tier, and reason using generic signals only.\n"
        profiles[name] = {"config.yaml": config,
                          "profile.yaml": {"description": role["outcome"], "description_auto": False},
                          "SOUL.md": soul}
        by_slot[slot] = (name, role)
        if slot == "orchestrate":
            continue
        default = config["agent"]["reasoning_effort"]
        allowed_efforts = catalog["deployments"][binding["deployment"]]["settings"]["reasoning_effort"]["choices"]
        efforts = [default, *(tiers[tier] for tier in ADDITIONAL_TIERS.get(slot, ()))]
        if any(effort not in allowed_efforts for effort in efforts):
            raise ValueError(f"deployment {binding['deployment']} cannot apply a requested effort")
        slot_options[slot] = []
        for effort in dict.fromkeys(efforts):
            option = f"{family}-{effort}"
            route = {"name": option, "description": f"{family.title()} at {effort} reasoning effort",
                     "provider": binding["provider"], "model": binding["model"],
                     "reasoning_effort": effort, "fallback_providers": []}
            if option in options and options[option] != route:
                raise ValueError(f"conflicting model-route definition {option}")
            options[option] = route
            slot_options[slot].append(option)
    orchestrator = profiles[by_slot["orchestrate"][0]]
    orchestrator["config.yaml"]["plugins"] = {"enabled": ["advanced-delegation"]}
    orchestrator["config.yaml"]["platform_toolsets"]["cli"] = ["delegation", "file", "terminal", "vision"]
    orchestrator["config.yaml"]["delegation"] = {
        "backend": "model_map", "max_concurrent_children": fleet["limit"],
        "backends": {"model_map": {"options": list(options.values())}},
    }
    table = ["| Intent | Role profile | Default option | Other options |",
             "| --- | --- | --- | --- |"]
    for rule in catalog["routers"][ROUTER]["rules"]:
        slot = rule["slot"]
        if slot == "orchestrate":
            continue
        if rule["complexity"] != "any":
            raise ValueError("Hermes role table requires a single slot per intent")
        default, *other = slot_options[slot]
        table.append(f"| {rule['intent']} | {by_slot[slot][0]} | {default} | {', '.join(other) or '—'} |")
    charters = [f"## {name}\n\n{charter_text(role)}" for slot, (name, role) in by_slot.items()
                if slot != "orchestrate"]
    orchestrator["SOUL.md"] += "\n" + instructions.strip() + "\n\n" + "\n".join(table) + "\n\n"
    orchestrator["SOUL.md"] += "\n\n".join(charters) + "\n"
    return {"schema": "hermes-routing-bundle/v1", "fleet": FLEET, "router": ROUTER,
            "orchestrator": by_slot["orchestrate"][0], "profiles": profiles}


def render_source(core=CORE):
    definitions = core / "definitions"
    return render(load_definitions(definitions), read_json(definitions / "reasoning-tiers.json"),
                  (core / "adapters/hermes/runtime-instructions.md").read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(render_source(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
