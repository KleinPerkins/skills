"""Record Factory-reported session origins separately from portable assignments."""
from contextlib import closing
import json
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import uuid

from factory_models import check_deepseek_binding
from store import private_database


PRODUCT_MARKER = re.compile(r"product/([a-f0-9]{24}-[a-f0-9-]{36})/([1-9][0-9]*)")
VALIDATION_MARKER = re.compile(r"factory-validation/[0-9a-f-]{36}")


def validation_dispatch(path, scope, parent, tool, use_id):
    """Record a single-child dispatch for the Mission validation slot."""
    private_database(path)
    marker = "factory-validation/" + str(uuid.uuid4())
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS validators (marker TEXT PRIMARY KEY, scope TEXT, "
                   "parent TEXT, target TEXT, child TEXT, finished INTEGER NOT NULL, fingerprint TEXT NOT NULL)")
        fingerprint = hashlib.sha256(json.dumps(tool, sort_keys=True).encode()).hexdigest()
        db.execute("INSERT INTO validators VALUES (?,?,?,?,NULL,0,?)",
                   (marker, scope, parent, tool["subagent_type"], fingerprint))
        save_dispatch(db, scope, parent, use_id, tool["subagent_type"], marker)
    return marker


def stop_outcome(event):
    """Recognize an explicit outcome from Factory's cooperative stop report."""
    error, result = event.get("task_error"), event.get("task_result")
    if isinstance(error, str) and error.strip():
        return False
    if isinstance(result, str) and result.strip():
        return True
    return None


def finish_validation(path, scope, parent, marker):
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        record = db.execute("SELECT target, child, finished, fingerprint FROM validators "
                            "WHERE marker=? AND scope=? AND parent=?", (marker, scope, parent)).fetchone()
        if record is None:
            raise ValueError("missing original Mission validator call")
        target, bound, finished, fingerprint = record
        if finished:
            return None
        child = returned_child(path, scope, parent, marker, target).stem
        if bound is not None and bound != child:
            raise ValueError("returned Mission validator differs from its bound child")
        result = db.execute("UPDATE validators SET child=?, finished=1 WHERE marker=? AND scope=? AND parent=? "
                            "AND finished=0 AND (child IS NULL OR child=?)", (child, marker, scope, parent, child))
        return fingerprint if result.rowcount == 1 else None


def check_validation(path, scope, parent, marker, *, target, child):
    if not VALIDATION_MARKER.fullmatch(marker):
        raise ValueError("missing native Mission validator dispatch receipt")
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        result = db.execute("UPDATE validators SET child=? WHERE marker=? AND scope=? AND parent=? "
                            "AND target=? AND finished=0 AND (child IS NULL OR child=?)",
                            (child, marker, scope, parent, target, child))
        if result.rowcount != 1:
            raise ValueError("native Mission validator differs from its recorded dispatch")


def native_path(sid, transcript):
    path = Path(transcript or "")
    sessions = (Path.home() / ".factory/sessions").resolve(strict=True)
    if (not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f-]{36}", sid)
            or not path.is_absolute() or path.name != sid + ".jsonl"
            or path.is_symlink() or not path.parent.resolve(strict=True).is_relative_to(sessions)):
        raise ValueError("unable to verify native session path")
    return path


def native_file(path):
    home = Path.home()
    relative = path.relative_to(home)
    if relative.parts[:2] != (".factory", "sessions") or ".." in relative.parts:
        raise ValueError("native session file is outside the Factory session directory")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    parent = os.open(home, flags)
    try:
        for name in (*relative.parts[:-1], None):
            directory = os.fstat(parent)
            if directory.st_uid != os.getuid() or directory.st_mode & 0o022:
                raise ValueError("native session directory must be owned by the user and protected from other writers")
            if name is not None:
                child = os.open(name, flags, dir_fd=parent)
                os.close(parent)
                parent = child
        fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    stream = os.fdopen(fd, "rb")
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o022):
        stream.close()
        raise ValueError("native session data must be a singly linked file owned by the user")
    return stream


def recent_assistant_calls(stream):
    end = stream.seek(0, os.SEEK_END)
    start = stream.seek(max(0, end - 2 * 1024 * 1024))
    tail = stream.read(end - start)
    lines = tail.splitlines()
    for line in reversed(lines[1:] if start else lines):
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict) or row.get("type") != "message":
            continue
        message = row.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        yield [item for item in content if isinstance(item, dict) and item.get("type") == "tool_use"]


def task_use_id(parent, transcript, tool):
    """Match Factory's original Task input in the latest local call record."""
    with native_file(native_path(parent, transcript)) as stream:
        for calls in recent_assistant_calls(stream):
            tasks = [item for item in calls if item.get("name") == "Task"]
            if tasks:
                matches = [item.get("id") for item in tasks if item.get("input") == tool]
                if len(matches) == 1 and isinstance(matches[0], str) and 0 < len(matches[0]) <= 256:
                    return matches[0]
                break
    raise ValueError("expected one matching Task in the latest Factory launch record")


