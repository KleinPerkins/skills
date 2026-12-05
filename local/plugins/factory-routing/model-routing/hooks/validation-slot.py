#!/usr/bin/env python3
"""Serialize Factory's foreground Mission validation Task calls."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


VALIDATORS = {"scrutiny-feature-reviewer", "user-testing-flow-validator"}


def slot_path(session_id):
    root = Path(tempfile.gettempdir()) / f"factory-routing-validation-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("validation slot directory must be private to the current user")
    return root / hashlib.sha256(session_id.encode()).hexdigest()


def exchange(path, fingerprint, *, release):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+") as slot:
        fcntl.flock(slot, fcntl.LOCK_EX)
        current = slot.read(65)
        if (release and current == fingerprint) or (not release and not current):
            slot.seek(0)
            slot.write("" if release else fingerprint)
            slot.truncate()
            return True
    return False


def handle(event):
    tool = event.get("tool_input")
    hook = event.get("hook_event_name")
    if (hook not in {"PreToolUse", "PostToolUse"} or event.get("tool_name") != "Task"
            or not isinstance(tool, dict) or tool.get("subagent_type") not in VALIDATORS):
        return
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        raise ValueError("Factory omitted the validator session ID")
    fingerprint = hashlib.sha256(json.dumps(tool, sort_keys=True).encode()).hexdigest()
    path = slot_path(session)
    # Direct Task calls by a Mission worker are foreground. A successful
    # PostToolUse means the admitted call returned. Cancellation does not
    # release by time alone, and a native validator retry gets a new session.
    if hook == "PostToolUse":
        description = str(tool.get("description", ""))
        if description.startswith("factory-validation/"):
            # Factory supplies the rewritten input on return. Recover the
            # original call fingerprint from the adapter's recorded dispatch.
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from product_route import scope, state_path
            from factory_sessions import validation_fingerprint
            if state_path().is_file():
                from routing import open_store
                project_scope = scope(event.get("cwd"))
                if open_store().selection(project_scope):
                    fingerprint = validation_fingerprint(state_path().with_name("factory-session-origins.sqlite3"),
                                                         project_scope, session, description)
        exchange(path, fingerprint, release=True)
        return
    # Factory gathers pre-hooks for the whole batch. Waiting here would
    # prevent the admitted call from starting and deadlock both calls.
    if not exchange(path, fingerprint, release=False):
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "Factory is running another validation task. After receiving its report, "
                "retry this deferred Task by itself. Run one validation Task per message "
                "and wait for each report before synthesis."
            ),
        }}


def main():
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise ValueError("invalid Factory hook input")
        output = handle(event)
    except (OSError, ValueError) as error:
        print(f"Factory validation task blocked: {error}", file=sys.stderr)
        return 2
    print(json.dumps(output or {}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
