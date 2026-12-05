#!/usr/bin/env python3
"""Factory access to the portable catalog and scoped native Task assignments."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from factory_seed import CORE, PRODUCT_INTENTS, V1, baseline, default_selection, native_tools, product_droid
from catalog import parse_json, resolve, validate, validate_pair
from factory_models import LOCAL, host_models, native_runtime, native_script_call, verify_deepseek, verify_linked
from factory_sessions import (PRODUCT_MARKER, check_validation, native_path, origin, record_dispatch,
                              session_header, task_use_id, validation_dispatch, verify_child_model, verify_return)
from routing import open_store, state_path


PROGRESS_NOTICE = (
    "Factory hook reports and assignment status document routing and progress only. "
    "Use the repository's own process and evidence for protected review, merge, signing, and release."
)


def scope(directory):
    if not directory or not Path(directory).is_absolute() or not Path(directory).is_dir():
        raise ValueError("Factory requires an existing absolute project directory")
    return "factory:" + str(Path(directory).resolve(strict=True))


def cli_output(command):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=8, check=True)
    return result.stdout


def check_named_fleet(catalog, known, fleet):
    """Keep the published provider and capacity limits for the two named fleets."""
    if fleet not in {"factory-codex@1", "factory-local-first@1"}:
        return
    requested = catalog["fleets"][fleet]
    published = known["fleets"][fleet]
    if requested["limit"] > published["limit"]:
        raise ValueError(f"{fleet} cannot exceed its published concurrency limit")
    for slot, definition in requested["slots"].items():
        published_members = published["slots"].get(slot, {}).get("members", [])
        allowed = {resolve(known, member)["provider"] for member in published_members}
        if any(resolve(catalog, member)["provider"] not in allowed for member in definition["members"]):
            raise ValueError(f"{fleet} slot {slot} must use its published providers")


def verify_bindings(catalog, members, plugin_root, project, *, fleet=None):
    """Qualify the exact rendered targets this adapter is able to apply."""
    if not (plugin_root / "product-routing" / "runtime" / "routing.py").is_file():
        raise ValueError("select from the installed Factory plugin after the reviewed bootstrap; source supports migrate-v1 and offline catalog validation")
    known = baseline(plugin_root, plugin_root / "product-routing/definitions")
    check_named_fleet(catalog, known, fleet)
    profiles = [resolve(catalog, member) for member in sorted(set(members))]
    droid = native_runtime(cli_output)
    local_targets = {p["deployment"].split("@")[0] for p in profiles if p["provider"] == "lm-studio"}
    if local_targets - LOCAL.keys():
        raise ValueError("selected local deployment is unqualified")
    aliases = host_models(droid, Path.home() / ".factory/settings.json", cli_output,
                          sorted(local_targets)) if local_targets else {}
    inventories = {}
    for profile in profiles:
        target = profile["target"]
        if target + "@1" not in known["profiles"]:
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
        if target not in V1 and (plugin_root / "droids" / (target + ".md")).read_bytes() != product_droid(known, target):
            raise ValueError(f"rendered droid differs from the admitted product role for {target}")
        if expected["provider"] == "lm-studio":
            if aliases.get(profile["deployment"].split("@")[0]) != profile["model"]:
                raise ValueError(f"local model is unavailable for {target}")
        else:
            verify_provider = {"linked-chatgpt": verify_linked, "deepseek": verify_deepseek}[expected["provider"]]
            verify_provider(droid, profile["model"], profile["permissions"],
                            Path.home() / ".factory/settings.json", cli_output, inventories)
        # A workspace or personal droid may shadow a packaged native target.
        for parent in (project, *project.parents, Path.home()):
            shadow = parent / ".factory/droids" / (target + ".md")
            if shadow.is_symlink() or (shadow.exists() and shadow.read_bytes() != (plugin_root / "droids" / (target + ".md")).read_bytes()):
                raise ValueError(f"local droid shadows the packaged binding for {target}")


def select(store, project, catalog, fleet, router, expected, root=ROOT):
    name = scope(project)
    definitions = root / "product-routing/definitions"
    if not definitions.is_dir():
        raise ValueError("select from the installed Factory plugin after the reviewed bootstrap")
    current = store.selection(name)
    if catalog is None:
        catalog = current["definitions"] if current else baseline(root, definitions)
    initial = default_selection(definitions)
    fleet = fleet or (current or initial)["fleet"]
    router = router or (current or initial)["router"]
    validate_pair(catalog, fleet, router)
    members = {m for slot in catalog["fleets"][fleet]["slots"].values() for m in slot["members"]}
    verify_bindings(catalog, members, root, project, fleet=fleet)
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
    return (f"Product routing is active for this project with fleet {selection['fleet']}. "
            "Preserve native Mission approval, workers and "
            "validation, the Workstream regular-agent handoff, privacy limits and operator authority. "
            "The portable hook resolves each specialist Task using the active fleet. Use the matching product droid or a v1 droid for "
            "its usual job. To declare complexity, start its prompt with 'Product intent: <matching intent> "
            "<routine|complex>' on its own line. Use generic signals only for classification. Verify the actual child "
            "model and return the evidence to the caller. Available intents: "
            + ", ".join(sorted({r["intent"] for r in rules})) + ". " + PROGRESS_NOTICE)


def session_key(event):
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("missing Factory session ID")
    return hashlib.sha256(session.encode()).hexdigest()[:24]


def remember_origin(event):
    """Remember the harness's reported relationship for cooperative dispatch checks."""
    if not state_path().exists():
        return {}
    project_scope = scope(event.get("cwd"))
    if not open_store().selection(project_scope):
        return {}
    event_name = event.get("hook_event_name")
    parent = event.get("calling_session_id")
    # Factory never sends UserPromptSubmit inside a Task child. SessionStart
    # supplies the parent for a Task child, including a background launch.
    if event_name == "UserPromptSubmit" or (event_name == "SessionStart" and parent):
        origin(state_path().with_name("factory-session-origins.sqlite3"), project_scope, event.get("session_id"),
               learn=True, parent=parent if event_name == "SessionStart" else None,
               transcript=event.get("transcript_path"))
    return {}


