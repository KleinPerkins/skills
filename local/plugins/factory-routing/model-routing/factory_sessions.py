"""Record Factory-reported session origins separately from portable assignments."""
from contextlib import closing
import re
import sqlite3

from store import private_database


def origin(path, scope, sid, *, learn=False, parent=None):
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
        return row[0]
