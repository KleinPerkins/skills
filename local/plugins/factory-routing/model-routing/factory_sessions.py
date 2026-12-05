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

from store import private_database


PRODUCT_MARKER = re.compile(r"product/([a-f0-9]{24}-[a-f0-9-]{36})/([1-9][0-9]*)")
VALIDATION_MARKER = re.compile(r"factory-validation/[0-9a-f-]{36}")


def validation_dispatch(path, scope, parent, tool):
    """Record a single-child dispatch for the Mission validation slot."""
    private_database(path)
    marker = "factory-validation/" + str(uuid.uuid4())
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS validators (marker TEXT PRIMARY KEY, scope TEXT, "
                   "parent TEXT, target TEXT, child TEXT, finished INTEGER NOT NULL, fingerprint TEXT NOT NULL)")
        fingerprint = hashlib.sha256(json.dumps(tool, sort_keys=True).encode()).hexdigest()
        db.execute("INSERT INTO validators VALUES (?,?,?,?,NULL,0,?)",
                   (marker, scope, parent, tool["subagent_type"], fingerprint))
    return marker


def validation_fingerprint(path, scope, parent, marker):
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        record = db.execute("SELECT fingerprint FROM validators WHERE marker=? AND scope=? AND parent=?",
                            (marker, scope, parent)).fetchone()
    if record is None:
        raise ValueError("missing original Mission validator call")
    return record[0]


def check_validation(path, scope, parent, marker, *, target=None, child=None, finish=False):
    if not VALIDATION_MARKER.fullmatch(marker):
        raise ValueError("missing native Mission validator dispatch receipt")
    private_database(path)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        if finish:
            result = db.execute("UPDATE validators SET finished=1 WHERE marker=? AND scope=? AND parent=?",
                                (marker, scope, parent))
        else:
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


def pinned_dispatch(db, scope, sid, title):
    """Remember the first routed target and marker, independent of later display titles."""
    db.execute("CREATE TABLE IF NOT EXISTS child_dispatch (scope TEXT, sid TEXT, target TEXT, marker TEXT, "
               "PRIMARY KEY (scope,sid))")
    if isinstance(title, str):
        target, _, marker = title.partition(": ")
        target = target.lower()
        if (re.fullmatch(r"[a-z][a-z0-9-]{0,79}", target)
                and (PRODUCT_MARKER.fullmatch(marker) or VALIDATION_MARKER.fullmatch(marker))):
            db.execute("INSERT OR IGNORE INTO child_dispatch VALUES (?,?,?,?)", (scope, sid, target, marker))
    return db.execute("SELECT target,marker FROM child_dispatch WHERE scope=? AND sid=?",
                      (scope, sid)).fetchone() or ("", "")


def read_pinned_header(db, scope, sid, stream):
    header = json.loads(stream.readline(64 * 1024))
    if header.get("type") != "session_start" or header.get("id") != sid:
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
    header["dispatch"] = (pinned_dispatch(db, scope, sid, header.get("title"))
                          if header.get("callingSessionId") else ("", ""))
    return header


def session_header(database, scope, sid, path):
    private_database(database)
    with native_file(path) as stream, closing(sqlite3.connect(database, timeout=5)) as db, db:
        return read_pinned_header(db, scope, sid, stream)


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
        if learn and transcript:
            native = native_path(sid, transcript)
            if native.exists():
                with native_file(native) as stream:
                    read_pinned_header(db, scope, sid, stream)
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
    with native_file(settings) as stream:
        saved = json.load(stream)
    locks = {"linked-chatgpt": "openai", "lm-studio": "generic-chat-completion-api",
             "deepseek": "generic-chat-completion-api"}
    if saved.get("model") != selected["model"] or saved.get("providerLock") != locks[selected["provider"]]:
        raise ValueError("executing Factory child model or provider differs from its assignment")


def verify_return(path, scope, parent, marker, selected):
    """Check the local records for a child, including one that used no tools."""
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
        header = session_header(path, scope, sid, transcript)
        target, task = header.get("dispatch", ("", ""))
        if task == marker:
            if (header.get("type") != "session_start" or header.get("id") != sid
                    or header.get("callingSessionId") != parent or not header.get("callingToolUseId")
                    or scope != "factory:" + str(Path(header.get("cwd", "")).resolve(strict=True))
                    or target != selected["target"]):
                raise ValueError("returned child differs from its assigned native identity")
            matches.append(transcript)
    if len(matches) != 1:
        raise ValueError("expected exactly one registered Factory child for the returned assignment")
    verify_child_model(matches[0], selected)
