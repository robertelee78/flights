"""Operator-only browser handoff. No website access or credential handling."""
import time
from pathlib import Path

from flights import manager

from flights.capabilities import Matrix
from flights.private import ConsentError, dialog


ORIGINS = {'https://www.delta.com': 'delta', 'https://www.virginatlantic.com': 'virgin-atlantic'}
SCHEMA = 'flights-signin/v1'


class SignIn:
    def __init__(self, directory, approve=dialog, clock=time.monotonic):
        self.matrix = Matrix(directory)
        self.status_path = Path(directory) / 'signin-status.json'
        self.approve = approve
        self.clock = clock
        self.pending = None

    def _report(self, phase):
        # A single short-lived diagnostic, never an authorization or page observation.
        manager.save(self.status_path, dict(phase=phase, recorded_at=int(time.time())))

    def handle(self, message):
        result = self._handle(message)
        self._report(result['reason'])
        return result

    def detach(self, reason):
        self.pending = None
        return dict(status='blocked', reason=reason)

    def _handle(self, message):
        pending, self.pending = self.pending, None
        if (not isinstance(message, dict) or message.keys() != {'schema','operation','tab','origin'}
                or message['schema'] != SCHEMA or type(message['tab']) is not int or message['tab'] <= 0
                or not isinstance(message['origin'],str) or message['origin'] not in ORIGINS):
            return self.detach('invalid_trial')
        site = ORIGINS[message['origin']]
        enabled, generation = self.matrix.switch(site)
        scope = site, message['tab'], generation
        if not enabled:
            return self.detach('site_disabled')
        try:
            if message['operation'] == 'start':
                self._report('start_confirmation_requested')
                if self.approve('Check airline access?', site + '\nKeep your existing sign-in. Only sign in if the airline asks. No page reading, fare selection or checkout. Return on this tab within five minutes.') is None:
                    return self.detach('cancelled')
                if self.matrix.switch(site) != (True,generation):
                    return self.detach('site_changed')
                self.pending = scope, self.clock()+300
                return dict(status='detached',reason='manual_sign_in')
            if message['operation'] != 'return' or not pending or pending[0] != scope or self.clock() >= pending[1]:
                return self.detach('fresh_trial_required')
            self._report('return_confirmation_requested')
            if self.approve('Confirm your account locally', site + '\nI verified this is my intended signed-in account. If unsure, cancel. Nothing will read this account or act on it.') is None:
                return self.detach('account_unconfirmed')
            if self.clock() >= pending[1] or self.matrix.switch(site) != (True,generation):
                return self.detach('expired_or_revoked')
            return dict(status='detached', reason='account_confirmed_by_traveler')
        except ConsentError:
            return self.detach('private_dialog_unavailable')
