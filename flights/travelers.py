"""Native-only traveler selection; only requested travel-date ages leave this module."""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import json
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile

from flights import engine, manager, private
from flights.storage import Storage, StorageError


class _Blocked(Exception):
    def __init__(self, reason):
        self.reason = reason


def _require(condition, reason='invalid-traveler-request'):
    if not condition:
        raise _Blocked(reason)


def _day(value):
    try:
        day = dt.date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (TypeError, ValueError):
        pass
    raise _Blocked('invalid-traveler-request')


def _display(value):
    try:
        return private._display(value).strip()
    except private.ConsentError:
        return ''


def _birth(fields):
    # Both forms have been used by the private storage API. Ambiguity requires
    # correction in the native surface, never a guess about the traveler.
    values = [fields[k] for k in ('birth', 'birth_date') if k in fields]
    if not values or any(not isinstance(v, str) for v in values) or len(set(values)) != 1:
        return ''
    try:
        return _day(values[0]).isoformat()
    except _Blocked:
        return ''


def _profiles(store):
    result = []
    for ref, raw in store.connection.execute('SELECT id, fields FROM private.profiles ORDER BY id'):
        try:
            fields = json.loads(raw, object_pairs_hook=engine._unique, parse_constant=engine._invalid_number)
        except (ValueError, TypeError, RecursionError):
            raise _Blocked('traveler-storage-invalid') from None
        # Preference records share this table but are not traveler identities.
        if not isinstance(fields, dict) or not fields.keys() & {'name', 'birth', 'birth_date'}:
            continue
        _require(len(result) < 512, 'traveler-profile-limit')
        result.append({'ref': ref, 'fields': fields, 'name': _display(fields.get('name'))
                       or f'Saved traveler {len(result) + 1}', 'birth': _birth(fields)})
    return result


@contextmanager
def _native():
    """Compile once per intake, including multi-child and forget/correct flows."""
    source = Path(__file__).resolve().parents[1] / 'native'
    with tempfile.TemporaryDirectory(prefix='flights-travelers-') as directory:
        exe = Path(directory) / 'travelers'
        try:
            subprocess.run(['/usr/bin/xcrun', 'swiftc', '-parse-as-library',
                            source / 'TravelerDialog.swift', source / 'TravelerMain.swift', '-o', exe],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=90)
        except (OSError, subprocess.SubprocessError):
            raise _Blocked('traveler-dialog-unavailable') from None
        yield exe


def dialog(child, children, dates, profiles, *, executable, pending=False):
    """Private pipe only: no identity in argv, temporary files or diagnostics."""
    request = dict(child=child, children=children, dates=dates,
                   profiles=[{'name': p['name'], 'birth': p['birth']} for p in profiles],
                   pending=pending)
    try:
        proc = subprocess.run([executable], input=json.dumps(request, allow_nan=False).encode(),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300)
        if proc.returncode == 1:
            return None
        proc.check_returncode()
        answer = json.loads(proc.stdout, object_pairs_hook=engine._unique)
        _require(isinstance(answer, dict), 'traveler-dialog-invalid')
        return answer
    except (OSError, subprocess.SubprocessError, ValueError):
        raise _Blocked('traveler-dialog-unavailable') from None


def _ages(birth, dates):
    _require(isinstance(birth, str), 'traveler-details-invalid')
    try:
        day = _day(birth)
    except _Blocked:
        raise _Blocked('traveler-details-invalid') from None
    _require(day <= dt.date.today() and all(d >= day for d in dates), 'traveler-details-invalid')
    ages = {d.isoformat(): d.year - day.year - ((d.month, d.day) < (day.month, day.day)) for d in dates}
    # A child may become an adult during the requested dates. Do not pin one age.
    _require(min(ages.values()) < 18 and max(ages.values()) <= 120, 'traveler-details-invalid')
    return ages


def _collect(store, dates, children, current, executable):
    available = _profiles(store)
    changes, forgotten, result = {}, set(), []
    while len(result) < children:
        _require(current(), 'qualified-session-required')
        answer = dialog(len(result) + 1, children, [d.isoformat() for d in dates], available,
                        executable=executable, pending=bool(changes or forgotten))
        _require(current(), 'qualified-session-required')
        if answer is None:
            raise _Blocked('cancelled')
        _require(isinstance(answer, dict), 'traveler-dialog-invalid')
        action, index = answer.get('action'), answer.get('profile')
        _require(type(index) is int and -1 <= index < len(available), 'traveler-dialog-invalid')
        selected = available[index] if index >= 0 else None
        if action == 'forget':
            _require(set(answer) == {'action', 'profile'} and selected is not None,
                     'traveler-dialog-invalid')
            forgotten.add(selected['ref'])
            available.pop(index)
            continue
        _require(action in ('use_once', 'save') and set(answer) == {'action', 'profile', 'name', 'birth'},
                 'traveler-dialog-invalid')
        _require(isinstance(answer['name'], str) and (not answer['name'] or _display(answer['name'])),
                 'traveler-details-invalid')
        ages = _ages(answer['birth'], dates)
        if action == 'save':
            fields = dict(selected['fields']) if selected else {}
            fields.update(name=answer['name'].strip() or f'Child {len(result) + 1}', birth=answer['birth'])
            if 'birth_date' in fields:
                fields['birth_date'] = answer['birth']
            changes[selected['ref'] if selected else secrets.token_hex(16)] = fields
        if selected:
            available.pop(index)  # One saved identity cannot fill two party positions.
        result.append(ages)
    _require(current(), 'qualified-session-required')
    if changes or forgotten:
        # Stage every child's decisions: cancellation or invalid input above has
        # made no profile writes. All explicitly chosen edits commit together.
        with store.transaction() as db:
            _require(current(), 'qualified-session-required')
            for ref in forgotten:
                db.execute('DELETE FROM private.profiles WHERE id=?', (ref,))
            for ref, fields in changes.items():
                db.execute('INSERT INTO private.profiles VALUES (?,?) ON CONFLICT(id) DO UPDATE SET fields=excluded.fields',
                           (ref, json.dumps(fields, allow_nan=False)))
        if forgotten:
            store._truncate()
    return dict(state='observed', reason='traveler-ages', children=result)


def execute(request, current):
    """Qualified channel only; the request contains dates/counts, never profiles."""
    try:
        engine._validate_request(request)
        _require(request['operation'] == 'travelers')
        payload = request['payload']
        _require(set(payload) == {'dates', 'children'})
        dates, children = payload['dates'], payload['children']
        _require(isinstance(dates, list) and 1 <= len(dates) <= 366)
        dates = [_day(value) for value in dates]
        _require(len(set(dates)) == len(dates))
        _require(type(children) is int and 0 <= children <= 20)
        with manager.mutation_lock():
            _require(current(), 'qualified-session-required')
            if not children:
                return dict(state='observed', reason='adult-dob-not-required', children=[])
            with Storage() as store, _native() as executable:
                return _collect(store, dates, children, current, executable)
    except engine.Invalid:
        reason = 'invalid-traveler-request'
    except _Blocked as exc:
        reason = exc.reason
    except (StorageError, sqlite3.Error):
        reason = 'traveler-storage-unavailable'
    except (manager.Refusal, OSError):
        reason = 'traveler-operation-unavailable'
    return dict(state='blocked', reason=reason, children=[])