def read_dispatch(db, scope, parent, use_id):
    db.execute("CREATE TABLE IF NOT EXISTS task_dispatches (scope TEXT, parent TEXT, use_id TEXT, "
               "target TEXT, marker TEXT, PRIMARY KEY (scope,parent,use_id))")
    return db.execute("SELECT target,marker FROM task_dispatches WHERE scope=? AND parent=? AND use_id=?",
                      (scope, parent, use_id)).fetchone()


def save_dispatch(db, scope, parent, use_id, target, marker):
    if read_dispatch(db, scope, parent, use_id) is not None:
        raise ValueError("Factory Task already has a routing dispatch")
    db.execute("INSERT INTO task_dispatches VALUES (?,?,?,?,?)", (scope, parent, use_id, target, marker))


def record_dispatch(path, scope, parent, use_id, target, marker):
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        save_dispatch(db, scope, parent, use_id, target, marker)


def read_pinned_header(db, scope, sid, stream):
    """Compare local routing records for consistency within the same cooperative harness."""
    header = json.loads(stream.readline(64 * 1024))
    if not isinstance(header, dict) or header.get("type") != "session_start" or header.get("id") != sid:
        raise ValueError("native session identity differs from its header")
    # Factory rewrites an active transcript via atomic replacement. Its
    # session identity outlives the inode and a user-editable display title.
    keys = ("id", "cwd", "callingSessionId", "callingToolUseId", "owner", "organizationId", "hostId")
    digest = hashlib.sha256(json.dumps([header.get(key) for key in keys], sort_keys=True).encode()).hexdigest()
    db.execute("CREATE TABLE IF NOT EXISTS session_headers (scope TEXT, sid TEXT, digest TEXT, PRIMARY KEY (scope,sid))")
    db.execute("INSERT OR IGNORE INTO session_headers VALUES (?,?,?)", (scope, sid, digest))
    saved = db.execute("SELECT digest FROM session_headers WHERE scope=? AND sid=?", (scope, sid)).fetchone()
    if saved[0] != digest:
        raise ValueError("native session identity changed after registration")
    dispatch = read_dispatch(db, scope, header.get("callingSessionId"), header.get("callingToolUseId"))
    header["dispatch"] = dispatch or ("", "")
    return header


def ensure_regular_prompts(db):
    db.execute("CREATE TABLE IF NOT EXISTS regular_prompts (scope TEXT, sid TEXT, PRIMARY KEY (scope,sid))")


def regular_prompt_seen(db, scope, sid, *, record=False):
    ensure_regular_prompts(db)
    if record:
        db.execute("INSERT OR IGNORE INTO regular_prompts VALUES (?,?)", (scope, sid))
        return True
    return db.execute("SELECT 1 FROM regular_prompts WHERE scope=? AND sid=?", (scope, sid)).fetchone() is not None


def session_header(database, scope, sid, path):
    private_database(database)
    with native_file(path) as stream, closing(sqlite3.connect(database, timeout=5)) as db, db:
        header = read_pinned_header(db, scope, sid, stream)
        # This flag belongs to routing state. Always overwrite any native field with the same name.
        header["regular_prompt_seen"] = bool(header.get("callingSessionId")) and regular_prompt_seen(db, scope, sid)
        return header


def check_origin_header(scope, parent, header):
    use_id = header.get("callingToolUseId")
    cwd = Path(header.get("cwd") or "")
    if (not cwd.is_absolute() or not cwd.is_dir() or scope != "factory:" + str(cwd.resolve(strict=True))
            or header.get("callingSessionId") != parent
            or (use_id is not None and (not parent or not isinstance(use_id, str) or not 0 < len(use_id) <= 256))):
        raise ValueError("Factory origin disagrees with its local session header")


def recorded_workstream_spawn(db, scope, parent, child_header, transcript):
    """Recognize an exact local SpawnAgent call before admitting the regular prompt."""
    use_id = child_header["callingToolUseId"]
    parent_path = native_path(parent, transcript.with_name(parent + ".jsonl"))
    with native_file(parent_path) as stream:
        header = read_pinned_header(db, scope, parent, stream)
        check_origin_header(scope, header.get("callingSessionId"), header)
        if any(header.get(key) != child_header.get(key) for key in ("owner", "organizationId", "hostId")):
            return False
        matches = [item.get("name") for calls in recent_assistant_calls(stream) for item in calls
                   if item.get("id") == use_id]
    # Script calls can have a suffix. Compare the full ID recorded by Factory.
    return matches == ["SpawnAgent"]


