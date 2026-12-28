"""Immutable research snapshots and narrowly projected, read-only views."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid

from flights.storage import RETENTION_SECONDS, StorageError


class SnapshotError(ValueError):
    """A payload-free snapshot refusal safe for the public controller."""


_CLASS_FIELDS = (
    'design_id', 'plan_id', 'boundaries', 'payment_basis', 'payments', 'cash_totals', 'points_totals',
    'family', 'adult_access', 'bag_steps', 'rest_minutes', 'rest_currencies', 'recovery', 'comfort_reasons', 'seat_summary',
)
_ROW_FIELDS = frozenset((
    'id', 'revision', 'state', 'reasons', 'observed_at', 'current_until',
    'compare_until', 'total_minor', 'currency', 'dates', 'offset', 'nights',
    'party', 'restrictions', 'ticket_shape', 'overnight', 'cabins', 'stops',
    'fit', 'product', 'processes', 'buffer_minutes', 'elapsed_minutes',
    'preferred_region', 'fallback', 'primary_closed', 'path', 'segments',
    'tickets', 'transfers', 'branch_id', 'watch_scope', 'watch_patterns', *_CLASS_FIELDS,
))
_SUMMARY_FIELDS = (
    'id', 'revision', 'state', 'reasons', 'observed_at', 'current_until',
    'compare_until', 'total_minor', 'currency', 'dates', 'offset', 'nights',
    'ticket_shape', 'overnight', 'cabins', 'stops',
    'fit', 'product', 'processes', 'buffer_minutes', 'elapsed_minutes', *_CLASS_FIELDS,
)
_COVERAGE_FIELDS = frozenset((
    'total', 'closed', 'missing', 'complete', 'unresolved', 'conditional',
    'known_holes', 'statement', 'denominators', 'completed', 'pending',
    'suppressed', 'sources', 'policy_revision', 'authority', 'discovery',
))
_ROUTE_FIELDS = (
    'id', 'origin', 'destination', 'departure', 'arrival', 'operating',
    'marketed', 'date', 'direction', 'flight', 'ticket',
)
_SEAT_FIELDS = (
    'id', 'seating', 'features', 'equipment', 'configuration', 'sold',
    'seat_rows', 'layout_evidence', 'seats_current_until',
)
_HORIZON_FIELDS = frozenset((
    'picks', 'frontier', 'suppressed', 'suppressed_by', 'suppressed_count',
    'provisional', 'provisional_reasons', 'excluded', 'savings',
    'no_anchor_baseline', 'best_totals', 'suppressed_best_totals',
    'seating_risk', 'all_ids', 'ages_seconds', 'unrefreshed',
    'lowest_total_scope',
))
_SCHEMA = (
    'CREATE TABLE IF NOT EXISTS ranking_snapshots ('
    'id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, '
    'revision INTEGER NOT NULL, request_id TEXT NOT NULL UNIQUE, envelope TEXT NOT NULL, '
    'generation INTEGER, payload TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS ranking_snapshot_heads ('
    'run_id TEXT PRIMARY KEY REFERENCES storage_runs(id) ON DELETE CASCADE, '
    'snapshot_id TEXT NOT NULL REFERENCES ranking_snapshots(id) ON DELETE CASCADE)',
)


def _text(value):
    if type(value) is not str or not value or len(value) > 256 or any(ord(c) < 32 for c in value):
        raise SnapshotError('invalid snapshot identifier')
    return value


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**53 - 1:
        raise SnapshotError('invalid snapshot number')
    return value


def _clock(now):
    if type(now) not in (int, float) or not math.isfinite(now) or not 0 <= now <= 2**53 - 1:
        raise SnapshotError('invalid snapshot clock')
    return int(now)


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise SnapshotError('invalid snapshot data') from None


def _same_request(left, right):
    # Ages are presentation derived from now, never new research evidence.
    if type(left) is dict and type(right) is dict:
        keys = left.keys() - {'age_seconds', 'ages_seconds'}
        return keys == right.keys() - {'age_seconds', 'ages_seconds'} and all(
            _same_request(left[key], right[key]) for key in keys)
    if type(left) is list and type(right) is list:
        return len(left) == len(right) and all(_same_request(a, b) for a, b in zip(left, right))
    return left == right


def _decode(value):
    try:
        return json.loads(value)
    except (TypeError, ValueError, RecursionError):
        raise SnapshotError('snapshot is unavailable') from None


def _fields(value, allowed, required=()):
    if type(value) is not dict or not set(required) <= value.keys() or value.keys() - allowed:
        raise SnapshotError('invalid snapshot fields')


def _rows(rows):
    if type(rows) is not list:
        raise SnapshotError('invalid snapshot rows')
    ids = set()
    for row in rows:
        _fields(row, _ROW_FIELDS, ('id', 'revision', 'state', 'observed_at', 'current_until', 'compare_until'))
        identity = _text(row['id'])
        if identity in ids:
            raise SnapshotError('duplicate snapshot offer')
        ids.add(identity)
        _integer(row['revision'], 1)
        if type(row['state']) is not str or row['state'] not in {'eligible', 'conditional', 'rejected', 'expired', 'lead'}:
            raise SnapshotError('invalid snapshot state')
        for field in ('observed_at', 'current_until', 'compare_until'):
            _integer(row[field])
        if row['current_until'] > row['compare_until']:
            raise SnapshotError('invalid snapshot clocks')
        if row.get('total_minor') is not None:
            _integer(row['total_minor'])
        segments = row.get('segments', [])
        if type(segments) is not list or any(type(segment) is not dict for segment in segments):
            raise SnapshotError('invalid snapshot segments')
        segment_ids = [_text(segment.get('id')) for segment in segments]
        if len(set(segment_ids)) != len(segment_ids):
            raise SnapshotError('duplicate snapshot segment')
        for field in ('tickets', 'transfers', 'path'):
            if type(row.get(field, [])) is not list:
                raise SnapshotError('invalid snapshot details')


def _ledger(db, run_id, revision, now):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_runs'").fetchone()
    if not exists:
        return None, None
    run = db.execute('SELECT revision,status,expires_at,generation FROM ledger_runs WHERE run_id=?', (run_id,)).fetchone()
    if run is None:
        return None, None
    if run[0] != revision or run[1] != 'active' or run[2] <= now:
        raise SnapshotError('snapshot run is no longer active')
    return run[3], run[2]


def _retained(db, run_id, now):
    run = db.execute('SELECT created_at,pinned,watch_id,watch_expires_at FROM storage_runs WHERE id=?', (run_id,)).fetchone()
    if run is None:
        raise SnapshotError('snapshot is unavailable')
    deadline = None
    if run[2] is None and not run[1]:
        deadline = run[0] + RETENTION_SECONDS
    elif run[2] is not None and run[3] is not None:
        deadline = run[3] + RETENTION_SECONDS
    if deadline is not None and now >= deadline:
        raise SnapshotError('snapshot retention expired')
    return deadline


def _load(db, run_id, revision, snapshot_id, now):
    _retained(db, run_id, now)
    record = db.execute(
        'SELECT s.revision,s.generation,s.payload FROM ranking_snapshots s '
        'JOIN ranking_snapshot_heads h ON h.run_id=s.run_id AND h.snapshot_id=s.id '
        'WHERE s.id=? AND s.run_id=?', (snapshot_id, run_id)).fetchone()
    if record is None or record[0] != revision:
        raise SnapshotError('snapshot is stale or unavailable')
    generation, deadline = _ledger(db, run_id, revision, now)
    if generation != record[1]:
        raise SnapshotError('snapshot generation changed')
    snapshot = _decode(record[2])
    try:
        if snapshot['id'] != snapshot_id or snapshot['run_id'] != run_id or snapshot['revision'] != revision:
            raise SnapshotError('snapshot is unavailable')
        expired = now < snapshot['as_of'] or now >= snapshot['expires_at']
    except (KeyError, TypeError):
        raise SnapshotError('snapshot is unavailable') from None
    if expired or deadline is not None and now >= deadline:
        raise SnapshotError('snapshot handle expired')
    if any('plan_id' in row for row in snapshot['rows']):
        from flights import partitions, routes
        request = dict(run_id=run_id, revision=revision, payload={})
        try:
            for row in snapshot['rows']:
                if 'plan_id' not in row:
                    continue
                plan, head, paths, _ = partitions._load(db, request, row['plan_id'])
                design = partitions._item(db, row['plan_id'], row['design_id'])
                if not partitions._decision(db, head, paths, design, plan['inputs']['include_reserve'])['price_eligible']:
                    raise SnapshotError('Ticket design is no longer price eligible.')
        except routes.RouteError:
            raise SnapshotError('Ticket plan changed. Refresh the comparison.') from None
    return snapshot


def save(store, run_id, revision, request_id, rows, coverage, ordering, now):
    """Save controlled normalized research; exact requests replay without renewal."""
    _text(run_id)
    _text(request_id)
    _integer(revision, 1)
    now = _clock(now)
    _rows(rows)
    _fields(coverage, _COVERAGE_FIELDS)
    _fields(ordering, {'current', 'as_observed'}, ('current', 'as_observed'))
    for horizon in ordering.values():
        _fields(horizon, _HORIZON_FIELDS)
    envelope = _json(dict(run_id=run_id, revision=revision, rows=rows, coverage=coverage, ordering=ordering))
    try:
        with store.transaction() as db:
            for statement in _SCHEMA:
                db.execute(statement)
            cached = db.execute('SELECT id,envelope FROM ranking_snapshots WHERE request_id=?', (request_id,)).fetchone()
            if cached:
                if not _same_request(_decode(cached[1]), _decode(envelope)):
                    raise SnapshotError('snapshot request identifier already used')
                return _load(db, run_id, revision, cached[0], now)
            generation, deadline = _ledger(db, run_id, revision, now)
            previous = db.execute('SELECT s.revision FROM ranking_snapshot_heads h JOIN ranking_snapshots s ON s.id=h.snapshot_id WHERE h.run_id=?', (run_id,)).fetchone()
            if previous and revision < previous[0]:
                raise SnapshotError('stale snapshot revision')
            db.execute('INSERT OR IGNORE INTO storage_runs(id,created_at) VALUES (?,?)', (run_id, now))
            retention_deadline = _retained(db, run_id, now)
            transitions = (transition for row in rows for transition in (
                row['observed_at'], row['current_until'], row['compare_until'],
                row['observed_at'] + 900, row['observed_at'] + 86400,
            ) if transition > now)
            expires_at = min(now + 900, min(transitions, default=now + 900))
            if deadline is not None:
                expires_at = min(expires_at, deadline)
            if retention_deadline is not None:
                expires_at = min(expires_at, retention_deadline)
            snapshot = json.loads(envelope)
            snapshot.update(id=uuid.uuid4().hex, as_of=now, expires_at=expires_at)
            db.execute('INSERT INTO ranking_snapshots VALUES (?,?,?,?,?,?,?)', (snapshot['id'], run_id, revision, request_id, envelope, generation, _json(snapshot)))
            db.execute('INSERT INTO ranking_snapshot_heads VALUES (?,?) ON CONFLICT(run_id) DO UPDATE SET snapshot_id=excluded.snapshot_id', (run_id, snapshot['id']))
            return snapshot
    except (sqlite3.Error, StorageError, AttributeError):
        raise SnapshotError('snapshot could not be saved safely') from None


def load(store, run_id, revision, snapshot_id, now):
    """Resolve only the latest live handle for this retained run generation."""
    _text(run_id)
    _text(snapshot_id)
    _integer(revision, 1)
    now = _clock(now)
    try:
        with store.transaction() as db:
            return _load(db, run_id, revision, snapshot_id, now)
    except (sqlite3.Error, StorageError, AttributeError):
        raise SnapshotError('snapshot could not be loaded safely') from None


def _project(value, fields):
    return {field: value[field] for field in fields if field in value}


def _detail(snapshot, payload, row):
    section = payload.get('section', 'route')
    if type(section) is not str or section not in {'fare', 'transfer', 'seats', 'route'}:
        raise SnapshotError('invalid snapshot section')
    segments = row.get('segments', [])
    segment_id = payload.get('segment_id')
    if segment_id is not None:
        _text(segment_id)
        segments = [segment for segment in segments if segment['id'] == segment_id]
        if len(segments) != 1:
            raise SnapshotError('snapshot segment is unavailable')
    result = dict(snapshot_id=snapshot['id'], revision=snapshot['revision'], offer_id=row['id'], offer_revision=row['revision'], section=section)
    if segment_id is not None:
        result['segment_id'] = segment_id
    if section == 'fare':
        result.update(_project(row, ('total_minor', 'currency', 'restrictions', *_CLASS_FIELDS)))
        tickets = row.get('tickets', [])
        if segment_id is not None:
            selected = []
            for ticket in tickets:
                ticket_segments = set(ticket.get('segments', []))
                if segment_id not in ticket_segments:
                    continue
                detail = dict(ticket, segments=[segment_id], total_scope='ticket')
                detail['lines'] = [
                    dict(line, applies_to=[ref for ref in line.get('applies_to', [])
                                           if ref not in ticket_segments or ref == segment_id])
                    for line in ticket.get('lines', [])
                    if segment_id in line.get('applies_to', [])
                    or not ticket_segments.intersection(line.get('applies_to', []))
                ]
                selected.append(detail)
            tickets = selected
            result['total_scope'] = 'whole_party_itinerary'
        result['tickets'] = tickets
        if segment_id is None:
            result['path'] = row.get('path', [])
    elif section == 'transfer':
        result['transfers'] = [transfer for transfer in row.get('transfers', []) if segment_id is None or segment_id in transfer.get('segments', [])]
    elif section == 'seats':
        result['segments'] = [_project(segment, _SEAT_FIELDS) for segment in segments]
    else:
        result['segments'] = [_project(segment, _ROUTE_FIELDS) for segment in segments]
    return result


def _summary(snapshot, row, labels):
    result = _project(row, _SUMMARY_FIELDS)
    result['age_seconds'] = max(0, snapshot['as_of'] - row['observed_at'])
    result['scope'] = _project(row, ('party', 'branch_id', 'ticket_shape', 'currency'))
    directions = {}
    for segment in row.get('segments', []):
        direction = segment.get('direction', 'unspecified')
        airports = directions.setdefault(direction, [])
        if not airports and 'origin' in segment:
            airports.append(segment['origin'])
        if 'destination' in segment:
            airports.append(segment['destination'])
    result['route'] = [dict(direction=direction, airports=airports) for direction, airports in directions.items()]
    result['labels'] = {name: picks.get(row['id'], []) for name, picks in labels.items()}
    return result


def _horizon_view(horizon, ids):
    result = {}
    for field in ('picks', 'frontier', 'provisional', 'no_anchor_baseline', 'seating_risk', 'unrefreshed'):
        if field in horizon:
            values = horizon[field]
            result[field] = [value for value in values if (value['id'] if field == 'picks' else value) in ids]
            result[field + '_count'] = len(values)
    for field in ('suppressed', 'suppressed_by', 'provisional_reasons', 'excluded', 'savings', 'ages_seconds'):
        if field in horizon:
            values = horizon[field]
            result[field] = {key: value for key, value in values.items() if key in ids}
            if field == 'excluded':
                result['excluded_count'] = len(values)
    result.update(_project(horizon, ('suppressed_count', 'best_totals', 'suppressed_best_totals', 'lowest_total_scope')))
    return result


def view(snapshot, payload):
    """Project a loaded snapshot; never treat a row position as selection authority."""
    _fields(payload, {'snapshot_id', 'limit', 'cursor', 'offer_id', 'segment_id', 'section'}, ('snapshot_id',))
    if type(snapshot) is not dict or payload['snapshot_id'] != snapshot.get('id'):
        raise SnapshotError('snapshot handle does not match')
    if 'offer_id' in payload:
        _text(payload['offer_id'])
        if 'cursor' in payload or 'limit' in payload:
            raise SnapshotError('pagination does not apply to snapshot detail')
        row = next((row for row in snapshot['rows'] if row['id'] == payload['offer_id']), None)
        if row is None:
            raise SnapshotError('snapshot offer is unavailable')
        result = _detail(snapshot, payload, row)
    else:
        if 'segment_id' in payload or 'section' in payload:
            raise SnapshotError('snapshot detail requires an offer')
        limit = payload.get('limit', 25)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SnapshotError('invalid snapshot page limit')
        rows = snapshot['rows']
        offset = 0
        if 'cursor' in payload:
            cursor = payload['cursor']
            prefix = snapshot['id'] + ':'
            if type(cursor) is not str or not cursor.startswith(prefix) or not re.fullmatch('[1-9][0-9]{0,15}', cursor[len(prefix):]):
                raise SnapshotError('cursor does not match snapshot')
            offset = int(cursor[len(prefix):])
            if offset >= len(rows):
                raise SnapshotError('invalid snapshot cursor')
        position = offset + limit
        page = rows[offset:position]
        ids = {row['id'] for row in page}
        labels = {name: {pick['id']: pick['labels'] for pick in horizon.get('picks', []) if pick['id'] in ids}
                  for name, horizon in snapshot['ordering'].items()}
        result = dict(snapshot_id=snapshot['id'], revision=snapshot['revision'], as_of=snapshot['as_of'], expires_at=snapshot['expires_at'], coverage=_project(snapshot['coverage'], _COVERAGE_FIELDS), total=len(rows), hidden_count=0,
                      rows=[_summary(snapshot, row, labels) for row in page],
                      ordering={name: _horizon_view(horizon, ids) for name, horizon in snapshot['ordering'].items()},
                      next_cursor=snapshot['id'] + ':' + str(position) if position < len(rows) else None)
    # JSON round-trip prevents edits to a returned detail from changing the cache.
    return json.loads(_json(result))
