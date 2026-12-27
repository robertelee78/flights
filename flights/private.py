"""Private broker operations. No operator answers are accepted from a request."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import unicodedata

from flights.storage import Storage


class ConsentError(Exception):
    """A local, payload-free refusal."""


def dialog(title: str, detail: str, *, profile=False) -> dict | None:
    """Request one local gesture; canceled, malformed and unavailable all fail closed."""
    source = Path(__file__).resolve().parents[1] / 'native'
    request = {'title': title, 'detail': detail, 'kind': 'profile' if profile else 'confirm'}
    try:
        with tempfile.TemporaryDirectory(prefix='flights-dialog-') as directory:
            exe = Path(directory) / 'confirm'
            subprocess.run(['/usr/bin/xcrun', 'swiftc', source/'Consent.swift', source/'main.swift', '-o', exe],
                           capture_output=True, check=True, timeout=90)
            proc = subprocess.run([exe], input=json.dumps(request).encode(),
                                  capture_output=True, timeout=300)
            if proc.returncode == 1:
                return None
            proc.check_returncode()
            answer = json.loads(proc.stdout)
            if isinstance(answer, dict) and set(answer) == ({'name','birth'} if profile else set()):
                return answer
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    raise ConsentError('Native dialog unavailable; check macOS, graphical login and Command Line Tools.')


def _display(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 120
            or any(unicodedata.category(c).startswith('C') for c in value)):
        raise ConsentError('Invalid display field')
    return value


def _scope(selection):
    fields = ('itinerary', 'revision', 'seller', 'party', 'total', 'missing')
    if not isinstance(selection, dict) or set(selection) != set(fields):
        raise ConsentError('Select a current itinerary before continuing')
    values = tuple(_display(selection[k]) for k in fields)
    for value in values:
        if value != ' '.join(value.split()):
            raise ConsentError('Ambiguous whitespace in selection')
    return values


class PrivateSurface:
    """Local capability; the trusted controller supplies current selection, never chat."""
    def __init__(self, store: Storage, current_selection, *, clock=time.monotonic):
        self.store = store
        self._current = current_selection
        self._clock = clock
        self._grant = None

    def add_traveler(self):
        answer = dialog('Add a traveler on this Mac?',
                        'These details stay in private local storage until removed. No airline receives them.',
                        profile=True)
        if answer is None:
            return {'status': 'cancelled'}
        try:
            name = _display(answer['name']).strip()
            birth = dt.date.fromisoformat(answer['birth'])
            if birth > dt.date.today() or birth.isoformat() != answer['birth']:
                raise ValueError
        except (ConsentError, ValueError, TypeError):
            raise ConsentError('Enter a name and a valid birth date in the local dialog.') from None
        ref = secrets.token_hex(16)
        self.store.put_profile(ref, {'name': name, 'birth': birth.isoformat()})
        return {'status': 'ok', 'traveler_ref': ref}

    def ages(self, ref, dates):
        fields = self.store.get_profile(ref)
        if not fields:
            raise ConsentError('Choose a current traveler locally.')
        birth = dt.date.fromisoformat(fields['birth'])
        if any(d < birth for d in dates):
            raise ConsentError('Check travel dates locally.')
        return [d.year - birth.year - ((d.month, d.day) < (birth.month, birth.day)) for d in dates]

    def revoke(self):
        self._grant = None

    def authorize(self, itinerary, revision, *, action='prepare'):
        self.revoke()
        titles = {'prepare': 'Prepare for review only?', 'abandoned': 'Mark this checkout abandoned?',
                  'purchased': 'Record a purchase you already completed?'}
        if action not in titles:
            raise ConsentError('Unsupported local action')
        scope = _scope(self._current())
        if scope[:2] != (itinerary, revision):
            raise ConsentError('The selection changed. Select again.')
        route, version, seller, party, total, missing = scope
        detail = (f'Itinerary: {route}\nRevision: {version}\nAirline: {seller}\nParty: {party}\n'
                  f'Total: {total}\nStill unpriced: {missing}\n\nOnly you can make a purchase.')
        if dialog(titles[action], detail) is None:
            return None
        if _scope(self._current()) != scope:
            raise ConsentError('The selection changed during review.')
        token = secrets.token_urlsafe(32)
        self._grant = (token, action, scope, self._clock() + 300)
        return token

    def consume(self, token, action):
        """Inside the broker only. An invalid attempt also burns the grant."""
        grant = self._grant
        self.revoke()
        if (not grant or not isinstance(token,str) or not token.isascii()
                or not secrets.compare_digest(grant[0], token) or grant[1] != action
                or self._clock() >= grant[3] or grant[2] != _scope(self._current())):
            raise ConsentError('No matching current local approval')
        return grant[2]
