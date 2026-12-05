#!/usr/bin/env python3
"""Factory access to the portable catalog and scoped native Task assignments."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from factory_seed import CORE, PRODUCT_INTENTS, V1, baseline, default_selection, product_droid
from catalog import read_json, resolve, validate, validate_pair
from factory_models import LOCAL, host_models, verify_linked
from routing import open_store, state_path


def scope(directory):
    if not directory or not Path(directory).is_absolute() or not Path(directory).is_dir():
        raise ValueError("Factory requires an existing absolute project directory")
    return "factory:" + str(Path(directory).resolve(strict=True))


def cli_output(command):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=8, check=True)
    return result.stdout


def verify_bindings(catalog, members, plugin_root, project):
    """Qualify the exact rendered targets this adapter is able to apply."""
    if not (plugin_root / "product-routing" / "runtime" / "routing.py").is_file():
        raise ValueError("select from the installed Factory plugin after the reviewed bootstrap; source supports migrate-v1 and offline catalog validation")
    known = baseline(plugin_root, CORE / "definitions")
    profiles = [resolve(catalog, member) for member in sorted(set(members))]
    droid = shutil.which("droid") or "/Applications/Factory.app/Contents/Resources/bin/droid"
    local_targets = {p["deployment"].split("@")[0] for p in profiles if p["provider"] == "lm-studio"}
    if local_targets - LOCAL.keys():
        raise ValueError("selected local deployment is unqualified")
    aliases = host_models(droid, Path.home() / ".factory/settings.json", cli_output,
                          sorted(local_targets)) if local_targets else {}
    linked = set()
    for profile in profiles:
        target = profile["target"]
        if target not in V1 and target not in PRODUCT_INTENTS:
            raise ValueError("selected profile requires an unsupported native droid")
        expected = resolve(known, target + "@1")
        if catalog["roles"][profile["role"]] != known["roles"].get(profile["role"]):
            raise ValueError(f"role charter differs from the installed release for {target}")
        flags = ("provider", "model", "adapter", "resource", "role")
        if (any(profile[k] != expected[k] for k in flags)
                or set(profile["permissions"]) != set(expected["permissions"])
                or not set(profile["capabilities"]) <= set(expected["capabilities"])
                or profile["resource_limit"] > expected["resource_limit"]
                or any(profile["settings"][group] for group in ("deployment", "harness", "environment"))
                or set(profile["settings"]["role"]) - {"report_style"}
                or profile["settings"]["role"].get("report_style", "evidence") not in ("evidence", "brief")):
            raise ValueError(f"Factory cannot apply the requested model, charter, permissions or settings for {target}")
        if target in PRODUCT_INTENTS and (plugin_root / "droids" / (target + ".md")).read_bytes() != product_droid(known, target):
            raise ValueError(f"rendered droid differs from the admitted product role for {target}")
        if expected["provider"] == "lm-studio":
            if aliases.get(profile["deployment"].split("@")[0]) != profile["model"]:
                raise ValueError(f"local model is unavailable for {target}")
        else:
            binding = (profile["model"], tuple(sorted(profile["permissions"])))
            if binding not in linked:
                verify_linked(droid, *binding, Path.home() / ".factory/settings.json", cli_output)
                linked.add(binding)
        # A workspace or personal droid may shadow a packaged native target.
        for parent in (project, *project.parents, Path.home()):
            shadow = parent / ".factory/droids" / (target + ".md")
            if shadow.is_symlink() or (shadow.exists() and shadow.read_bytes() != (plugin_root / "droids" / (target + ".md")).read_bytes()):
                raise ValueError(f"local droid shadows the packaged binding for {target}")


def select(store, project, catalog, fleet, router, expected, root=ROOT):
    name = scope(project)
    current = store.selection(name)
    if catalog is None:
        catalog = current["definitions"] if current else baseline(root, CORE / "definitions")
    initial = default_selection(CORE / "definitions")
    fleet = fleet or (current or initial)["fleet"]
    router = router or (current or initial)["router"]
    validate_pair(catalog, fleet, router)
    members = {m for slot in catalog["fleets"][fleet]["slots"].values() for m in slot["members"]}
    verify_bindings(catalog, members, root, project)
    # Catch changes between native validation and publication, including partial switches.
    revision = expected if expected is not None else (current["revision"] if current else 0)
    return store.select(name, catalog, fleet=fleet, router=router, expected_revision=revision)


def compact(record):
    if not record:
        return record
    return {k: ({i: v for i, v in value.items() if i != "definitions"} if k == "selection" else value)
            for k, value in record.items() if k not in {"definitions", "candidates", "request_digest"}}


def charter_text(record):
    role = record["selected"]["role"]
    charter = record["selection"]["definitions"]["roles"][role]
    fields = ("outcome", "invoke", "inputs", "decisions", "actions", "evidence", "completion", "escalation", "handoff")
    lines = []
    for key in fields:
        value = charter[key]
        lines.append(key.capitalize() + ": " + (", ".join(value) if isinstance(value, list) else value))
    report_style = record["selected"]["settings"]["role"].get("report_style")
    if report_style:
        lines.append("Report format: " + ("brief verdict and decisive evidence" if report_style == "brief"
                                         else "list each criterion with its supporting evidence"))
    return f"Role {role}\n" + "\n".join(lines)


def context(directory):
    if not directory or not state_path().exists():
        return None
    selection = open_store().selection(scope(directory))
    if not selection:
        return None
    rules = selection["definitions"]["routers"][selection["router"]]["rules"]
    return ("Product routing is active for this project. Preserve native Mission approval, workers and "
            "validation, the Workstream regular-agent handoff, privacy limits and operator authority. "
            "The portable hook resolves each specialist Task using the active fleet. Use the matching product droid or a v1 droid for "
            "its usual job. To declare complexity, start its prompt with 'Product intent: <matching intent> "
            "<routine|complex>' on its own line. Use generic signals only for classification. Verify the actual child "
            "model and return the evidence to the caller. Available intents: "
            + ", ".join(sorted({r["intent"] for r in rules})) + ".")


def session_key(event):
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("missing Factory session ID")
    return hashlib.sha256(session.encode()).hexdigest()[:24]


def prepare(store, event, tool, selection, project, root):
    target = tool.get("subagent_type")
    if target not in V1 and target not in PRODUCT_INTENTS:
        raise ValueError("use a qualified routing droid for this project's specialist assignment")
    if set(tool) - {"subagent_type", "description", "prompt"}:
        raise ValueError("portable dispatch requires a new Task with its declared model")
    prompt = tool.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("native Task requires a packet")
    known = baseline(root, CORE / "definitions")
    native = resolve(known, target + "@1")
    intent = PRODUCT_INTENTS[target] if target in PRODUCT_INTENTS else V1[target][1]
    if target == "routing-local-flint":
        intent = "tooling"
    complexity = "complex" if target == "routing-local-complex-code" else "routine"
    if prompt.startswith("Product intent: "):
        header, _, prompt = prompt.partition("\n")
        match = re.fullmatch(r"Product intent: ([a-z][a-z0-9-]*) (routine|complex)", header)
        if not match or not prompt.strip():
            raise ValueError("invalid product intent header or missing work packet")
        if match[1] != intent:
            raise ValueError("use the droid for the requested product intent")
        complexity = match[2]
    # Preserve the native caller's permission ceiling and data destination.
    task = {"intent": intent, "complexity": complexity, "capabilities": native["capabilities"], "permissions": native["permissions"]}
    parent = session_key(event)
    request_key = hashlib.sha256(json.dumps([parent, target, complexity, prompt]).encode()).hexdigest()
    record = store.submit(selection["scope"], selection["definitions"], task,
                          request_key=request_key, assignment=parent + "-" + str(uuid.uuid4()))
    token = record["assignment"]
    catalog = record["selection"]["definitions"]
    while record["status"] == "running":
        selected = record["selected"]
        try:
            verify_bindings(catalog, [selected["profile"]], root, project)
            if native["provider"] != selected["provider"]:
                raise ValueError("native request cannot change between on-device and cloud inference")
            if (selected["target"] == "routing-classifier") != (target == "routing-classifier"):
                raise ValueError("classifier accepts generic routing signals only")
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            # Nothing has been dispatched yet. Only pre-admitted fleet members may
            # be tried. A queued or blocked record ends this bounded search.
            record = store.retry(token, record["attempt"])
            if record["status"] == "blocked":
                raise ValueError(f"native candidate unavailable: {error}; {record['reason']}") from error
            continue
        marker = f"product/{token}/{record['attempt']}"
        body = charter_text(record) + "\n\nWork packet\n" + prompt
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": {
            "description": marker, "subagent_type": selected["target"], "prompt": body}}}
    if record["status"] == "queued":
        raise ValueError("routing capacity is occupied; retry the identical Task packet after active work returns")
    raise ValueError(f"routing {record['reason']}; correct eligibility before retrying")


def handle(event, root=ROOT):
    if not state_path().exists():
        return {}
    hook = event.get("hook_event_name")
    if hook == "SubagentStop":
        marker = re.fullmatch(r"product/([a-f0-9]{24}-[a-f0-9-]{36})/([1-9][0-9]*)",
                              str(event.get("task_name", "")))
        if marker and marker[1].startswith(session_key(event) + "-"):
            store = open_store()
            record = store.inspect(marker[1])
            if record["scope"] != scope(event.get("cwd")):
                raise ValueError("native completion belongs to a different project")
            if event.get("task_error") or not event.get("task_result"):
                store.abandon(marker[1], int(marker[2]))
            else:
                store.finish(marker[1], int(marker[2]))
        return {}
    if hook != "PreToolUse" or event.get("tool_name") != "Task":
        return {}
    tool = event.get("tool_input")
    if not isinstance(tool, dict):
        raise ValueError("missing native Task input")
    # These two Factory-owned validators have their own qualified serial hook.
    if tool.get("subagent_type") in {"scrutiny-feature-reviewer", "user-testing-flow-validator"}:
        return {}
    name = scope(event.get("cwd"))
    store = open_store()
    selection = store.selection(name)
    return prepare(store, event, tool, selection, Path(event["cwd"]).resolve(), root) if selection else {}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    migration = sub.add_parser("migrate-v1", help="print catalog from a v1 source or installed package")
    migration.add_argument("--plugin-root", type=Path, default=ROOT)
    activate = sub.add_parser("select", help="admit a catalog and activate the pair for this physical directory")
    activate.add_argument("project", type=Path)
    activate.add_argument("--catalog", type=Path)
    activate.add_argument("--fleet")
    activate.add_argument("--router")
    activate.add_argument("--expected-revision", type=int)
    sub.add_parser("hook")
    args = cli.parse_args()
    try:
        if args.command == "migrate-v1":
            output = validate(baseline(args.plugin_root, CORE / "definitions"))
        elif args.command == "select":
            output = compact(select(open_store(), args.project.resolve(strict=True),
                                    read_json(args.catalog) if args.catalog else None,
                                    args.fleet, args.router, args.expected_revision))
        else:
            output = handle(json.load(sys.stdin))
        print(json.dumps(output, sort_keys=True))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, sqlite3.Error) as error:
        cli.exit(2, f"Factory product routing: {error}\n")


if __name__ == "__main__":
    main()
