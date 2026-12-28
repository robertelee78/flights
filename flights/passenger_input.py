"""Just-in-time passenger entry for the trusted local broker, never a model tool."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unicodedata


class PassengerError(Exception):
    """A payload-free local refusal; never include passenger or subprocess output."""


_FIELDS = frozenset(('first_name', 'last_name', 'birth'))
_SCOPE = frozenset(('site', 'itinerary', 'revision', 'party', 'total_minor', 'currency', 'missing'))


def _text(value, maximum=None):
    return (type(value) is str and bool(value.strip()) and value == value.strip()
            and (maximum is None or len(value) <= maximum)
            and not any(unicodedata.category(c).startswith('C')
                        or unicodedata.category(c) in ('Zl', 'Zp') for c in value))


def _selection(selection):
    if (type(selection) is not dict or selection.keys() != _SCOPE
            or selection['site'] not in ('delta', 'virgin-atlantic')
            or selection['currency'] != 'USD'
            or type(selection['party']) is not int or not 0 < selection['party'] < 2**63
            or type(selection['total_minor']) is not int
            or not -(2**63) <= selection['total_minor'] < 2**63
            or not all(_text(selection[key]) for key in ('itinerary', 'revision'))
            or not _text(selection['missing'], 120)):
        raise PassengerError('Invalid selected passenger scope.')
    return dict(selection)


def _current(current):
    try:
        valid = current() is True
    except Exception:
        valid = False
    if not valid:
        raise PassengerError('Passenger authorization is no longer current.')


def _passengers(value, fields, party):
    if type(value) is not list or len(value) != party:
        raise PassengerError('Invalid private passenger response.')
    result = []
    for passenger in value:
        if type(passenger) is not dict or passenger.keys() != set(fields):
            raise PassengerError('Invalid private passenger response.')
        row = {}
        for field in fields:
            entry = passenger[field]
            if not _text(entry, 120):
                raise PassengerError('Invalid private passenger response.')
            if field == 'birth':
                try:
                    birth = dt.date.fromisoformat(entry)
                    valid = birth.isoformat() == entry and birth <= dt.date.today()
                except ValueError:
                    valid = False
                if not valid:
                    raise PassengerError('Invalid private passenger response.')
            row[field] = entry
        result.append(row)
    return result


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate key')
        result[key] = value
    return result


def collect(selection, fields, current):
    """Return party-ordered requested values in broker memory, or None on cancel.

    ``current()`` must return exactly True while the trusted selection grant is
    valid. It is checked before opening, during entry, and immediately before
    release. The caller must keep the returned values off model-visible channels.
    No passenger value is written to a file, argument, environment or diagnostic.
    """
    scope = _selection(selection)
    if (type(fields) is not list or not fields
            or any(type(field) is not str or field not in _FIELDS for field in fields)
            or len(set(fields)) != len(fields)):
        raise PassengerError('Invalid requested passenger fields.')
    requested = list(fields)
    _current(current)
    source = Path(__file__).resolve().parents[1] / 'native'
    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix='flights-passenger-') as directory:
            executable = Path(directory) / 'passenger'
            subprocess.run(['/usr/bin/xcrun', 'swiftc', source / 'PassengerDialog.swift',
                            source / 'PassengerMain.swift', '-o', executable],
                           capture_output=True, check=True, timeout=90)
            _current(current)
            packet = json.dumps({'selection': scope, 'fields': requested}).encode('utf-8')
            proc = subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 300
            while True:
                _current(current)
                if time.monotonic() >= deadline:
                    raise PassengerError('Private passenger entry timed out.')
                try:
                    output, _ = proc.communicate(input=packet, timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    packet = None
            _current(current)
            if proc.returncode == 1 and not output:
                return None
            if proc.returncode != 0:
                raise PassengerError('Private passenger entry failed.')
            answer = json.loads(output, object_pairs_hook=_object)
            if (type(answer) is not dict
                    or answer.keys() != {'selection', 'fields', 'passengers', 'confirmed'}
                    or answer['selection'] != scope or answer['fields'] != requested
                    or answer['confirmed'] is not True):
                raise PassengerError('Invalid private passenger response.')
            # Revalidate types as JSON equality alone equates booleans and integers.
            _selection(answer['selection'])
            result = _passengers(answer['passengers'], requested, scope['party'])
            _current(current)
            return result
    except PassengerError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, OverflowError):
        raise PassengerError('Private passenger entry unavailable or invalid.') from None
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    stream.close()
