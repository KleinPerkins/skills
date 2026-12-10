"""Atomic operator selections and capacity reservations; no provider execution.

The caller must confirm a recoverable dispatch failure before retrying a running
assignment. ``attempt`` is a compare-and-swap generation, including queue polls.
Reservations have no timeout: finish or explicit handoff releases them, so a
slow provider can never silently overlap a replacement.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import uuid

from catalog import choose_slot, resolve, validate, validate_pair


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _name(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{label} must be a nonempty string of at most 256 characters")


def _expected(value, actual, label):
    if type(value) is not int or value != actual:
        raise ValueError(f"stale {label}: expected {actual}")


def private_database(path):
    directory = Path(path).parent.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid()
            or directory.st_mode & 0o077):
        raise ValueError("routing state needs a private directory owned by this user")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        info = os.lstat(path)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError("store must be a private, singly linked regular file owned by this user")
    else:
        os.close(fd)


class Store:
    def __init__(self, path):
        self.path = str(Path(path).absolute())
        if str(path) == ":memory:":
            raise ValueError("store requires an explicit persistent file")
        private_database(self.path)
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS catalogs (digest TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS reservations (id TEXT PRIMARY KEY, resource TEXT NOT NULL, fleet TEXT NOT NULL, resource_limit INTEGER NOT NULL, fleet_limit INTEGER NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS reservations_resource ON reservations(resource)")
            db.execute("CREATE INDEX IF NOT EXISTS reservations_fleet ON reservations(fleet)")
            db.execute("CREATE TABLE IF NOT EXISTS selections (scope TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS assignments (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS open_requests (key TEXT PRIMARY KEY, assignment TEXT UNIQUE NOT NULL)")

    @contextmanager
    def _transaction(self, *, read_only=False):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _get(db, table, key, value):
        row = db.execute(f"SELECT value FROM {table} WHERE {key} = ?", (value,)).fetchone()
        if row is None:
            return None
        record = json.loads(row[0])
        selection = record if table == "selections" else record["selection"]
        catalog = db.execute("SELECT value FROM catalogs WHERE digest = ?",
                             (selection["definitions_digest"],)).fetchone()
        if catalog is None:
            raise ValueError("missing pinned catalog")
        selection["definitions"] = json.loads(catalog[0])
        return record

    @staticmethod
    def _compact_selection(selection):
        return {key: value for key, value in selection.items() if key != "definitions"}

    def _save(self, db, record):
        compact = dict(record, selection=self._compact_selection(record["selection"]))
        db.execute("INSERT INTO assignments VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET value=excluded.value",
                   (record["assignment"], _json(compact)))
        db.execute("DELETE FROM reservations WHERE id = ?", (record["assignment"],))
        if record["status"] not in {"queued", "running"}:
            db.execute("DELETE FROM open_requests WHERE assignment = ?", (record["assignment"],))
        if record["status"] == "running":
            candidate = record["selected"]
            fleet = record["selection"]["fleet"]
            fleet_limit = record["selection"]["definitions"]["fleets"][fleet]["limit"]
            db.execute("INSERT INTO reservations VALUES (?, ?, ?, ?, ?)",
                       (record["assignment"], candidate["resource"], fleet,
                        candidate["resource_limit"], fleet_limit))

    def selection(self, scope):
        _name(scope, "scope")
        with self._transaction(read_only=True) as db:
            return self._get(db, "selections", "scope", scope)

    def active_catalog(self, scope):
        selection = self.selection(scope)
        return selection["definitions"] if selection else None

    def assignment_catalog(self, assignment):
        return self.inspect(assignment)["selection"]["definitions"]

    def select(self, scope, catalog, *, fleet=None, router=None, expected_revision=None,
               fleet_limits=None):
        _name(scope, "scope")
        validate(catalog)
        snapshot = json.loads(_json(catalog))
        digest = _digest(snapshot)
        with self._transaction() as db:
            previous = self._get(db, "selections", "scope", scope)
            revision = previous["revision"] if previous else 0
            if expected_revision is not None:
                _expected(expected_revision, revision, "selection revision")
            if previous and digest != previous["definitions_digest"] and (fleet is None or router is None):
                raise ValueError("changed definitions require explicit fleet and router together")
            fleet = fleet if fleet is not None else previous["fleet"] if previous else None
            router = router if router is not None else previous["router"] if previous else None
            validate_pair(snapshot, fleet, router)
            record = dict(scope=scope, fleet=fleet, router=router, revision=revision + 1,
                          definitions_digest=digest, definitions=snapshot)
            if fleet_limits is not None:
                if not scope.endswith(":machine") or fleet not in fleet_limits:
                    raise ValueError("machine fleet selection needs an active concurrency limit")
                for ref, limit in fleet_limits.items():
                    row = snapshot["fleets"].get(ref)
                    if row is None or type(limit) is not int or not 1 <= limit <= row["limit"]:
                        raise ValueError("invalid machine fleet concurrency")
                record["fleet_limits"] = fleet_limits
            db.execute("INSERT OR IGNORE INTO catalogs VALUES (?, ?)", (digest, _json(snapshot)))
            db.execute("INSERT INTO selections VALUES (?, ?) ON CONFLICT(scope) DO UPDATE SET value=excluded.value",
                       (scope, _json(self._compact_selection(record))))
            return record

    def inspect(self, assignment):
        _name(assignment, "assignment")
        with self._transaction(read_only=True) as db:
            record = self._get(db, "assignments", "id", assignment)
            if record is None:
                raise ValueError("unknown assignment")
            return record

    def active(self, scope):
        """List outstanding reservations so an interrupted caller can reconcile."""
        with self._transaction(read_only=True) as db:
            rows = db.execute("SELECT a.value FROM reservations r JOIN assignments a ON a.id = r.id")
            result = []
            for (value,) in rows:
                record = json.loads(value)
                if record["scope"] == scope:
                    result.append({k: record[k] for k in ("assignment", "attempt", "slot", "selected")})
            return result

    @staticmethod
    def _request(scope, catalog, task):
        return _digest(dict(scope=scope, definitions=catalog, task=task))

    def begin(self, scope, catalog, task, *, assignment=None):
        _name(scope, "scope")
        assignment = str(uuid.uuid4()) if assignment is None else assignment
        _name(assignment, "assignment")
        validate(catalog)
        with self._transaction() as db:
            return self._begin(db, scope, catalog, task, assignment)

    def _begin(self, db, scope, catalog, task, assignment, *, selection_scope=None):
        selection = self._get(db, "selections", "scope", selection_scope or scope)
        if selection_scope is not None and selection:
            catalog = selection["definitions"]
        request = self._request(scope, catalog, task)
        existing = self._get(db, "assignments", "id", assignment)
        if existing:
            if existing["request_digest"] != request:
                raise ValueError("assignment id already belongs to a different request")
            return existing
        if selection is None:
            raise ValueError("no active selection for scope")
        if _digest(catalog) != selection["definitions_digest"]:
            raise ValueError("catalog differs from active selection; explicitly select it first")
        snapshot = selection["definitions"]
        slot = choose_slot(snapshot, selection["router"], task)
        candidates = []
        if slot is not None:
            for ref in snapshot["fleets"][selection["fleet"]]["slots"][slot]["members"]:
                profile = resolve(snapshot, ref)
                if (set(task["capabilities"]) <= set(profile["capabilities"])
                        and set(profile["permissions"]) <= set(task["permissions"])):
                    candidates.append(profile)
        record = dict(assignment=assignment, scope=scope, status="queued", attempt=1,
                      selected=None, selection=selection, slot=slot, task=task,
                      request_digest=request, candidates=candidates, candidate_index=0, history=[])
        self._claim(db, record)
        self._save(db, record)
        # Return the same JSON-only structure as inspect(), isolated from caller mutation.
        return json.loads(_json(record))

    def submit(self, scope, catalog, task, *, request_key, assignment, selection_scope=None):
        """Resume a queued request's original selection, or admit a new packet once."""
        _name(scope, "scope")
        _name(request_key, "request key")
        _name(assignment, "assignment")
        if selection_scope is None:
            validate(catalog)
        key = _digest([scope, request_key])
        with self._transaction() as db:
            pending = db.execute("SELECT assignment FROM open_requests WHERE key = ?", (key,)).fetchone()
            if pending:
                record = self._get(db, "assignments", "id", pending[0])
                if record["task"] != task:
                    raise ValueError("request key belongs to a different task")
                if record["status"] != "queued":
                    raise ValueError("this request is already running")
                self._history(record, "capacity-recheck")
                record["attempt"] += 1
                self._claim(db, record)
                self._save(db, record)
                return record
            record = self._begin(db, scope, catalog, task, assignment, selection_scope=selection_scope)
            if record["status"] in {"running", "queued"}:
                db.execute("INSERT INTO open_requests VALUES (?, ?)", (key, assignment))
            return record

    def _claim(self, db, record):
        index = record["candidate_index"]
        if index >= len(record["candidates"]):
            record.update(status="blocked", selected=None,
                          reason="no-eligible-candidate" if not record["candidates"] else "fallbacks-exhausted")
            return
        candidate = record["candidates"][index]
        fleet = record["selection"]["fleet"]
        fleet_limit = record["selection"]["definitions"]["fleets"][fleet]["limit"]
        resource_count, active_resource_limit = db.execute(
            "SELECT COUNT(*), MIN(resource_limit) FROM reservations WHERE resource = ? AND id != ?",
            (candidate["resource"], record["assignment"])).fetchone()
        fleet_count, active_fleet_limit = db.execute(
            "SELECT COUNT(*), MIN(fleet_limit) FROM reservations WHERE fleet = ? AND id != ?",
            (fleet, record["assignment"])).fetchone()
        # Lower limits in either old or new pinned snapshots are respected.
        resource_limit = min(candidate["resource_limit"], active_resource_limit or candidate["resource_limit"])
        fleet_limit = min(fleet_limit, active_fleet_limit or fleet_limit)
        # The current machine limit governs admission even for a pinned retry.
        # Count legacy Factory reservations too, so activating a selector cannot open a second pool.
        namespace, separator, _ = record["scope"].partition(":")
        machine = self._get(db, "selections", "scope", namespace + ":machine") if separator else None
        at_machine_limit = False
        if machine and "fleet_limits" in machine:
            prefix = namespace + ":"
            machine_count, = db.execute(
                "SELECT COUNT(*) FROM reservations r JOIN assignments a ON a.id = r.id "
                "WHERE r.id != ? AND substr(json_extract(a.value, '$.scope'), 1, ?) = ?",
                (record["assignment"], len(prefix), prefix)).fetchone()
            at_machine_limit = machine_count >= machine["fleet_limits"][machine["fleet"]]
        if resource_count >= resource_limit or fleet_count >= fleet_limit or at_machine_limit:
            record.update(status="queued", selected=None, reason="capacity")
        else:
            record.update(status="running", selected=candidate, reason=None)

    def _guard(self, db, assignment, expected_attempt, *, allow_terminal=False):
        _name(assignment, "assignment")
        record = self._get(db, "assignments", "id", assignment)
        if record is None:
            raise ValueError("unknown assignment")
        _expected(expected_attempt, record["attempt"], "attempt")
        if not allow_terminal and record["status"] in ("finished", "handed-off", "abandoned"):
            raise ValueError("assignment is terminal")
        return record

    @staticmethod
    def _history(record, outcome):
        record["history"].append(dict(attempt=record["attempt"],
                                      selected=record["selected"]["profile"] if record["selected"] else None,
                                      status=record["status"], outcome=outcome))

    def retry(self, assignment, expected_attempt):
        with self._transaction() as db:
            record = self._guard(db, assignment, expected_attempt)
            if record["status"] == "blocked":
                raise ValueError("blocked assignment has no remaining candidate")
            self._history(record, "recoverable-failure" if record["status"] == "running" else "capacity-recheck")
            if record["status"] == "running":
                record["candidate_index"] += 1
            record["attempt"] += 1
            self._claim(db, record)
            self._save(db, record)
            return record

    def _terminal(self, assignment, expected_attempt, status, *, report_source=None, observed_effort=None):
        with self._transaction() as db:
            record = self._guard(db, assignment, expected_attempt, allow_terminal=True)
            if record["status"] == status:
                return record
            if record["status"] in ("finished", "handed-off", "abandoned"):
                raise ValueError("assignment is already terminal with a different outcome")
            if record["status"] != "running":
                if report_source is not None:
                    raise ValueError("only a running assignment can accept a stop report")
                if status == "finished":
                    raise ValueError("only a running assignment can finish successfully")
            self._history(record, status)
            record["status"] = status
            if report_source is not None:
                record["progress"] = {"schema": "product-routing-progress/v1", "source": report_source,
                                      "outcome": status}
                if observed_effort is not None:
                    record["observed_reasoning_effort"] = observed_effort
            self._save(db, record)
            return record

    def finish(self, assignment, expected_attempt):
        return self._terminal(assignment, expected_attempt, "finished")

    def abandon(self, assignment, expected_attempt):
        """Release only after the caller confirms the dispatched packet stopped."""
        return self._terminal(assignment, expected_attempt, "abandoned")

    def report_stop(self, assignment, expected_attempt, *, source, succeeded, observed_effort=None):
        """Record a harness report as local progress and release routing capacity."""
        _name(source, "report source")
        if type(succeeded) is not bool:
            raise ValueError("reported outcome must be a boolean")
        if observed_effort is not None:
            _name(observed_effort, "reported reasoning effort")
        status = "finished" if succeeded else "abandoned"
        return self._terminal(assignment, expected_attempt, status, report_source=source,
                              observed_effort=observed_effort)

    def handoff(self, assignment, expected_attempt, catalog, task):
        validate(catalog)
        with self._transaction() as db:
            old = self._guard(db, assignment, expected_attempt, allow_terminal=True)
            request = self._request(old["scope"], catalog, task)
            if old["status"] == "handed-off" and old.get("handoff_request") == request:
                return self._get(db, "assignments", "id", old["successor"])
            if old["status"] in ("finished", "handed-off", "abandoned"):
                raise ValueError("assignment is terminal")
            new_id = str(uuid.uuid4())
            self._history(old, "explicit-handoff")
            old.update(status="handed-off", successor=new_id, handoff_request=request)
            self._save(db, old)
            selection_scope = old["selection"]["scope"]
            new = self._begin(db, old["scope"], catalog, task, new_id,
                              selection_scope=selection_scope if selection_scope != old["scope"] else None)
            if new["status"] == "blocked":
                raise ValueError("handoff has no eligible candidate; prior work preserved")
            new["predecessor"] = assignment
            self._save(db, new)
            return new
