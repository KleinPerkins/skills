"""Closed, portable product-routing catalog and task contracts.

This module validates declared capabilities. An adapter must also verify the
real target before admitting or dispatching a profile.
"""

import json
import re
from pathlib import Path


_REF = re.compile(r"[a-z][a-z0-9-]*@[1-9][0-9]*\Z")
_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
_SETTING = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*\Z")
_TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]*\Z")
_GROUPS = ("role", "deployment", "harness", "environment")
_CATEGORIES = ("roles", "deployments", "harnesses", "environments",
               "profiles", "fleets", "routers")
COMPLEXITIES = ("routine", "complex", "light", "medium", "heavy")


def _fail(path, reason):
    raise ValueError(f"{path}: {reason}")


def _object(value, path, fields=None):
    if not isinstance(value, dict):
        _fail(path, "expected object")
    if fields is not None and set(value) != set(fields):
        missing = sorted(set(fields) - set(value))
        extra = sorted(set(value) - set(fields), key=str)
        _fail(path, f"incorrect fields (missing={missing}, extra={extra})")
    return value


def _string(value, path, pattern=None):
    if not isinstance(value, str) or not value.strip():
        _fail(path, "expected nonempty string")
    if pattern is not None and not pattern.fullmatch(value):
        _fail(path, "invalid identifier")
    return value


