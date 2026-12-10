"""Operator preferences for Factory on this machine."""

from factory_seed import baseline, default_selection
from catalog import validate_pair

MACHINE_SCOPE = "factory:machine"
CODEX_V2 = "factory-codex@2"
TIERED_ROUTER = "product-balanced@2"


def profiles(catalog, definitions):
    defaults = default_selection(definitions)
    labels = {
        "factory-baseline@1": "Baseline",
        CODEX_V2: "Codex (v2)",
        "factory-codex@1": "Codex (v1)",
        "factory-local-first@1": "Local-first",
    }
    return [
        {"id": ref, "label": label, "minimum": 1, "maximum": catalog["fleets"][ref]["limit"],
         "default": catalog["fleets"][ref]["limit"], "isDefault": ref == defaults["fleet"]}
        for ref, label in labels.items()
    ]


def published(root):
    definitions = root / "product-routing/definitions"
    if not definitions.is_dir():
        raise ValueError("Install the released Factory routing plugin first.")
    return definitions, baseline(root, definitions)


def initialize(store, root):
    current = store.selection(MACHINE_SCOPE)
    if current:
        return current
    definitions, catalog = published(root)
    initial = default_selection(definitions)
    fleet = initial["fleet"]
    try:
        return store.select(MACHINE_SCOPE, catalog, **initial, expected_revision=0,
                            fleet_limits={fleet: catalog["fleets"][fleet]["limit"]})
    except ValueError:
        current = store.selection(MACHINE_SCOPE)
        if current is None:
            raise
        return current


def read(store, root, current=None):
    definitions, catalog = published(root)
    current = current or initialize(store, root)
    choices = profiles(catalog, definitions)
    limits = {row["id"]: current["fleet_limits"].get(row["id"], row["default"]) for row in choices}
    return dict(fleet=current["fleet"], revision=current["revision"], profiles=choices, limits=limits)


def apply(store, root, fleet, limit, expected, verify, *, restore=False):
    definitions, catalog = published(root)
    choices = {row["id"]: row for row in profiles(catalog, definitions)}
    if restore:
        fleet = default_selection(definitions)["fleet"]
        limit = choices[fleet]["default"]
    if fleet not in choices:
        raise ValueError("Choose an available fleet.")
    row = choices[fleet]
    if type(limit) is not int or not row["minimum"] <= limit <= row["maximum"]:
        raise ValueError(f"{row['label']} allows {row['minimum']}–{row['maximum']} simultaneous assignments.")
    current = initialize(store, root)
    if current["revision"] != expected:
        raise ValueError("The fleet settings changed. Reopen the menu and try again.")
    router = current["router"]
    if fleet == CODEX_V2:
        router = TIERED_ROUTER
    elif router == TIERED_ROUTER:
        router = default_selection(definitions)["router"]
    validate_pair(catalog, fleet, router)
    members = {member for slot in catalog["fleets"][fleet]["slots"].values() for member in slot["members"]}
    verify(catalog, members, fleet)
    limits = {key: value for key, value in current["fleet_limits"].items()
              if key in choices and choices[key]["minimum"] <= value <= choices[key]["maximum"]}
    limits[fleet] = limit
    saved = store.select(MACHINE_SCOPE, catalog, fleet=fleet, router=router, expected_revision=expected,
                         fleet_limits=limits)
    return read(store, root, saved)
