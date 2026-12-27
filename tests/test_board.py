from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from flights import board, public_search, ranking, snapshots
from flights.storage import Storage
from test_ranking import research
from test_storage import IsolatedProtection


class BoardRequest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name).resolve()
        def local():
            return Storage(root=home/'protected', protection=IsolatedProtection())
        now = int(time.time())
        with local() as store:
            values = ranking.build(research(now),now)
            self.snapshot = snapshots.save(store,'case',1,'rank',*values,now)
        self.request = dict(schema='flights/v1', operation='board', run_id='case', request_id='show', revision=1,
                            payload=dict(snapshot_id=self.snapshot['id']))
        self.session = self.enterContext(closing(board.BoardSession()))
        self.enterContext(patch.dict(os.environ, {'XDG_STATE_HOME':str(home)}))
        self.enterContext(patch.object(board,'Storage',side_effect=local))
        self.enterContext(patch.object(board,'_enrolled', return_value={}))
        self.confirm = self.enterContext(patch.object(board.private,'dialog',return_value={}))
        self.show = self.enterContext(patch.object(self.session,'_show'))

    def call(self, current=lambda: True):
        return public_search.respond(json.dumps(self.request).encode(),current,self.session)

    def test_exact_snapshot_only_and_no_page_or_identity_in_reply(self):
        result = self.call()
        self.assertEqual(result['status'],'ok')
        self.assertEqual(result['result']['total'],len(self.snapshot['rows']))
        self.assertEqual(result['result']['snapshot_id'],self.snapshot['id'])
        self.assertEqual(result['authority'],'read-only')
        self.assertNotIn('adult1',json.dumps(result))
        self.assertNotIn('html',json.dumps(result))
        self.show.assert_called_once()

    def test_no_alternate_payload_or_approval_or_cross_run(self):
        self.request['payload']['approved']=True
        self.assertEqual(self.call()['reason'],'board-snapshot-required')
        self.request['payload'].pop('approved')
        self.request['run_id']='foreign'
        self.assertEqual(self.call()['reason'],'refresh-comparison')
        self.confirm.assert_not_called()
        self.show.assert_not_called()

    def test_confirmation_denial_or_host_drift_never_opens(self):
        self.confirm.return_value=None
        self.assertEqual(self.call()['reason'],'board-cancelled')
        self.confirm.return_value={}
        self.assertEqual(self.call(iter([True,False]).__next__)['reason'],'qualified-session-required')
        self.show.assert_not_called()