def child_tool_guard(event):
    """Apply a local refusal or input rewrite within Factory's own permission checks."""
    if event.get("hook_event_name") != "PreToolUse" or not state_path().exists():
        return {}
    project_scope = scope(event.get("cwd"))
    store = open_store()
    if not store.selection(project_scope):
        return {}
    # Factory supplies the transcript path. Only its bounded session_start
    # record is needed; never read prompts, messages or tool results.
    sid = event.get("session_id", "")
    path = native_path(sid, event.get("transcript_path"))
    database = state_path().with_name("factory-session-origins.sqlite3")
    parent = origin(database, project_scope, sid)
    header = session_header(database, project_scope, sid, path)
    if header.get("type") != "session_start" or header.get("id") != sid or scope(header.get("cwd")) != project_scope:
        raise ValueError("native session identity differs from its header")
    if parent != header.get("callingSessionId") or (bool(parent) != bool(header.get("callingToolUseId"))):
        raise ValueError("Factory session header disagrees with its registered native origin")
    if not parent:
        return {}
    parent_key = session_key({"session_id": parent})
    target, marker = header["dispatch"]
    match = PRODUCT_MARKER.fullmatch(marker)
    if not match:
        if target not in {"scrutiny-feature-reviewer", "user-testing-flow-validator"}:
            raise ValueError("cannot identify this child of the active routing assignment")
        check_validation(database, project_scope, parent, marker, target=target, child=sid)
        return {}
    record = store.inspect(match[1])
    if (not match[1].startswith(parent_key + "-") or record["scope"] != project_scope
            or record["attempt"] != int(match[2]) or record["status"] != "running"
            or record["selected"]["target"] != target):
        raise ValueError("native child differs from its active assignment")
    verify_child_model(path, record["selected"])
    allowed = native_tools(record["selected"]["provider"], record["selected"]["permissions"])
    if event.get("tool_name") in allowed:
        return {}
    if event.get("tool_name") == "Script":
        translated = native_script_call(event.get("tool_input"), allowed)
        if translated:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": translated}}
        return {"decision": "block", "reason": "Use one permitted native call as text(await tools.Tool({\"key\":\"value\"})), with literal JSON arguments."}
    return {"decision": "block", "reason": "This tool is outside the selected product role's permissions."}


