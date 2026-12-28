"""Revocable local watch state and private outbox; no scheduler or network access.

Only the trusted local watch surface may consume these private results. Readers
must independently check current site permission and generation on every call.
Notification callbacks receive an opaque identifier, never event details. Delivery
is at-least-once across an OS crash; recipients can deduplicate that identifier.
"""
from __future__ import annotations

import json
import uuid

from flights.storage import StorageError


DAY = 24 * 60 * 60
MAX_DELIVERY_ATTEMPTS = 5
_EVENT_KINDS = {"schedule", "equipment", "savings", "seats", "transfer", "cancellation"}
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS watch_meta (version INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS watch_watches (watch_id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE REFERENCES storage_runs(id) ON DELETE CASCADE, revision INTEGER NOT NULL, state TEXT NOT NULL, spec TEXT NOT NULL, created_at INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS watch_sources (source_id TEXT PRIMARY KEY, watch_id TEXT NOT NULL REFERENCES watch_watches(watch_id) ON DELETE CASCADE, source TEXT NOT NULL, next_at INTEGER NOT NULL, last_attempt INTEGER, last_success INTEGER, failures INTEGER NOT NULL DEFAULT 0, gap_since INTEGER, reason TEXT, last_gap TEXT)",
    "CREATE TABLE IF NOT EXISTS watch_states (watch_id TEXT NOT NULL REFERENCES watch_watches(watch_id) ON DELETE CASCADE, source_id TEXT NOT NULL REFERENCES watch_sources(source_id) ON DELETE CASCADE, event_key TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, transition INTEGER NOT NULL, PRIMARY KEY(watch_id,event_key,kind))",
    "CREATE TABLE IF NOT EXISTS watch_events (event_id TEXT PRIMARY KEY, watch_id TEXT NOT NULL REFERENCES watch_watches(watch_id) ON DELETE CASCADE, source_id TEXT NOT NULL REFERENCES watch_sources(source_id) ON DELETE CASCADE, revision INTEGER NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL, transition INTEGER NOT NULL, detail TEXT NOT NULL, created_at INTEGER NOT NULL, UNIQUE(watch_id,source_id,kind,transition))",
    "CREATE TABLE IF NOT EXISTS watch_outbox (event_id TEXT PRIMARY KEY REFERENCES watch_events(event_id) ON DELETE CASCADE, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at INTEGER NOT NULL, delivered_at INTEGER)",
    "CREATE INDEX IF NOT EXISTS watch_source_due ON watch_sources(watch_id,next_at)",
    "CREATE INDEX IF NOT EXISTS watch_outbox_due ON watch_outbox(state,next_at)",
)


class WatchLedgerError(ValueError):
    """A payload-free refusal, safe for a public error boundary."""


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise WatchLedgerError("invalid watch data") from None


def _text(value):
    if type(value) is not str or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
        raise WatchLedgerError("invalid watch text")
    return value


def _backoff(attempts):
    return min(300 * 2 ** min(max(attempts - 1, 0), 7), 6 * 60 * 60)


class WatchLedger:
    """Atomic transitions on an already-open, protected Storage instance.

    ``event_detector`` is an optional pure callback taking
    (spec, source, observation, now). Its validated private results have keys
    kind, state (active/recovered), detail. Absent it, only coverage is detected.
    """

    def __init__(self, store, event_detector=None):
        self.store = store
        self.event_detector = event_detector
        with store.transaction() as db:
            db.execute(_SCHEMA[0])
            versions = db.execute("SELECT version FROM watch_meta").fetchall()
            if versions and versions != [(1,)]:
                raise WatchLedgerError("unsupported watch schema")
            if not versions:
                db.execute("INSERT INTO watch_meta VALUES (1)")
            for statement in _SCHEMA[1:]:
                db.execute(statement)

    @staticmethod
    def _validate(spec):
        required = {"watch_id", "revision", "baseline", "scope", "policy_revision", "expires_at", "delivery", "legs", "events", "sources"}
        if type(spec) is not dict or set(spec) != required:
            raise WatchLedgerError("invalid watch specification")
        _text(spec["watch_id"])
        _text(spec["policy_revision"])
        if type(spec["revision"]) is not int or spec["revision"] != 1 or type(spec["baseline"]) is not dict:
            raise WatchLedgerError("invalid watch baseline")
        if spec["scope"] not in {"unbooked", "purchased"} or spec["delivery"] not in {"local", "notification"}:
            raise WatchLedgerError("invalid watch scope or delivery")
        if type(spec["expires_at"]) is not int or spec["expires_at"] < 0:
            raise WatchLedgerError("invalid watch expiry")
        if type(spec["events"]) is not list or not spec["events"] or any(type(kind) is not str or kind not in _EVENT_KINDS for kind in spec["events"]):
            raise WatchLedgerError("invalid watch events")
        if type(spec["legs"]) is not list or not 1 <= len(spec["legs"]) <= 100:
            raise WatchLedgerError("invalid watch legs")
        legs = set()
        for leg in spec["legs"]:
            if type(leg) is not dict or not {"id", "departure", "arrival", "origin", "destination", "flight", "date"} <= leg.keys():
                raise WatchLedgerError("invalid watch leg")
            for key in ("id", "origin", "destination", "flight", "date"):
                _text(leg[key])
            if leg["id"] in legs or any(type(leg[key]) is not int for key in ("departure", "arrival")) or not 0 <= leg["departure"] < leg["arrival"]:
                raise WatchLedgerError("invalid watch leg times")
            legs.add(leg["id"])
        if type(spec["sources"]) is not list or not 1 <= len(spec["sources"]) <= 100:
            raise WatchLedgerError("invalid watch sources")
        sources = set()
        for source in spec["sources"]:
            if type(source) is not dict or set(source) != {"site", "action", "leg", "access", "generation", "adapter"}:
                raise WatchLedgerError("invalid watch source")
            for key in ("site", "action", "leg", "adapter"):
                _text(source[key])
            if source["access"] not in {"public", "attended", "unavailable"} or source["leg"] not in legs or type(source["generation"]) is not int or source["generation"] < 0:
                raise WatchLedgerError("invalid watch source access")
            identity = _json(source)
            if identity in sources:
                raise WatchLedgerError("duplicate watch source")
            sources.add(identity)
        return _json(spec)

    def _get(self, db, watch_id):
        row = db.execute("SELECT revision,state,spec FROM watch_watches WHERE watch_id=?", (watch_id,)).fetchone()
        if row is None:
            return None
        spec = json.loads(row[2])
        spec["revision"] = row[0]
        return row[0], row[1], spec

    @staticmethod
    def _state(watch, now):
        revision, state, spec = watch
        if now >= min(spec["expires_at"], max(leg["arrival"] for leg in spec["legs"])):
            return "expired"
        if all(leg["departure"] <= now for leg in spec["legs"]):
            return "departed"
        return state

    def _eligible(self, db, watch_id, revision, source, now):
        watch = self._get(db, watch_id)
        return (watch is not None and watch[0] == revision and self._state(watch, now) == "active"
                and source["access"] == "public"
                and any(leg["id"] == source["leg"] and leg["departure"] > now for leg in watch[2]["legs"]))

    @staticmethod
    def _cadence(spec, source, now):
        departure = next(leg["departure"] for leg in spec["legs"] if leg["id"] == source["leg"])
        frequent = source["action"] in {"schedule", "equipment"} or set(spec["events"]) <= {"schedule", "equipment"}
        return 6 * 60 * 60 if frequent and departure - now <= 3 * DAY else DAY

    def enroll(self, spec):
        encoded = self._validate(spec)
        now = int(self.store.clock())
        with self.store.transaction() as db:
            existing = db.execute("SELECT spec FROM watch_watches WHERE watch_id=?", (spec["watch_id"],)).fetchone()
            if existing:
                if existing[0] != encoded:
                    raise WatchLedgerError("watch already enrolled with different specification")
            else:
                if self._state((1, "active", spec), now) != "active":
                    raise WatchLedgerError("watch has no future observation window")
                run_id = uuid.uuid4().hex
                expiry = min(spec["expires_at"], max(leg["arrival"] for leg in spec["legs"]))
                db.execute("INSERT INTO storage_runs VALUES (?,?,0,?,?)", (run_id, now, spec["watch_id"], expiry))
                db.execute("INSERT INTO watch_watches VALUES (?,?,1,'active',?,?)", (spec["watch_id"], run_id, encoded, now))
                for source in spec["sources"]:
                    source_id = uuid.uuid4().hex
                    db.execute("INSERT INTO watch_sources (source_id,watch_id,source,next_at) VALUES (?,?,?,?)", (source_id, spec["watch_id"], _json(source), now))
                    if source["access"] != "public":
                        reason = "attended_only" if source["access"] == "attended" else "unavailable"
                        self._gap(db, spec, source_id, now, reason, now)
        return self.status(spec["watch_id"])

    def _view(self, db, watch_id, now):
        watch = self._get(db, watch_id)
        if watch is None:
            raise WatchLedgerError("watch not found")
        sources = []
        for row in db.execute("SELECT source_id,source,next_at,last_attempt,last_success,failures,gap_since,reason,last_gap FROM watch_sources WHERE watch_id=? ORDER BY rowid", (watch_id,)):
            sources.append(dict(source_id=row[0], source=json.loads(row[1]), next_at=row[2], last_attempt=row[3], last_success=row[4], failures=row[5], gap_since=row[6], reason=row[7], last_gap=json.loads(row[8]) if row[8] else None))
        event_count = db.execute("SELECT count(*) FROM watch_events WHERE watch_id=?", (watch_id,)).fetchone()[0]
        outbox_count = db.execute("SELECT count(*) FROM watch_outbox o JOIN watch_events e USING(event_id) WHERE e.watch_id=?", (watch_id,)).fetchone()[0]
        events = [dict(event_id=row[0], source_id=row[1], revision=row[2], kind=row[3], state=row[4], transition=row[5], detail=json.loads(row[6]), created_at=row[7]) for row in db.execute("SELECT event_id,source_id,revision,kind,state,transition,detail,created_at FROM watch_events WHERE watch_id=? ORDER BY rowid DESC LIMIT 100", (watch_id,))]
        outbox = [dict(event_id=row[0], state=row[1], attempts=row[2], next_at=row[3], delivered_at=row[4]) for row in db.execute("SELECT o.event_id,o.state,o.attempts,o.next_at,o.delivered_at FROM watch_outbox o JOIN watch_events e USING(event_id) WHERE e.watch_id=? ORDER BY e.rowid DESC LIMIT 100", (watch_id,))]
        events.reverse()
        outbox.reverse()
        state = self._state(watch, now)
        return dict(watch_id=watch_id, revision=watch[0], state=state, spec=watch[2], sources=sources, events=events, outbox=outbox, event_count=event_count, outbox_count=outbox_count, manual_recheck=state == "active")

    def status(self, watch_id=None):
        now = int(self.store.clock())
        with self.store.transaction() as db:
            if watch_id is not None:
                return self._view(db, _text(watch_id), now)
            return {"watches": [self._view(db, row[0], now) for row in db.execute("SELECT watch_id FROM watch_watches ORDER BY created_at,watch_id").fetchall()]}

    def _change(self, watch_id, target):
        _text(watch_id)
        now = int(self.store.clock())
        with self.store.transaction() as db:
            watch = self._get(db, watch_id)
            if watch is None:
                raise WatchLedgerError("watch not found")
            if self._state(watch, now) in {"expired", "departed"}:
                raise WatchLedgerError("watch observation window ended")
            if watch[1] != target:
                db.execute("UPDATE watch_watches SET state=?,revision=revision+1 WHERE watch_id=?", (target, watch_id))
                db.execute("UPDATE watch_outbox SET state='cancelled' WHERE state IN ('pending','failed') AND event_id IN (SELECT event_id FROM watch_events WHERE watch_id=?)", (watch_id,))
                if target == "active":
                    db.execute("UPDATE watch_sources SET next_at=? WHERE watch_id=?", (now, watch_id))
        return self.status(watch_id)

    def pause(self, watch_id):
        return self._change(watch_id, "paused")

    def resume(self, watch_id):
        return self._change(watch_id, "active")

    def delete(self, watch_id):
        _text(watch_id)
        self.store.delete_watch(watch_id)
        return {"watch_id": watch_id, "state": "deleted"}

    def _transition(self, db, spec, source_id, kind, state, detail, now, *, savings_key=None):
        source = json.loads(db.execute("SELECT source FROM watch_sources WHERE source_id=?", (source_id,)).fetchone()[0])
        # Coverage is per-source; domain transitions are per affected leg, even
        # when independent public sources observe the same ongoing condition.
        event_key = "source:" + source_id if kind == "coverage" else "leg:" + source["leg"]
        if kind == 'savings' and savings_key:
            event_key += ':' + savings_key
        previous = db.execute("SELECT state,transition FROM watch_states WHERE watch_id=? AND event_key=? AND kind=?", (spec["watch_id"], event_key, kind)).fetchone()
        if (previous and previous[0] == state) or (previous is None and state == "recovered"):
            return
        transition = previous[1] + 1 if previous else 1
        if kind == 'savings':
            # Transition numbers share the source's outbox sequence, but
            # each flexible itinerary has its own active/recovered state.
            transition = db.execute('SELECT coalesce(max(transition),0)+1 FROM watch_events '
                                    'WHERE watch_id=? AND source_id=? AND kind=?',
                                    (spec['watch_id'],source_id,kind)).fetchone()[0]
        event_id = uuid.uuid4().hex
        db.execute("INSERT INTO watch_states VALUES (?,?,?,?,?,?) ON CONFLICT(watch_id,event_key,kind) DO UPDATE SET source_id=excluded.source_id,state=excluded.state,transition=excluded.transition", (spec["watch_id"], source_id, event_key, kind, state, transition))
        db.execute("INSERT INTO watch_events VALUES (?,?,?,?,?,?,?,?,?)", (event_id, spec["watch_id"], source_id, spec["revision"], kind, state, transition, _json(detail), now))
        if spec["delivery"] == "notification" and (kind != 'coverage' or source['access'] == 'public'):
            db.execute("INSERT INTO watch_outbox (event_id,state,next_at) VALUES (?,'pending',?)", (event_id, now))

    def _gap(self, db, spec, source_id, since, reason, now):
        db.execute("UPDATE watch_sources SET gap_since=COALESCE(gap_since,?),reason=? WHERE source_id=?", (since, reason, source_id))
        self._transition(db, spec, source_id, "coverage", "active", {"reason": reason, "since": since}, now)

    def _recover(self, db, spec, source_id, now):
        row = db.execute("SELECT gap_since,reason FROM watch_sources WHERE source_id=?", (source_id,)).fetchone()
        if row[0] is not None:
            detail = {"since": row[0], "until": now, "reason": row[1]}
            db.execute("UPDATE watch_sources SET last_gap=?,gap_since=NULL,reason=NULL WHERE source_id=?", (_json(detail), source_id))
            self._transition(db, spec, source_id, "coverage", "recovered", detail, now)

    def _detected(self, spec, source, observation, now):
        if self.event_detector is None:
            return []
        events = self.event_detector(spec, source, observation, now)
        if type(events) is not list or len(events) > len(_EVENT_KINDS):
            raise WatchLedgerError("invalid detected events")
        seen = set()
        for event in events:
            if type(event) is not dict or set(event) != {"kind", "state", "detail"}:
                raise WatchLedgerError("invalid detected event")
            if event["kind"] not in spec["events"] or event["kind"] in seen or event["state"] not in {"active", "recovered"} or type(event["detail"]) is not dict:
                raise WatchLedgerError("invalid detected transition")
            _json(event["detail"])
            seen.add(event["kind"])
        return events

    def record_attended(self, watch_id, revision, observed_at, changes, scope='comparison', *, savings_key=None):
        """Append locally confirmed comparison results without qualifying a feed."""
        now = int(self.store.clock())
        with self.store.transaction() as db:
            watch = self._get(db, watch_id)
            if not watch or watch[0] != revision or self._state(watch, now) != 'active':
                raise WatchLedgerError('watch changed during confirmation')
            spec = watch[2]
            db.execute('CREATE TABLE IF NOT EXISTS watch_reviews (watch_id TEXT NOT NULL '
                       'REFERENCES watch_watches(watch_id) ON DELETE CASCADE, scope TEXT NOT NULL, '
                       'observed_at INTEGER NOT NULL, PRIMARY KEY(watch_id,scope))')
            previous = db.execute('SELECT observed_at FROM watch_reviews WHERE watch_id=? AND scope=?',
                                  (watch_id,scope)).fetchone()
            if observed_at > now or (previous and previous[0] >= observed_at):
                raise WatchLedgerError('watch comparison must be newer')
            db.execute('INSERT OR REPLACE INTO watch_reviews VALUES (?,?,?)',(watch_id,scope,observed_at))
            sources = {}
            for ref, raw in db.execute('SELECT source_id,source FROM watch_sources WHERE watch_id=?',(watch_id,)):
                source = json.loads(raw)
                sources[source['leg'],source['action']] = ref
            for leg,event in changes:
                kind = event['kind']
                action = 'schedule' if kind == 'equipment' else kind
                ref = sources.get((leg,action))
                if (not ref or kind not in spec['events'] or event['state'] not in ('active','recovered')
                        or not any(item['id']==leg and item['departure']>now for item in spec['legs'])):
                    raise WatchLedgerError('event outside the watched scope')
                self._transition(db,spec,ref,kind,event['state'],event['detail'],now,savings_key=savings_key)
        return self.status(watch_id)

    def tick(self, read, notify, locked, watch_id=None, force=False):
        """Coalesce missed intervals; ``force`` requests one manual recheck.

        Force bypasses cadence/backoff, never pause, expiry, lock or source access.
        Callback failures persist generic coverage/delivery failures, not exception
        text. Storage-protection failures abort before any external callback.
        """
        if type(locked) is not bool or type(force) is not bool:
            raise WatchLedgerError("invalid tick controls")
        if watch_id is not None:
            _text(watch_id)
        with self.store.transaction() as db:
            ids = [watch_id] if watch_id is not None else [row[0] for row in db.execute("SELECT watch_id FROM watch_watches ORDER BY created_at,watch_id")]
            if watch_id is not None and self._get(db, watch_id) is None:
                raise WatchLedgerError("watch not found")
        reads = delivered = 0
        for current_id in ids:
            with self.store.transaction() as db:
                source_ids = [row[0] for row in db.execute("SELECT source_id FROM watch_sources WHERE watch_id=? ORDER BY rowid", (current_id,))]
            for source_id in source_ids:
                now = int(self.store.clock())
                with self.store.transaction() as db:
                    watch = self._get(db, current_id)
                    row = db.execute("SELECT source,next_at,failures FROM watch_sources WHERE source_id=?", (source_id,)).fetchone()
                    if watch is None or row is None:
                        continue
                    revision, state, spec = watch
                    source = json.loads(row[0])
                    if not self._eligible(db, current_id, revision, source, now):
                        continue
                    if not force and row[1] > now:
                        continue
                    if locked:
                        self._gap(db, spec, source_id, min(row[1], now), "machine_locked", now)
                        continue
                    cadence = self._cadence(spec, source, now)
                    if row[1] + cadence <= now:
                        self._gap(db, spec, source_id, row[1], "missed_check", now)
                    # Reserve before dispatch. A crash leaves one bounded retry,
                    # not an unbounded replay of every interval slept through.
                    db.execute("UPDATE watch_sources SET next_at=?,last_attempt=?,failures=failures+1 WHERE source_id=?", (now + _backoff(row[2] + 1), now, source_id))
                try:
                    reads += 1
                    result = read(spec, source)
                    if type(result) is not dict or result.get("state") not in {"observed", "blocked"} or type(result.get("reason")) is not str or type(result.get("observation")) is not dict:
                        raise WatchLedgerError("invalid reader result")
                    _json(result["observation"])
                    reason = _text(result["reason"]) if result["reason"] else "source_blocked"
                    events = self._detected(spec, source, result["observation"], int(self.store.clock())) if result["state"] == "observed" else []
                except StorageError:
                    raise
                except Exception:
                    result = {"state": "blocked"}
                    reason, events = "reader_failed", []
                now = int(self.store.clock())
                with self.store.transaction() as db:
                    if not self._eligible(db, current_id, revision, source, now):
                        continue
                    if result["state"] == "observed":
                        self._recover(db, spec, source_id, now)
                        db.execute("UPDATE watch_sources SET last_success=?,failures=0,next_at=? WHERE source_id=?", (now, now + self._cadence(spec, source, now), source_id))
                        for event in events:
                            self._transition(db, spec, source_id, event["kind"], event["state"], event["detail"], now)
                    else:
                        failures = row[2] + 1
                        self._gap(db, spec, source_id, now, reason, now)
                        db.execute("UPDATE watch_sources SET failures=?,next_at=? WHERE source_id=?", (failures, now + _backoff(failures), source_id))
            if not locked:
                delivered += self._deliver(current_id, notify, force)
        # A callback may delete its watch. Do not resurrect it in the result.
        with self.store.transaction() as db:
            now = int(self.store.clock())
            watches = [self._view(db, item, now) for item in ids if self._get(db, item) is not None]
        return {"watches": watches, "reads": reads, "delivered": delivered}

    def _deliver(self, watch_id, notify, force):
        with self.store.transaction() as db:
            ids = [row[0] for row in db.execute("SELECT o.event_id FROM watch_outbox o JOIN watch_events e USING(event_id) WHERE e.watch_id=? AND (o.state='pending' OR (? AND o.state='failed')) ORDER BY e.rowid", (watch_id, force))]
        delivered = 0
        for event_id in ids:
            now = int(self.store.clock())
            with self.store.transaction() as db:
                row = db.execute("SELECT e.revision,s.source,o.state,o.attempts,o.next_at FROM watch_events e JOIN watch_sources s USING(source_id) JOIN watch_outbox o USING(event_id) WHERE e.event_id=?", (event_id,)).fetchone()
                if row is None or row[2] not in {"pending", "failed"}:
                    continue
                watch = self._get(db,watch_id)
                source = json.loads(row[1])
                live = (watch and watch[0]==row[0] and self._state(watch,now)=='active'
                        and any(leg['id']==source['leg'] and leg['departure']>now for leg in watch[2]['legs']))
                if not live:
                    db.execute("UPDATE watch_outbox SET state='cancelled' WHERE event_id=?", (event_id,))
                    continue
                if not force and (row[4] > now or row[3] >= MAX_DELIVERY_ATTEMPTS):
                    continue
                attempts = 1 if force and row[2] == "failed" else row[3] + 1
                # Persist the attempt before the OS boundary. Retry uses the
                # same event ID if the process dies before recording success.
                db.execute("UPDATE watch_outbox SET state=?,attempts=?,next_at=? WHERE event_id=?", ("failed" if attempts >= MAX_DELIVERY_ATTEMPTS else "pending", attempts, now + _backoff(attempts), event_id))
            try:
                success = notify(event_id) is True
            except Exception:
                success = False
            with self.store.transaction() as db:
                if success:
                    db.execute("UPDATE watch_outbox SET state='delivered',delivered_at=? WHERE event_id=? AND state IN ('pending','failed')", (int(self.store.clock()), event_id))
                    delivered += 1
        return delivered