def _integer(value, path, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        _fail(path, "expected integer" + (f" >= {minimum}" if minimum is not None else ""))


def _strings(value, path, nonempty=False, pattern=None):
    if not isinstance(value, list) or (nonempty and not value):
        _fail(path, "expected " + ("nonempty " if nonempty else "") + "string list")
    for index, item in enumerate(value):
        _string(item, f"{path}[{index}]", pattern)
    if len(set(value)) != len(value):
        _fail(path, "duplicate values")
    return value


def _subset(actual, allowed, path):
    unsupported = set(actual) - set(allowed)
    if unsupported:
        _fail(path, f"unsupported values {sorted(unsupported)}")


def _reference(catalog, category, reference, path):
    _string(reference, path, _REF)
    if reference not in catalog[category]:
        _fail(path, f"unknown {category} reference {reference!r}")
    return catalog[category][reference]


def _setting_value(value, spec, path):
    if spec["type"] == "enum":
        if not isinstance(value, str) or value not in spec["choices"]:
            _fail(path, "expected declared enum choice")
    elif spec["type"] == "integer":
        _integer(value, path)
        if not spec["min"] <= value <= spec["max"]:
            _fail(path, "integer outside declared range")
    elif type(value) is not bool:
        _fail(path, "expected boolean")


def _specs(value, path):
    _object(value, path)
    for name, spec in value.items():
        entry = f"{path}.{name}"
        _string(name, entry, _SETTING)
        _object(spec, entry)
        kind = spec.get("type")
        if kind == "enum":
            _object(spec, entry, ("type", "choices", "default"))
            _strings(spec["choices"], entry + ".choices", nonempty=True)
        elif kind == "integer":
            _object(spec, entry, ("type", "min", "max", "default"))
            _integer(spec["min"], entry + ".min")
            _integer(spec["max"], entry + ".max")
            if spec["min"] > spec["max"]:
                _fail(entry, "min exceeds max")
        elif kind == "boolean":
            _object(spec, entry, ("type", "default"))
        else:
            _fail(entry, "unknown setting type")
        _setting_value(spec["default"], spec, entry + ".default")


def parse_json(stream, location):
    """Read strict JSON, refusing duplicate keys at every nesting level."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                _fail(str(location), f"duplicate key {key!r}")
            result[key] = value
        return result

    def invalid_constant(value):
        _fail(str(location), f"invalid JSON constant {value}")

    return json.load(stream, object_pairs_hook=pairs, parse_constant=invalid_constant)


def read_json(path):
    with Path(path).open(encoding="utf-8") as stream:
        return parse_json(stream, path)


def _resolve(catalog, reference):
    path = f"profiles.{reference}"
    profile = _reference(catalog, "profiles", reference, path)
    definitions = {
        group: _reference(catalog, category, profile[group], f"{path}.{group}")
        for group, category in zip(_GROUPS, _CATEGORIES[:4])
    }
    resolved_settings = {}
    owners = {}
    for group, definition in definitions.items():
        specs = definition["settings"]
        support = profile["supports"][group]
        overrides = profile["settings"][group]
        _strings(support, f"{path}.supports.{group}", pattern=_SETTING)
        _object(overrides, f"{path}.settings.{group}")
        _subset(support, specs, f"{path}.supports.{group}")
        _subset(overrides, specs, f"{path}.settings.{group}")
        # Defaults apply even when a setting has no explicit override.
        _subset(specs, support, f"{path}.supports.{group}")
        effective = {}
        for name, spec in specs.items():
            if name in owners:
                _fail(path, f"setting {name!r} owned by both {owners[name]} and {group}")
            owners[name] = group
            value = overrides.get(name, spec["default"])
            _setting_value(value, spec, f"{path}.settings.{group}.{name}")
            effective[name] = value
        resolved_settings[group] = effective

    deployment = definitions["deployment"]
    harness = definitions["harness"]
    environment = definitions["environment"]
    _subset(profile["capabilities"], deployment["capabilities"], path + ".capabilities")
    _subset(profile["capabilities"], harness["capabilities"], path + ".capabilities")
    _subset(profile["permissions"], harness["permissions"], path + ".permissions")
    _subset(profile["permissions"], environment["permissions"], path + ".permissions")
    _subset(profile["permissions"], definitions["role"]["actions"], path + ".permissions")
    return {
        "profile": reference,
        **{group: profile[group] for group in _GROUPS},
        "provider": deployment["provider"], "model": deployment["model"],
        "adapter": harness["adapter"], "target": profile["target"],
        "resource": environment["resource"], "resource_limit": environment["limit"],
        "permissions": list(profile["permissions"]),
        "capabilities": list(profile["capabilities"]), "settings": resolved_settings,
    }


def validate(catalog):
    """Validate the complete declared catalog; return it without mutation."""
    _object(catalog, "catalog", ("schema", *_CATEGORIES))
    if catalog["schema"] != "product-routing/v1":
        _fail("catalog.schema", "unsupported schema")
    for category in _CATEGORIES:
        _object(catalog[category], category)
        for reference, entry in catalog[category].items():
            _string(reference, category, _REF)
            _object(entry, f"{category}.{reference}")

    for reference, role in catalog["roles"].items():
        path = f"roles.{reference}"
        prose = ("outcome", "invoke", "decisions", "completion", "escalation", "handoff")
        lists = ("inputs", "actions", "evidence")
        _object(role, path, (*prose, *lists, "examples", "settings"))
        for field in prose:
            _string(role[field], f"{path}.{field}")
        for field in lists:
            _strings(role[field], f"{path}.{field}", nonempty=True)
        _object(role["examples"], path + ".examples", ("success", "handoff", "boundary"))
        examples = list(role["examples"].values())
        _strings(examples, path + ".examples", nonempty=True)
        _specs(role["settings"], path + ".settings")

    for category, fields, text_fields in (
        ("deployments", ("provider", "model", "capabilities", "settings"), ("provider", "model")),
        ("harnesses", ("adapter", "capabilities", "permissions", "settings"), ("adapter",)),
        ("environments", ("resource", "limit", "permissions", "settings"), ("resource",)),
    ):
        for reference, definition in catalog[category].items():
            path = f"{category}.{reference}"
            _object(definition, path, fields)
            for field in text_fields:
                _string(definition[field], f"{path}.{field}")
            for field in ("capabilities", "permissions"):
                if field in definition:
                    _strings(definition[field], f"{path}.{field}")
            if "limit" in definition:
                _integer(definition["limit"], path + ".limit", 1)
            _specs(definition["settings"], path + ".settings")

    for reference, profile in catalog["profiles"].items():
        path = f"profiles.{reference}"
        _object(profile, path, (*_GROUPS, "target", "capabilities", "permissions", "supports", "settings"))
        _string(profile["target"], path + ".target", _TARGET)
        for field in ("capabilities", "permissions"):
            _strings(profile[field], f"{path}.{field}")
        _object(profile["supports"], path + ".supports", _GROUPS)
        _object(profile["settings"], path + ".settings", _GROUPS)
        _resolve(catalog, reference)

    for reference, fleet in catalog["fleets"].items():
        path = f"fleets.{reference}"
        _object(fleet, path, ("limit", "slots"))
        _integer(fleet["limit"], path + ".limit", 1)
        _object(fleet["slots"], path + ".slots")
        for slot, definition in fleet["slots"].items():
            slot_path = f"{path}.slots.{slot}"
            _string(slot, slot_path, _ID)
            _object(definition, slot_path, ("role", "members"))
            _reference(catalog, "roles", definition["role"], slot_path + ".role")
            _strings(definition["members"], slot_path + ".members", nonempty=True, pattern=_REF)
            for member in definition["members"]:
                profile = _reference(catalog, "profiles", member, slot_path + ".members")
                if profile["role"] != definition["role"]:
                    _fail(slot_path, "member role does not match slot role")

    for reference, router in catalog["routers"].items():
        path = f"routers.{reference}"
        _object(router, path, ("rules",))
        if not isinstance(router["rules"], list):
            _fail(path + ".rules", "expected list")
        seen = set()
        for index, rule in enumerate(router["rules"]):
            rule_path = f"{path}.rules[{index}]"
            _object(rule, rule_path, ("intent", "complexity", "slot"))
            _string(rule["intent"], rule_path + ".intent", _ID)
            _string(rule["slot"], rule_path + ".slot", _ID)
            if rule["complexity"] not in (*COMPLEXITIES, "any"):
                _fail(rule_path + ".complexity", "unknown complexity")
            key = (rule["intent"], rule["complexity"])
            if key in seen:
                _fail(rule_path, "duplicate intent/complexity rule")
            seen.add(key)
    return catalog


def validate_pair(catalog, fleet, router):
    """Require all router destinations to exist in the selected fleet."""
    validate(catalog)
    fleet_definition = _reference(catalog, "fleets", fleet, "fleet")
    router_definition = _reference(catalog, "routers", router, "router")
    _subset((rule["slot"] for rule in router_definition["rules"]),
            fleet_definition["slots"], "router.slots")


def resolve(catalog, profile_ref):
    """Resolve a validated exact binding, including every setting default."""
    validate(catalog)
    return _resolve(catalog, profile_ref)


def choose_slot(catalog, router, task):
    """Validate a task and select exact complexity before the any rule."""
    validate(catalog)
    definition = _reference(catalog, "routers", router, "router")
    _object(task, "task", ("intent", "complexity", "capabilities", "permissions"))
    _string(task["intent"], "task.intent", _ID)
    if task["complexity"] not in COMPLEXITIES:
        _fail("task.complexity", "expected " + ", ".join(COMPLEXITIES))
    for field in ("capabilities", "permissions"):
        _strings(task[field], f"task.{field}")
    for complexity in (task["complexity"], "any"):
        for rule in definition["rules"]:
            if rule["intent"] == task["intent"] and rule["complexity"] == complexity:
                return rule["slot"]
    return None


def load_definitions(directory):
    """Assemble the owner-maintained data files without any harness dependency."""
    directory = Path(directory)
    return validate({"schema": "product-routing/v1", **{
        category: read_json(directory / (category + ".json")) for category in _CATEGORIES
    }})
