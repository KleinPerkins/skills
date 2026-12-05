"""Record Factory-reported session origins separately from portable assignments."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from store import private_database


def native_path(sid, transcript):
    path = Path(transcript or "")
    sessions = (Path.home() / ".factory/sessions").resolve(strict=True)
    if (not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f-]{36}", sid)
            or not path.is_absolute() or path.name != sid + ".jsonl"
            or path.is_symlink() or not path.parent.resolve(strict=True).is_relative_to(sessions)):
        raise ValueError("unable to verify native session path")
    return path


def origin(path, scope, sid, *, learn=False, parent=None, transcript=None):
    if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f-]{36}", sid):
        raise ValueError("Factory session identifier is missing or invalid")
    if parent is not None and (not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f-]{36}", parent) or parent == sid):
        raise ValueError("invalid parent in Factory session start")
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS origins (scope TEXT, sid TEXT, parent TEXT, PRIMARY KEY (scope,sid))")
        if learn:
            db.execute("INSERT OR IGNORE INTO origins VALUES (?,?,?)", (scope, sid, parent))
        row = db.execute("SELECT parent FROM origins WHERE scope=? AND sid=?", (scope, sid)).fetchone()
        if row is None:
            raise ValueError("Factory session origin is unknown; resume the session or submit an ordinary assignment")
        if learn and row[0] != parent:
            raise ValueError("conflicting native session origin")
        if learn and parent:
            child = str(native_path(sid, transcript))
            db.execute("CREATE TABLE IF NOT EXISTS transcripts (scope TEXT, sid TEXT, path TEXT, PRIMARY KEY (scope,sid))")
            db.execute("INSERT OR IGNORE INTO transcripts VALUES (?,?,?)", (scope, sid, child))
            saved = db.execute("SELECT path FROM transcripts WHERE scope=? AND sid=?", (scope, sid)).fetchone()
            if saved[0] != child:
                raise ValueError("conflicting native child transcript")
        return row[0]


def verify_child_model(path, selected):
    settings = path.with_suffix(".settings.json")
    if settings.is_symlink() or not settings.is_file():
        raise ValueError("missing native child model settings")
    saved = json.loads(settings.read_bytes())
    locks = {"linked-chatgpt": "openai", "lm-studio": "generic-chat-completion-api"}
    if saved.get("model") != selected["model"] or saved.get("providerLock") != locks[selected["provider"]]:
        raise ValueError("executing Factory child model or provider differs from its assignment")


def verify_return(path, scope, parent, marker, selected):
    """A response-only child may finish without ever making a tool call."""
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        has_transcripts = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='transcripts'").fetchone()
        rows = db.execute("SELECT o.sid,t.path FROM origins o JOIN transcripts t USING(scope,sid) "
                          "WHERE o.scope=? AND o.parent=?", (scope, parent)).fetchall() if has_transcripts else []
    matches = []
    for sid, raw in rows:
        transcript = native_path(sid, raw)
        if not transcript.is_file():
            continue
        with transcript.open("rb") as stream:
            header = json.loads(stream.readline(64 * 1024))
        target, _, task = str(header.get("title", "")).partition(": ")
        if task == marker:
            if (header.get("type") != "session_start" or header.get("id") != sid
                    or header.get("callingSessionId") != parent or not header.get("callingToolUseId")
                    or scope != "factory:" + str(Path(header.get("cwd", "")).resolve(strict=True))
                    or target.lower() != selected["target"]):
                raise ValueError("returned child differs from its assigned native identity")
            matches.append(transcript)
    if len(matches) != 1:
        raise ValueError("expected exactly one registered Factory child for the returned assignment")
    verify_child_model(matches[0], selected)
