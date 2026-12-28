"""Native-only selected traveler-entry authority; never a browser reader.

The parent supplies the current stored choice and strips its protocol envelope.
There is no URL, observation, approval, account identifier or scope on this wire.
A successful return permits one internal ``consume`` for reversible local
traveler entry only, not research, a cart, checkout or any commitment.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import secrets
import sqlite3
import time
import unicodedata

from flights import private
from flights.capabilities import Matrix
from flights.manager import Refusal

VERSION = 'selected-access/v1'
ORIGINS = {'delta': 'https://www.delta.com',
           'virgin-atlantic': 'https://www.virginatlantic.com'}
OPERATIONS = frozenset(('start', 'return', 'cancel', 'status', 'interrupt', 'abandon'))
SELECTION_FIELDS = frozenset(('site', 'itinerary', 'revision', 'party',
                              'total_minor', 'currency', 'missing'))
USER_CONTROL_SECONDS = 300
AUTHORIZATION_SECONDS = 60
_LOCK_PREFIX = b'selected-access/v1\n'
_FAILURES = (OSError, sqlite3.Error, private.ConsentError, Refusal, TypeError, ValueError, KeyError)


class AccessDenied(ValueError):
    """A stable reason only; never contains private scope or UI responses."""


class SelectedAccess:
    """One connection, selected scope and one-use traveler-entry authorization.

    The persistent profile lock is shared with the controlled checkout broker.
    Revocation and disconnect do not remove it. Only explicit private abandonment
    may remove a selected-access lock, including one left by a crashed connection.
    The separate flock serializes this class's lock replacement and abandonment.
    """

    def __init__(self, data_dir, selection, *, approve=private.dialog, clock=time.monotonic):
        self.data = Path(data_dir)
        self.selection = selection
        self.approve = approve
        self.clock = clock
        self.matrix = Matrix(self.data)
        self.lock = self.data / 'controlled-checkout.lock'
        self._guard = self.data / 'selected-access.guard'
        self._scope = None
        self._marker = None
        self._boundary = None
        self._generation = None
        self._version = None
        self._until = None
        self.state = 'stopped'
        self.reason = 'not_started'

    def _reply(self, status):
        return {'status': status, 'state': self.state, 'reason': self.reason}

    def detach(self, reason='connection_closed'):
        # Even a trusted caller cannot accidentally reflect an exception or URL.
        self._scope = None
        self._until = None
        self.state = 'stopped'
        self.reason = reason if reason in ('connection_closed', 'cancelled', 'interrupted') else 'interrupted'
        return self._reply('detached')

    def _stop(self, reason):
        self.detach()
        self.reason = reason

    @contextmanager
    def _locked(self):
        if self.data.is_symlink() or self.lock.is_symlink() or self._guard.is_symlink():
            raise AccessDenied('storage_denied')
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self._guard, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if os.fstat(fd).st_uid != os.getuid() or os.fstat(fd).st_mode & 0o077:
                raise AccessDenied('storage_denied')
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield fd
        finally:
            os.close(fd)

    def _lock_value(self):
        try:
            fd = os.open(self.lock, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            metadata = os.fstat(stream.fileno())
            if metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
                raise AccessDenied('storage_denied')
            return stream.read(128)

    def _current(self):
        choice = self.selection()
        if choice is None:
            raise AccessDenied('selection_required')
        if type(choice) is not dict or choice.keys() != SELECTION_FIELDS:
            raise AccessDenied('selection_invalid')
        if (type(choice['site']) is not str or choice['site'] not in ORIGINS
                or type(choice['party']) is not int or choice['party'] <= 0
                or type(choice['total_minor']) is not int or choice['total_minor'] < 0
                or choice['currency'] != 'USD'):
            raise AccessDenied('selection_invalid')
        for key, maximum in (('itinerary', 120), ('revision', 120), ('missing', 80)):
            value = choice[key]
            if (type(value) is not str or not value or len(value) > maximum
                    or value != ' '.join(value.split())
                    or any(unicodedata.category(char).startswith('C') for char in value)):
                raise AccessDenied('selection_invalid')
        return dict(choice)

    @staticmethod
    def _detail(choice):
        whole, minor = divmod(choice['total_minor'], 100)
        return (f"Airline: {choice['site']}\nItinerary: {choice['itinerary']}\n"
                f"Revision: {choice['revision']}\nParty: {choice['party']}\n"
                f"Total: USD {whole}.{minor:02d}\nMissing costs: {choice['missing']}\n"
                'Only reversible local traveler entry. No reading, research, cart, checkout, '
                'holds, payment or purchase.')

    def _confirm(self, title, detail):
        answer = self.approve(title, detail)
        if answer is None:
            return False
        if type(answer) is not dict or answer:
            raise AccessDenied('confirmation_denied')
        return True

    def _check(self, boundary):
        if self._scope is None:
            raise AccessDenied('authorization_required')
        if boundary != self._boundary:
            raise AccessDenied('surface_mismatch')
        if VERSION != self._version:
            raise AccessDenied('version_changed')
        if self.clock() >= self._until:
            raise AccessDenied('expired')
        if self.matrix.switch(self._scope['site']) != (True, self._generation):
            raise AccessDenied('site_changed')
        if self._current() != self._scope:
            raise AccessDenied('selection_changed')
        with self._locked():
            if self._lock_value() != self._marker:
                raise AccessDenied('profile_locked')

    def _start(self, boundary):
        self._stop('starting')
        choice = self._current()
        if boundary[1] != ORIGINS[choice['site']]:
            raise AccessDenied('surface_mismatch')
        enabled, generation = self.matrix.switch(choice['site'])
        if not enabled:
            raise AccessDenied('site_disabled')
        version = VERSION
        with self._locked():
            if self._lock_value() is not None:
                raise AccessDenied('profile_locked')
        if not self._confirm('Allow user-controlled sign-in for this selection?',
                             self._detail(choice) + '\nAll readers remain detached. '
                             'Sign in and choose the exact account yourself. '
                             'Return does not authorize reading any account page.'):
            self._stop('start_cancelled')
            return self._reply('cancelled')
        if self._current() != choice:
            raise AccessDenied('selection_changed')
        if VERSION != version:
            raise AccessDenied('version_changed')
        if self.matrix.switch(choice['site']) != (True, generation):
            raise AccessDenied('site_changed')
        marker = _LOCK_PREFIX + secrets.token_hex(32).encode('ascii') + b'\n'
        with self._locked() as fd:
            if self._lock_value() is not None:
                raise AccessDenied('profile_locked')
            # Publish a complete marker atomically. A crash during writing leaves
            # only the reusable guard, never an unidentifiable partial lock.
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            if os.write(fd, marker) != len(marker):
                raise AccessDenied('storage_denied')
            os.fsync(fd)
            try:
                os.link(self._guard, self.lock, follow_symlinks=False)
            except FileExistsError:
                raise AccessDenied('profile_locked') from None
        self._scope = choice
        self._marker = marker
        self._boundary = boundary
        self._generation = generation
        self._version = version
        self._until = self.clock() + USER_CONTROL_SECONDS
        self.state = 'user_control'
        self.reason = 'sign_in_locally'
        return self._reply('detached')

    def _return(self, boundary):
        self._check(boundary)
        if self.state != 'user_control':
            raise AccessDenied('return_denied')
        detail = self._detail(self._scope)
        if not self._confirm('Confirm the exact account locally?', detail + '\n'
                             'I personally verified that the signed-in account is the exact '
                             'account I intend for this selection. If wrong or uncertain, Cancel. '
                             'Do not enter an account name, identifier or code here.'):
            self._stop('account_unconfirmed')
            return self._reply('cancelled')
        self._check(boundary)
        if not self._confirm('Confirm the displayed selection is unchanged?', detail + '\n'
                             'I personally checked the displayed itinerary, party, currency and '
                             'total against every value above; all match exactly. '
                             'New fees, a different account price or uncertainty require Cancel '
                             'and a new comparison and selection.'):
            self._stop('selection_unconfirmed')
            return self._reply('cancelled')
        self._check(boundary)
        self._until = self.clock() + AUTHORIZATION_SECONDS
        self.state = 'authorized'
        self.reason = 'local_traveler_entry_only'
        return self._reply('ok')

    def _abandon(self):
        self._stop('abandoning')
        with self._locked():
            marker = self._lock_value()
        if marker is None:
            self.reason = 'no_selected_workflow'
            return self._reply('ok')
        if (len(marker) != len(_LOCK_PREFIX) + 65 or not marker.startswith(_LOCK_PREFIX)
                or marker[-1:] != b'\n'
                or any(char not in b'0123456789abcdef' for char in marker[len(_LOCK_PREFIX):-1])):
            raise AccessDenied('profile_locked')
        if not self._confirm('Abandon this selected access workflow?',
                             'Release the exclusive local profile lock, including an interrupted '
                             'handoff. This does not log out, cancel a booking or establish a purchase. '
                             'All earlier authorization stays revoked.'):
            self.reason = 'abandon_cancelled'
            return self._reply('cancelled')
        with self._locked():
            if self._lock_value() != marker:
                raise AccessDenied('profile_locked')
            self.lock.unlink()
        self.reason = 'abandoned'
        return self._reply('ok')

    @staticmethod
    def _boundary_for(tab, origin):
        if type(tab) is not int or tab <= 0 or type(origin) is not str or origin not in ORIGINS.values():
            raise AccessDenied('surface_mismatch')
        return tab, origin

    def handle(self, msg):
        """Exactly operation/tab/origin in; only status/state/reason out."""
        try:
            if (type(msg) is not dict or msg.keys() != {'operation', 'tab', 'origin'}
                    or type(msg['operation']) is not str or msg['operation'] not in OPERATIONS):
                raise AccessDenied('message_denied')
            boundary = self._boundary_for(msg['tab'], msg['origin'])
            operation = msg['operation']
            if operation == 'start':
                return self._start(boundary)
            if operation == 'abandon':
                return self._abandon()
            if operation == 'cancel':
                return self.detach('cancelled')
            if operation == 'interrupt':
                return self.detach('interrupted')
            if self._scope is not None:
                self._check(boundary)
            if operation == 'return':
                return self._return(boundary)
            return self._reply('ok')
        except AccessDenied as exc:
            self._stop(str(exc))
        except _FAILURES:
            self._stop('local_access_unavailable')
        return self._reply('blocked')

    def current(self, tab, origin):
        """Trusted local UI liveness check; never consumes or extends authority."""
        try:
            self._check(self._boundary_for(tab, origin))
            if self.state != 'authorized':
                raise AccessDenied('authorization_required')
            return True
        except AccessDenied as exc:
            self._stop(str(exc))
        except _FAILURES:
            self._stop('local_access_unavailable')
        return False

    def consume(self, tab, origin):
        """Trusted parent only: burn even a failed attempt, then return the scope.

        The parent must use this solely for reversible local traveler entry and
        detach before handing back control. No grant or private scope is emitted
        by ``handle``, and no selection can be supplied by its caller.
        """
        try:
            self._check(self._boundary_for(tab, origin))
            if self.state != 'authorized':
                raise AccessDenied('authorization_required')
            choice = self._scope
            self._stop('consumed')
            self.state = 'handoff'
            return choice
        except AccessDenied as exc:
            self._stop(str(exc))
            raise
        except _FAILURES:
            self._stop('local_access_unavailable')
            raise AccessDenied('local_access_unavailable') from None
