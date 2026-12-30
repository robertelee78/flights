"""Synthetic inquiries and app replies only; no Safari, signing or live account."""
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from flights import manager, safari_research as research, safari_setup
from flights.storage import Storage
from test_storage import IsolatedProtection


def inquiry(**changes):
    value = {'run': 'run_1', 'revision': 3, 'market': 'US', 'kind': 'awards', 'program': 'delta-skymiles',
             'origin': 'BOS', 'destination': 'AMS', 'outbound': '2027-03-10', 'returnDate': '2027-03-17',
             'cabin': 'economy', 'adults': 2, 'children': []}
    value.update(changes)
    return value


def record(site='delta', source=None):
    source = source or inquiry()
    return {'site': research.SITES[site], 'kind': source['kind'], 'program': source['program'],
            'run': source['run'], 'revision': source['revision'], 'market': source['market'],
            'origin': source['origin'], 'destination': source['destination'], 'outbound': source['outbound'],
            'return_date': source['returnDate'], 'cabin': source['cabin'], 'adults': source['adults'],
            'children': source['children'], 'observed_at': 1800000000,
            'offers': [{'id': 'offer-1', 'points': 154400, 'displayed_points': 154400, 'currency': 'USD',
                        'taxes_minor': 28800, 'legs': [{'date': '2027-03-10', 'operating': 'DL256',
                        'marketed': '', 'cabin': 'economy', 'brand': 'delta-main', 'departure': '19:20',
                        'arrival': '08:15', 'arrival_date': '2027-03-11', 'stops': 0}], 'gaps': []}],
            'gaps': ['return-not-selected']}


class InquiryValidation(unittest.TestCase):
    def test_accepts_awards_and_terms(self):
        self.assertEqual(research.validate(inquiry()), inquiry())
        terms = inquiry(kind='terms', program='amex-mr', origin='', destination='', outbound='',
                        returnDate='', cabin='', children=[])
        self.assertEqual(research.validate(terms), terms)

    def test_rejects_forged_or_malformed_fields(self):
        for change in [{'approval': True}, {'revision': True}, {'revision': -1}, {'revision': 1_000_001},
                       {'run': 'bad token'}, {'market': 'us'}, {'kind': 'fares'}, {'cabin': 'main'},
                       {'origin': 'bos'}, {'origin': 'BOS', 'destination': 'BOS'}, {'outbound': '2027-13-10'},
                       {'returnDate': '2027-03-01'}, {'adults': 0}, {'adults': 9, 'children': [8]},
                       {'children': [1]}, {'children': [18]}, {'program': 'Delta Skymiles'}]:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    research.validate(inquiry(**change))
        with self.assertRaises(ValueError):
            research.validate(inquiry(kind='terms', origin='BOS'))
        with self.assertRaises(ValueError):
            research.validate([inquiry()])


class EvidenceBinding(unittest.TestCase):
    def test_echo_must_match_the_exact_inquiry(self):
        evidence = record()
        self.assertEqual(research.record('delta', inquiry(), evidence), evidence)
        for change in [{'run': 'run_2'}, {'revision': 4}, {'site': research.SITES['virgin']},
                       {'origin': 'JFK'}, {'adults': 3}, {'cabin': 'business'}]:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    research.record('delta', inquiry(), {**evidence, **change})

    def test_malformed_or_unbounded_evidence_is_refused(self):
        evidence = record()
        for mutate in [lambda e: e.pop('gaps'), lambda e: e.update(offers='x'), lambda e: e.update(observed_at=0),
                       lambda e: e['offers'][0].update(points=-1),
                       lambda e: e['offers'][0].update(currency='usd'),
                       lambda e: e['offers'][0]['legs'][0].update(operating='dl256'),
                       lambda e: e['offers'][0]['legs'][0].update(arrival_date='2027-03-09'),
                       lambda e: e['offers'][0]['legs'][0].update(stops=4),
                       lambda e: e['offers'][0]['gaps'].append('Bad Token'),
                       lambda e: e.update(offers=[e['offers'][0], e['offers'][0]]),
                       lambda e: e.update(gaps=['extra'] * 13)]:
            candidate = copy.deepcopy(evidence)
            mutate(candidate)
            with self.assertRaises(ValueError):
                research.record('delta', inquiry(), candidate)