def prepare(store, event, tool, selection, project, root):
    target = tool.get("subagent_type")
    if target not in V1 and target not in PRODUCT_INTENTS:
        raise ValueError("use a qualified routing droid for this project's specialist assignment")
    if set(tool) - {"subagent_type", "description", "prompt"}:
        raise ValueError("portable dispatch requires a new Task with its declared model")
    prompt = tool.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("native Task requires a packet")
    known = baseline(root, root / "product-routing/definitions")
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
    use_id = task_use_id(event["session_id"], event.get("transcript_path"), tool)
    request_key = hashlib.sha256(json.dumps([parent, target, complexity, prompt]).encode()).hexdigest()
    record = store.submit(selection["scope"], selection["definitions"], task,
                          request_key=request_key, assignment=parent + "-" + str(uuid.uuid4()))
    token = record["assignment"]
    catalog = record["selection"]["definitions"]
    while record["status"] == "running":
        selected = record["selected"]
        try:
            verify_bindings(catalog, [selected["profile"]], root, project)
            fleet = record["selection"]["fleet"]
            explicitly_selected = (
                (fleet == "factory-codex@1" and selected["provider"] == "linked-chatgpt")
                or (fleet == "factory-local-first@1" and native["provider"] == "linked-chatgpt"
                    and selected["provider"] == "deepseek")
            )
            if native["provider"] != selected["provider"] and not explicitly_selected:
                raise ValueError("changing the native model provider requires explicit fleet selection")
            if (selected["role"] == "task-assessment@1") != (target == "routing-classifier"):
                raise ValueError("classifier accepts generic routing signals only")
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            # Nothing has been dispatched yet. Only pre-admitted fleet members may
            # be tried. A queued or blocked record ends this bounded search.
            record = store.retry(token, record["attempt"])
            if record["status"] == "blocked":
                raise ValueError(f"native candidate unavailable: {error}; {record['reason']}") from error
            continue
        marker = f"product/{token}/{record['attempt']}"
        try:
            record_dispatch(state_path().with_name("factory-session-origins.sqlite3"), record["scope"],
                            event["session_id"], use_id, selected["target"], marker)
        except (ValueError, OSError, sqlite3.Error):
            store.abandon(token, record["attempt"])
            raise
        body = (charter_text(record) + "\n" + PROGRESS_NOTICE
                + "\nIn Factory Script mode, submit one permitted native call per message "
                'using text(await tools.Tool({"key":"value"})) with literal JSON arguments.\n\nWork packet\n' + prompt)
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
        # Factory delivers SubagentStop to the parent, including when a
        # background child finishes. Its session_id belongs to that parent.
        # verify_return separately checks the registered child's own header
        # and settings. See https://docs.factory.com/harness/hooks#task-subagents.
        if str(event.get("task_name", "")).startswith("factory-validation/"):
            check_validation(state_path().with_name("factory-session-origins.sqlite3"), scope(event.get("cwd")),
                             event.get("session_id"), event["task_name"], finish=True)
            return {}
        marker = PRODUCT_MARKER.fullmatch(str(event.get("task_name", "")))
        if marker and marker[1].startswith(session_key(event) + "-"):
            store = open_store()
            record = store.inspect(marker[1])
            if record["scope"] != scope(event.get("cwd")):
                raise ValueError("native completion belongs to a different project")
            succeeded = not event.get("task_error") and bool(event.get("task_result"))
            if succeeded and record["status"] == "running":
                verify_return(state_path().with_name("factory-session-origins.sqlite3"),
                              record["scope"], event["session_id"], event["task_name"], record["selected"])
            store.report_stop(marker[1], int(marker[2]), source="factory-hook", succeeded=succeeded)
        return {}
    if hook != "PreToolUse" or event.get("tool_name") != "Task":
        return {}
    decision = child_tool_guard(event)
    if decision:
        return decision
    tool = event.get("tool_input")
    if not isinstance(tool, dict):
        raise ValueError("missing native Task input")
    name = scope(event.get("cwd"))
    store = open_store()
    selection = store.selection(name)
    # Factory owns these two validators' tools and Mission gate results. Bind
    # each native dispatch to one child while preserving v1's serial admission.
    target = tool.get("subagent_type")
    if target in {"scrutiny-feature-reviewer", "user-testing-flow-validator"}:
        if not selection:
            return {}
        use_id = task_use_id(event["session_id"], event.get("transcript_path"), tool)
        marker = validation_dispatch(state_path().with_name("factory-session-origins.sqlite3"),
                                     name, event["session_id"], tool, use_id)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                       "updatedInput": dict(tool, description=marker)}}
    return prepare(store, event, tool, selection, Path(event["cwd"]).resolve(), root) if selection else {}


@contextmanager
def private_catalog_directory(path):
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("catalog requires a private directory owned by this user")
        yield directory
    finally:
        os.close(directory)


def read_private_catalog(path):
    with private_catalog_directory(path) as directory:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise ValueError("catalog needs a private, singly linked regular file owned by this user")
            return parse_json(stream, path)


def export_catalog(catalog, path):
    if path is None:
        if any(row["provider"] == "lm-studio" and not row["model"].startswith("@model:")
               for row in catalog["deployments"].values()):
            raise ValueError("use --output to save a rendered Factory catalog in a private file")
        return catalog
    with private_catalog_directory(path) as directory:
        temporary = ".factory-catalog-" + uuid.uuid4().hex
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(catalog, stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        finally:
            os.unlink(temporary, dir_fd=directory)
    return {"saved": True}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    migration = sub.add_parser("migrate-v1", help="export catalog from a v1 source or installed package")
    migration.add_argument("--plugin-root", type=Path, default=ROOT)
    migration.add_argument("--output", type=Path, help="write a new private catalog file")
    activate = sub.add_parser("select", help="admit a catalog and activate the pair for this physical directory")
    activate.add_argument("project", type=Path)
    activate.add_argument("--catalog", type=Path)
    activate.add_argument("--fleet")
    activate.add_argument("--router")
    activate.add_argument("--expected-revision", type=int)
    sub.add_parser("hook")
    sub.add_parser("guard")
    sub.add_parser("origin")
    args = cli.parse_args()
    try:
        if args.command == "migrate-v1":
            output = export_catalog(validate(baseline(args.plugin_root, CORE / "definitions")), args.output)
        elif args.command == "select":
            catalog = read_private_catalog(args.catalog) if args.catalog else None
            output = compact(select(open_store(), args.project.resolve(strict=True), catalog,
                                    args.fleet, args.router, args.expected_revision))
        elif args.command == "origin":
            output = remember_origin(json.load(sys.stdin))
        elif args.command == "guard":
            output = child_tool_guard(json.load(sys.stdin))
        else:
            output = handle(json.load(sys.stdin))
        print(json.dumps(output, sort_keys=True))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, sqlite3.Error) as error:
        cli.exit(2, f"Factory product routing: {error}\n")


if __name__ == "__main__":
    main()
