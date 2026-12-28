import json
import tempfile
import unittest
from flights.signin import SignIn, SCHEMA

class ManualTrial(unittest.TestCase):
    def setUp(self):
        self.now=0
        self.approved=True
        self.trial=SignIn(self.enterContext(tempfile.TemporaryDirectory()),lambda *_:{} if self.approved else None,lambda:self.now)

    def send(self,op,**changes):
        msg=dict(schema=SCHEMA,operation=op,tab=42,origin='https://www.delta.com')
        return self.trial.handle({**msg,**changes})

    def test_return_is_one_use_and_never_grants_access(self):
        self.assertEqual(self.send('start')['reason'],'manual_sign_in')
        self.assertEqual(self.send('return'),dict(status='detached',reason='account_confirmed_by_traveler'))
        self.assertEqual(self.send('return')['status'],'blocked')

    def test_only_local_dialog_progress_is_reported(self):
        def phase():
            data=json.loads(self.trial.status_path.read_text())
            self.assertEqual(set(data),{'phase','recorded_at'})
            return data['phase']
        phases=[]
        self.trial.approve=lambda *_: phases.append(phase()) or {}
        self.send('start')
        self.assertEqual(phase(),'manual_sign_in')
        self.send('return')
        self.assertEqual(phases,['start_confirmation_requested','return_confirmation_requested'])
        self.assertEqual(phase(),'account_confirmed_by_traveler')
        self.assertEqual(self.trial.status_path.stat().st_mode & 0o077,0)

    def test_wrong_tab_site_and_forged_confirmation_burn_trial(self):
        for change in [dict(tab=41),dict(origin='https://www.virginatlantic.com'),dict(approved=True),dict(origin='https://www.delta.com.example')]:
            self.send('start')
            self.assertEqual(self.send('return',**change)['status'],'blocked')
            self.assertEqual(self.send('return')['status'],'blocked')

    def test_expiry_cancellation_mismatch_and_revocation(self):
        self.send('start'); self.now=300
        self.assertEqual(self.send('return')['status'],'blocked')
        self.send('start'); self.send('cancel')
        self.assertEqual(self.send('return')['status'],'blocked')
        self.send('start'); self.approved=False
        self.assertEqual(self.send('return')['reason'],'account_unconfirmed')
        self.approved=True; self.send('start')
        self.trial.matrix.set_enabled('delta',False)
        self.trial.matrix.set_enabled('delta',True)
        self.assertEqual(self.send('return')['status'],'blocked')
