"""Recoverable, research-only work ledger; no browser or approval authority.

Payloads contain normalized local fixtures, not page text or private identities.
The public engine is responsible for its narrower sanitized input boundary.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
import math
import sqlite3
import time
import uuid

from flights.storage import StorageError


class LedgerError(Exception):
    """A payload-free refusal suitable for the public engine."""


def _json(value, *, bounded=False):
    def check(item, depth=0):
        if depth > 32:
            raise LedgerError("invalid JSON payload")
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise LedgerError("invalid JSON payload")
                check(child, depth + 1)
        elif type(item) is list:
            for child in item:
                check(child, depth + 1)
        elif item is not None and type(item) not in (str, int, float, bool):
            raise LedgerError("invalid JSON payload")
    check(value)
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if bounded and len(encoded.encode("utf-8")) > 1_048_576:
            raise LedgerError("payload exceeds local limit")
        return encoded
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise LedgerError("invalid JSON payload") from None


def _text(value):
    if type(value) is not str or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
        raise LedgerError("invalid text field")
    return value


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise LedgerError("invalid integer field")
    return value


def _fields(payload, required=(), optional=()):
    if type(payload) is not dict or not set(required) <= payload.keys() or payload.keys() - set(required) - set(optional):
        raise LedgerError("invalid operation payload")


def _id():
    return uuid.uuid4().hex


_IDENTITY = {"source", "market", "date_pair", "journey_shape", "party", "cabin", "query_variant"}


def _identity(value):
    _fields(value, _IDENTITY)
    result = dict(value)
    for key in _IDENTITY - {"date_pair", "party"}:
        _text(value[key])
    dates = value["date_pair"]
    if type(dates) is not list or not 1 <= len(dates) <= 2:
        raise LedgerError("invalid task dates")
    try:
        parsed = [date.fromisoformat(day) for day in dates]
        if any(day.isoformat() != raw for day, raw in zip(parsed, dates)) or parsed != sorted(parsed):
            raise ValueError
    except (ValueError, TypeError):
        raise LedgerError("invalid task dates") from None
    party = value["party"]
    if type(party) is not list or not 1 <= len(party) <= 50:
        raise LedgerError("invalid task party")
    party = [_text(member) for member in party]
    if len(set(party)) != len(party):
        raise LedgerError("invalid task party")
    result["party"] = sorted(party)
    return result


def _tasks(values):
    if type(values) is not list or len(values) > 1000:
        raise LedgerError("invalid task list")
    return sorted({_json(_identity(value)) for value in values})


def _observation(value):
    _fields(value, ("outcome",), ("offers", "reason"))
    if value["outcome"] not in ("ok", "partial", "blocked", "failed"):
        raise LedgerError("invalid observation outcome")
    if "reason" in value:
        _text(value["reason"])
    offers = value.get("offers", [])
    if type(offers) is not list or len(offers) > 1000:
        raise LedgerError("invalid offer list")
    keys = set()
    for offer in offers:
        _fields(offer, ("offer_key", "seller", "currency", "total_minor"), ("expires_at", "conditional", "suppressed"))
        key = _text(offer["offer_key"])
        _text(offer["seller"])
        currency = offer["currency"]
        if type(currency) is not str or len(currency) != 3 or not currency.isascii() or not currency.isalpha() or not currency.isupper():
            raise LedgerError("invalid currency unit")
        _integer(offer["total_minor"], 0, 2**63 - 1)
        if "expires_at" in offer:
            _integer(offer["expires_at"], 0, 2**53 - 1)
        for flag in ("conditional", "suppressed"):
            if flag in offer and type(offer[flag]) is not bool:
                raise LedgerError("invalid offer flag")
        if key in keys:
            raise LedgerError("duplicate offer key")
        keys.add(key)
    return value


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS ledger_meta (version INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ledger_runs (run_id TEXT PRIMARY KEY REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, status TEXT NOT NULL, expires_at INTEGER NOT NULL, generation INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ledger_plans (run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, payload TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(run_id,revision))",
    "CREATE TABLE IF NOT EXISTS ledger_requests (request_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, envelope TEXT NOT NULL, result TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ledger_tasks (task_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, identity TEXT NOT NULL, state TEXT NOT NULL, lease_id TEXT, lease_expires_at INTEGER, UNIQUE(run_id,revision,identity))",
    "CREATE TABLE IF NOT EXISTS ledger_observations (observation_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, task_id TEXT NOT NULL REFERENCES ledger_tasks(task_id) ON DELETE CASCADE, revision INTEGER NOT NULL, lease_id TEXT NOT NULL, payload TEXT NOT NULL, children TEXT NOT NULL, result TEXT NOT NULL, observed_at INTEGER NOT NULL, UNIQUE(task_id,revision))",
    "CREATE TABLE IF NOT EXISTS ledger_snapshots (snapshot_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, generation INTEGER NOT NULL, signature TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(run_id,revision,generation,signature))",
    "CREATE TABLE IF NOT EXISTS ledger_cursors (cursor TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, snapshot_id TEXT NOT NULL REFERENCES ledger_snapshots(snapshot_id) ON DELETE CASCADE, offset INTEGER NOT NULL, UNIQUE(snapshot_id,offset))",
    "CREATE TABLE IF NOT EXISTS ledger_decisions (decision_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, generation INTEGER NOT NULL, snapshot_id TEXT NOT NULL REFERENCES ledger_snapshots(snapshot_id) ON DELETE CASCADE, offer_id TEXT NOT NULL, offer_revision INTEGER NOT NULL, created_at INTEGER NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ledger_task_queue ON ledger_tasks(run_id,revision,state,identity)",
)


class Ledger:
    """One atomic operation per immutable request ID, on an open Storage."""

    def __init__(self, store, clock=time.time):
        self.store = store
        self.clock = clock
        try:
            with store.transaction() as db:
                db.execute(_SCHEMA[0])
                versions = db.execute("SELECT version FROM ledger_meta").fetchall()
                if versions and versions != [(1,)]:
                    raise LedgerError("unsupported ledger schema")
                if not versions:
                    db.execute("INSERT INTO ledger_meta VALUES (1)")
                for statement in _SCHEMA[1:]:
                    db.execute(statement)
        except (sqlite3.Error, StorageError):
            raise LedgerError("ledger could not be opened safely") from None

    def execute(self, operation, request_id, run_id, revision, payload):
        """Return a result dict or refuse without including submitted values."""
        if type(operation) is not str or operation not in {"plan", "next", "observe", "compare", "select", "cancel"}:
            raise LedgerError("unsupported ledger operation")
        _text(request_id)
        _text(run_id)
        _integer(revision, 1, 2**31 - 1)
        if type(payload) is not dict:
            raise LedgerError("invalid operation payload")
        envelope = _json({"operation": operation, "run_id": run_id, "revision": revision, "payload": payload}, bounded=True)
        now = self.clock()
        if type(now) not in (int, float) or not 0 <= now <= 2**53 - 1 or not math.isfinite(now):
            raise LedgerError("invalid ledger clock")
        now = int(now)
        try:
            with self.store.transaction() as db:
                run = db.execute("SELECT revision,status,expires_at,generation FROM ledger_runs WHERE run_id=?", (run_id,)).fetchone()
                if run and revision < run[0]:
                    raise LedgerError("stale run revision")
                cached = db.execute("SELECT envelope,result FROM ledger_requests WHERE request_id=?", (request_id,)).fetchone()
                if cached and cached[0] != envelope:
                    raise LedgerError("request identifier already used")
                if run and operation != "cancel":
                    if run[1] != "active":
                        raise LedgerError("run is cancelled")
                    if run[2] <= now:
                        raise LedgerError("run is expired")
                if cached:
                    # A replay never renews an expired lease or reauthorizes a choice.
                    if operation == "select":
                        self._selection_current(db, run_id, revision, payload, run, now)
                    return json.loads(cached[1])
                if operation == "plan":
                    result = self._plan(db, run_id, revision, payload, run, now)
                else:
                    if not run:
                        raise LedgerError("unknown run")
                    if revision != run[0]:
                        raise LedgerError("stale run revision")
                    result = getattr(self, "_" + operation)(db, run_id, revision, payload, run, now)
                db.execute("INSERT INTO ledger_requests VALUES (?,?,?,?)", (request_id, run_id, envelope, _json(result)))
                return result
        except (sqlite3.Error, StorageError):
            raise LedgerError("ledger operation could not be completed safely") from None

    def _plan(self, db, run_id, revision, payload, run, now):
        _fields(payload, ("request", "policy_revision", "tasks"), ("expires_in",))
        if type(payload["request"]) is not dict:
            raise LedgerError("invalid trip request")
        _text(payload["policy_revision"])
        identities = _tasks(payload["tasks"])
        ttl = _integer(payload.get("expires_in", 2592000), 1, 2592000)
        existing = db.execute("SELECT payload FROM ledger_plans WHERE run_id=? AND revision=?", (run_id, revision)).fetchone()
        if existing:
            if existing[0] != _json(payload):
                raise LedgerError("request revision is immutable")
            task_ids = [db.execute("SELECT task_id FROM ledger_tasks WHERE run_id=? AND revision=? AND identity=?", (run_id, revision, identity)).fetchone()[0] for identity in identities]
            return dict(run_id=run_id, revision=revision, status="active", task_ids=task_ids, task_count=len(task_ids), expires_at=run[2])
        if revision != (run[0] + 1 if run else 1):
            raise LedgerError("invalid next run revision")
        if not run:
            db.execute("INSERT OR IGNORE INTO storage_runs(id,created_at) VALUES (?,?)", (run_id, now))
            db.execute("INSERT INTO ledger_runs VALUES (?,?, 'active',?,0)", (run_id, revision, now + ttl))
        else:
            db.execute("UPDATE ledger_tasks SET state='cancelled',lease_id=NULL,lease_expires_at=NULL WHERE run_id=? AND state IN ('pending','leased')", (run_id,))
            db.execute("UPDATE ledger_runs SET revision=?,expires_at=?,generation=generation+1 WHERE run_id=?", (revision, now + ttl, run_id))
        db.execute("INSERT INTO ledger_plans VALUES (?,?,?,?)", (run_id, revision, _json(payload), now))
        task_ids = self._enqueue(db, run_id, revision, identities)
        return dict(run_id=run_id, revision=revision, status="active", task_ids=task_ids, task_count=len(task_ids), expires_at=now + ttl)

    @staticmethod
    def _enqueue(db, run_id, revision, identities):
        ids = []
        for identity in identities:
            row = db.execute("SELECT task_id FROM ledger_tasks WHERE run_id=? AND revision=? AND identity=?", (run_id, revision, identity)).fetchone()
            if row:
                ids.append(row[0])
            else:
                task_id = _id()
                db.execute("INSERT INTO ledger_tasks VALUES (?,?,?,?, 'pending',NULL,NULL)", (task_id, run_id, revision, identity))
                ids.append(task_id)
        return ids

    def _next(self, db, run_id, revision, payload, run, now):
        _fields(payload, (), ("limit", "lease_seconds"))
        limit = _integer(payload.get("limit", 1), 1, 20)
        seconds = _integer(payload.get("lease_seconds", 60), 1, 300)
        db.execute("UPDATE ledger_tasks SET state='pending',lease_id=NULL,lease_expires_at=NULL WHERE run_id=? AND revision=? AND state='leased' AND lease_expires_at<=?", (run_id, revision, now))
        tasks = []
        for task_id, identity in db.execute("SELECT task_id,identity FROM ledger_tasks WHERE run_id=? AND revision=? AND state='pending' ORDER BY identity LIMIT ?", (run_id, revision, limit)).fetchall():
            lease_id = _id()
            expires_at = min(now + seconds, run[2])
            db.execute("UPDATE ledger_tasks SET state='leased',lease_id=?,lease_expires_at=? WHERE task_id=?", (lease_id, expires_at, task_id))
            tasks.append(dict(task_id=task_id, identity=json.loads(identity), lease_id=lease_id, lease_expires_at=expires_at))
        remaining = db.execute("SELECT COUNT(*) FROM ledger_tasks WHERE run_id=? AND revision=? AND state IN ('pending','leased')", (run_id, revision)).fetchone()[0]
        return dict(run_id=run_id, revision=revision, tasks=tasks, remaining=remaining)

    def _observe(self, db, run_id, revision, payload, run, now):
        _fields(payload, ("task_id", "lease_id", "observation_revision", "observation"), ("children",))
        task_id = _text(payload["task_id"])
        lease_id = _text(payload["lease_id"])
        observation_revision = _integer(payload["observation_revision"], 1, 2**31 - 1)
        observation = _json(_observation(payload["observation"]))
        children = _tasks(payload.get("children", []))
        row = db.execute("SELECT state,lease_id,lease_expires_at FROM ledger_tasks WHERE task_id=? AND run_id=? AND revision=?", (task_id, run_id, revision)).fetchone()
        if not row:
            raise LedgerError("unknown task")
        previous = db.execute("SELECT lease_id,payload,children,result FROM ledger_observations WHERE task_id=? AND revision=?", (task_id, observation_revision)).fetchone()
        if previous:
            if previous[:3] != (lease_id, observation, _json(children)):
                raise LedgerError("observation revision is immutable")
            return json.loads(previous[3])
        if row[0] != "leased" or row[1] != lease_id or row[2] <= now:
            raise LedgerError("task lease is stale")
        observation_id = _id()
        child_ids = self._enqueue(db, run_id, revision, children)
        result = dict(task_id=task_id, observation_id=observation_id, observation_revision=observation_revision, child_task_ids=child_ids, completed=True)
        db.execute("INSERT INTO ledger_observations VALUES (?,?,?,?,?,?,?,?,?)", (observation_id, run_id, task_id, observation_revision, lease_id, observation, _json(children), _json(result), now))
        db.execute("UPDATE ledger_tasks SET state='completed' WHERE task_id=?", (task_id,))
        db.execute("UPDATE ledger_runs SET generation=generation+1 WHERE run_id=?", (run_id,))
        return result

    def _view(self, db, run_id, revision, now):
        rows = []
        task_order = {}
        total, completed, unresolved = 0, 0, 0
        # Completion and its observation commit together; a completed task
        # cannot be leased again within this revision.
        records = db.execute("""
            SELECT t.task_id, t.identity, t.state, o.observation_id, o.revision, o.payload, o.observed_at
            FROM ledger_tasks t LEFT JOIN ledger_observations o ON o.task_id=t.task_id
            WHERE t.run_id=? AND t.revision=? ORDER BY t.identity
        """, (run_id, revision))
        for task_id, identity, state, observation_id, offer_revision, encoded, observed_at in records:
            task_order[task_id] = identity
            total += 1
            if state != "completed":
                unresolved += 1
                continue
            completed += 1
            source = json.loads(identity)["source"]
            observation = json.loads(encoded)
            if observation["outcome"] != "ok":
                unresolved += 1
            for offer in observation.get("offers", []):
                # The persisted observation ID plus offer key identifies one quote;
                # no amount/identity-based merging can erase distinct seller options.
                offer_id = uuid.uuid5(uuid.UUID(observation_id), offer["offer_key"]).hex
                expires_at = offer.get("expires_at")
                rows.append(dict(offer_id=offer_id, offer_revision=offer_revision, task_id=task_id, observation_id=observation_id, source=source, offer_key=offer["offer_key"], seller=offer["seller"], currency=offer["currency"], total_minor=offer["total_minor"], expires_at=expires_at, conditional=offer.get("conditional", False), suppressed=offer.get("suppressed", False), expired=expires_at is not None and expires_at <= now, observed_at=observed_at))
        # Currencies are separate comparison groups, never converted or summed.
        rows.sort(key=lambda row: (row["currency"], row["expired"], row["conditional"], row["total_minor"], row["seller"], row["source"], row["offer_key"], task_order[row["task_id"]]))
        coverage = dict(total=total, completed=completed, pending=total - completed, unresolved=unresolved, conditional=sum(row["conditional"] for row in rows), suppressed=sum(row["suppressed"] for row in rows))
        signature = hashlib.sha256(_json(dict(rows=rows, coverage=coverage)).encode()).hexdigest()
        return rows, coverage, signature

    def _snapshot(self, db, run_id, revision, run, now, snapshot_id=None):
        rows, coverage, signature = self._view(db, run_id, revision, now)
        if snapshot_id is not None:
            _text(snapshot_id)
            record = db.execute("SELECT revision,generation,signature,payload FROM ledger_snapshots WHERE snapshot_id=? AND run_id=?", (snapshot_id, run_id)).fetchone()
            if not record or record[:3] != (revision, run[3], signature):
                raise LedgerError("snapshot is stale; refresh comparison")
            return json.loads(record[3])
        previous = db.execute("SELECT payload FROM ledger_snapshots WHERE run_id=? AND revision=? AND generation=? AND signature=?", (run_id, revision, run[3], signature)).fetchone()
        if previous:
            return json.loads(previous[0])
        snapshot_id = _id()
        snapshot = dict(snapshot_id=snapshot_id, revision=revision, as_of=now, coverage=coverage, rows=rows, research_only=True)
        db.execute("INSERT INTO ledger_snapshots VALUES (?,?,?,?,?,?)", (snapshot_id, run_id, revision, run[3], signature, _json(snapshot)))
        return snapshot

    def _compare(self, db, run_id, revision, payload, run, now):
        _fields(payload, (), ("snapshot_id", "cursor", "limit"))
        limit = _integer(payload.get("limit", 25), 1, 100)
        offset = 0
        snapshot_id = payload.get("snapshot_id")
        if "snapshot_id" in payload:
            _text(snapshot_id)
        if "cursor" in payload:
            cursor = _text(payload["cursor"])
            record = db.execute("SELECT snapshot_id,offset FROM ledger_cursors WHERE cursor=? AND run_id=?", (cursor, run_id)).fetchone()
            if not record or snapshot_id is not None and record[0] != snapshot_id:
                raise LedgerError("cursor does not match snapshot")
            snapshot_id, offset = record
        snapshot = self._snapshot(db, run_id, revision, run, now, snapshot_id)
        visible = [row for row in snapshot["rows"] if not row["suppressed"]]
        next_cursor = None
        if offset + limit < len(visible):
            position = offset + limit
            record = db.execute("SELECT cursor FROM ledger_cursors WHERE snapshot_id=? AND offset=?", (snapshot["snapshot_id"], position)).fetchone()
            next_cursor = record[0] if record else _id()
            if not record:
                db.execute("INSERT INTO ledger_cursors VALUES (?,?,?,?)", (next_cursor, run_id, snapshot["snapshot_id"], position))
        result = dict(snapshot)
        result.update(rows=visible[offset:offset + limit], total=len(visible), hidden_count=len(snapshot["rows"]) - len(visible), next_cursor=next_cursor)
        return result

    def _selection_current(self, db, run_id, revision, payload, run, now):
        _fields(payload, ("snapshot_id", "offer_id", "offer_revision"))
        _text(payload["snapshot_id"])
        _text(payload["offer_id"])
        _integer(payload["offer_revision"], 1, 2**31 - 1)
        snapshot = self._snapshot(db, run_id, revision, run, now, payload["snapshot_id"])
        for row in snapshot["rows"]:
            if row["offer_id"] == payload["offer_id"] and row["offer_revision"] == payload["offer_revision"]:
                if row["expired"] or row["suppressed"]:
                    raise LedgerError("offer is not selectable")
                return row
        raise LedgerError("offer does not match snapshot revision")

    def _select(self, db, run_id, revision, payload, run, now):
        self._selection_current(db, run_id, revision, payload, run, now)
        decision_id = _id()
        db.execute("INSERT INTO ledger_decisions VALUES (?,?,?,?,?,?,?,?)", (decision_id, run_id, revision, run[3], payload["snapshot_id"], payload["offer_id"], payload["offer_revision"], now))
        return dict(decision_id=decision_id, snapshot_id=payload["snapshot_id"], offer_id=payload["offer_id"], offer_revision=payload["offer_revision"], research_only=True, authority="none")

    def _cancel(self, db, run_id, revision, payload, run, now):
        _fields(payload)
        db.execute("UPDATE ledger_runs SET status='cancelled',generation=generation+1 WHERE run_id=? AND status!='cancelled'", (run_id,))
        db.execute("UPDATE ledger_tasks SET state='cancelled',lease_id=NULL,lease_expires_at=NULL WHERE run_id=? AND state IN ('pending','leased')", (run_id,))
        return dict(run_id=run_id, revision=revision, status="cancelled")