def origin(path, scope, sid, *, learn=False, parent=None, transcript=None, user_prompt=False):
    if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f-]{36}", sid):
        raise ValueError("Factory session identifier is missing or invalid")
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS origins (scope TEXT, sid TEXT, parent TEXT, PRIMARY KEY (scope,sid))")
        if learn:
            native = native_path(sid, transcript)
            header = None
            if native.exists():
                with native_file(native) as stream:
                    header = read_pinned_header(db, scope, sid, stream)
                if user_prompt:
                    parent = header.get("callingSessionId")
            if parent is not None and (not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f-]{36}", parent) or parent == sid):
                raise ValueError("invalid parent in Factory session start")
            if header is not None:
                check_origin_header(scope, parent, header)
                if user_prompt and header.get("callingToolUseId") is not None:
                    if header["dispatch"] != ("", ""):
                        raise ValueError("Factory Task child cannot register a regular prompt")
                    if (not regular_prompt_seen(db, scope, sid)
                            and not recorded_workstream_spawn(db, scope, parent, header, native)):
                        raise ValueError("Factory child requires a verified SpawnAgent to register a regular prompt")
            db.execute("INSERT OR IGNORE INTO origins VALUES (?,?,?)", (scope, sid, parent))
        row = db.execute("SELECT parent FROM origins WHERE scope=? AND sid=?", (scope, sid)).fetchone()
        if row is None:
            raise ValueError("Factory session origin is unknown; resume the session or submit an ordinary assignment")
        if learn and row[0] != parent:
            raise ValueError("conflicting native session origin")
        if learn and parent:
            child = str(native)
            db.execute("CREATE TABLE IF NOT EXISTS transcripts (scope TEXT, sid TEXT, path TEXT, PRIMARY KEY (scope,sid))")
            db.execute("INSERT OR IGNORE INTO transcripts VALUES (?,?,?)", (scope, sid, child))
            saved = db.execute("SELECT path FROM transcripts WHERE scope=? AND sid=?", (scope, sid)).fetchone()
            if saved[0] != child:
                raise ValueError("conflicting native child transcript")
            if user_prompt:
                regular_prompt_seen(db, scope, sid, record=True)
        return row[0]


def verify_child_model(path, selected):
    settings = path.with_suffix(".settings.json")
    if settings.is_symlink() or not settings.is_file():
        raise ValueError("missing native child model settings")
    with native_file(settings) as stream:
        saved = json.load(stream)
    provider = selected["provider"]
    if provider == "deepseek":
        # The local child settings report the alias and protocol, without the endpoint.
        _, expected_lock = check_deepseek_binding(selected["model"], Path.home() / ".factory/settings.json")
    else:
        expected_lock = {"linked-chatgpt": "openai", "lm-studio": "generic-chat-completion-api"}[provider]
    if (not isinstance(saved, dict) or saved.get("model") != selected["model"]
            or saved.get("providerLock") != expected_lock):
        raise ValueError("executing Factory child model or provider differs from its assignment")
    requested = selected.get("settings", {}).get("deployment", {}).get("reasoning_effort")
    actual = saved.get("reasoningEffort")
    if requested is not None and actual is not None:
        if actual != requested:
            raise ValueError("executing Factory child reasoning effort differs from its assignment")
        return actual
    return None


def returned_child(path, scope, parent, marker, expected_target):
    """Match the returned Task to one registered child, including a read-only result."""
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        has_transcripts = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='transcripts'").fetchone()
        ensure_regular_prompts(db)
        # A regular agent may launch its own Tasks. Its own transcript has
        # a regular prompt identity and is ineligible as a Task result.
        rows = db.execute("SELECT o.sid,t.path FROM origins o JOIN transcripts t USING(scope,sid) "
                          "LEFT JOIN regular_prompts r USING(scope,sid) "
                          "WHERE o.scope=? AND o.parent=? AND r.sid IS NULL",
                          (scope, parent)).fetchall() if has_transcripts else []
    matches = []
    for sid, raw in rows:
        transcript = native_path(sid, raw)
        if not transcript.is_file():
            continue
        header = session_header(path, scope, sid, transcript)
        target, task = header.get("dispatch", ("", ""))
        if task == marker:
            if (header.get("type") != "session_start" or header.get("id") != sid
                    or header.get("callingSessionId") != parent or not header.get("callingToolUseId")
                    or scope != "factory:" + str(Path(header.get("cwd", "")).resolve(strict=True))
                    or target != expected_target):
                raise ValueError("returned child differs from its assigned native identity")
            matches.append(transcript)
    if len(matches) != 1:
        raise ValueError("expected exactly one registered Factory child for the returned assignment")
    return matches[0]


def verify_return(path, scope, parent, marker, selected):
    child = returned_child(path, scope, parent, marker, selected["target"])
    return verify_child_model(child, selected)