class Command(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-research-unit-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.output = io.StringIO()
        self.calls = []
        self.reply = subprocess.CompletedProcess([], 0, '', '')
        self.persisted = []
        self.start(patch.object(manager, 'mutation_lock', contextlib.nullcontext))
        self.start(patch.object(manager, 'load_receipt', return_value={'integrations': {'safari': {'synthetic': True}}}))
        self.start(patch.object(safari_setup, 'app_path', return_value=self.base / 'Flights.app'))
        self.start(patch('flights.update.pending_update', return_value=False))
        self.start(patch.object(research, 'persist', side_effect=self.save))
        self.start(patch.object(safari_setup, '_command', side_effect=self.command))

    def start(self, mock):
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def save(self, evidence):
        self.persisted.append(evidence)
        return 'research:' + 'a' * 32

    def command(self, args, timeout=30, input=None):
        self.calls.append((args, timeout, input))
        return self.reply

    def invoke(self, site='delta', payload=None, raw=None):
        source = io.StringIO(raw if raw is not None else json.dumps(payload if payload is not None else inquiry()))
        return research.main(site, source=source, output=self.output)

    def test_invalid_stdin_never_runs_the_app(self):
        for raw in ['not json', '[]', '{"run":"x"}', '{"a":1}' * 4000]:
            self.output.seek(0); self.output.truncate(0)
            self.assertEqual(self.invoke(raw=raw), 2)
            self.assertEqual(json.loads(self.output.getvalue()), {'site': 'delta', 'status': 'invalid-inquiry'})
        self.assertEqual(self.calls, [])

    def test_success_passes_only_the_inquiry_and_prints_sanitized_evidence(self):
        evidence = record()
        self.reply = subprocess.CompletedProcess([], 0, 'researched\n' + json.dumps(evidence) + '\n', '')
        self.assertEqual(self.invoke(), 0)
        args, timeout, sent = self.calls[0]
        self.assertEqual(args[-2:], ['--research', 'delta'])
        self.assertEqual(timeout, 170)
        self.assertEqual(json.loads(sent), inquiry())
        printed = json.loads(self.output.getvalue())
        self.assertEqual(printed['status'], 'researched')
        self.assertEqual(printed['account_only'], True)
        self.assertEqual(printed['evidence'], evidence)
        self.assertEqual(printed['record'], 'research:' + 'a' * 32)
        self.assertEqual(self.persisted, [evidence])

    def test_scope_drift_or_malformed_record_is_unconfirmed_and_not_stored(self):
        drifted = {**record(), 'run': 'other-run'}
        self.reply = subprocess.CompletedProcess([], 0, 'researched\n' + json.dumps(drifted) + '\n', '')
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(json.loads(self.output.getvalue()), {'site': 'delta', 'status': 'unconfirmed'})
        self.assertEqual(self.persisted, [])
        self.output.seek(0); self.output.truncate(0)
        self.reply = subprocess.CompletedProcess([], 0, 'researched\nnot-json\n', '')
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.persisted, [])

    def test_grant_refusals_and_failures_map_to_exit_codes(self):
        for status, code in [('auth-required', 2), ('unbound', 2), ('mismatch', 2), ('busy', 2),
                             ('unsupported', 2), ('no-extension-reply', 1), ('failed', 1), ('', 1)]:
            self.output.seek(0); self.output.truncate(0)
            self.reply = subprocess.CompletedProcess([], code, status + ('\n' if status else ''), '')
            self.assertEqual(self.invoke(), code, status)
            expected = status if code == 2 else 'failed'
            self.assertEqual(json.loads(self.output.getvalue()), {'site': 'delta', 'status': expected})

    def test_storage_failure_withholds_evidence(self):
        self.reply = subprocess.CompletedProcess([], 0, 'researched\n' + json.dumps(record()) + '\n', '')
        with patch.object(research, 'persist', side_effect=OSError('locked')):
            self.assertEqual(self.invoke(), 1)
        self.assertEqual(json.loads(self.output.getvalue()), {'site': 'delta', 'status': 'private-storage-unavailable'})

class Persistence(unittest.TestCase):
    def test_persist_keeps_scoped_evidence_in_private_storage_only(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-research-store-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve() / 'state'
        evidence = record()
        with patch.object(research, 'Storage', side_effect=lambda: Storage(root, protection=IsolatedProtection())):
            first = research.persist(evidence)
            second = research.persist(evidence)
        self.assertEqual(first, second)
        self.assertTrue(first.startswith('research:'))
        with Storage(root, protection=IsolatedProtection()) as store:
            rows = store.connection.execute(
                "SELECT run_id, payload FROM storage_records WHERE kind='research-evidence'").fetchall()
            runs = store.connection.execute('SELECT id FROM storage_runs').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'run_1')
        self.assertEqual(json.loads(rows[0][1]), {'adapter': 'safari-research-v1', 'account_only': True,
                                                  'evidence': evidence})
        self.assertEqual([run[0] for run in runs], ['run_1'])


if __name__ == '__main__':
    unittest.main()
