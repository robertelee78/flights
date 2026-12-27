"""Synthetic snapshot lifecycle and bounded read-only projection scenarios."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from flights.ledger import Ledger
from flights.ordering import order
from flights.snapshots import SnapshotError, load, save, view
from flights.storage import RETENTION_SECONDS, Storage
from test_storage import IsolatedProtection


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flights-snapshot-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.now = 2_000_000_000
        self.protection = IsolatedProtection()
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.addCleanup(lambda: self.store.close())
        self.sequence = 0

    def row(self, identity='sale-a', **changes):
        row = dict(
            id=identity, revision=1, state='eligible', reasons=[],
            observed_at=self.now - 30, current_until=self.now + 870,
            compare_until=self.now + 86370, total_minor=10000, currency='USD',
            dates=['2027-04-10', '2027-04-20'], offset=0, nights=10,
            party=['traveler-ref'], restrictions='terms-fingerprint',
            ticket_shape='round_trip', overnight=[False, False],
            cabins=['business', 'business'], stops=[1, 0], fit='fit-verified',
            product=0, processes=1, buffer_minutes=40, elapsed_minutes=900,
            preferred_region=True, fallback=[False, False], primary_closed=[True, True],
            branch_id='branch-a',
            path=[dict(seller='Synthetic Air', offer='opaque-offer', refresh_required=True)],
            segments=[
                dict(id='s1', origin='AAA', destination='BBB', direction='outbound',
                     departure='2027-04-10T01:00:00+00:00', arrival='2027-04-10T05:00:00+00:00',
                     seating=dict(state='fit-verified', proposals=[dict(assignment={'traveler-ref': '1A'})]),
                     features=dict(seat_type='lie_flat'), seat_rows=[dict(row=1, blocks=[['1A']])]),
                dict(id='s2', origin='BBB', destination='CCC', direction='outbound',
                     seating=dict(state='fit-verified', proposals=[])),
                dict(id='r1', origin='CCC', destination='AAA', direction='return',
                     seating=dict(state='fit-verified', proposals=[])),
            ],
            tickets=[
                dict(ticket='ticket-a', seller='Synthetic Air', segments=['s1', 's2'],
                     currency='USD', total_minor=6000, age_seconds=30,
                     lines=[
                         dict(id='seat-s1', kind='seat', amount_minor=100, quantity=1,
                              included=False, subtotal_minor=100, applies_to=['s1']),
                         dict(id='seat-s2', kind='seat', amount_minor=200, quantity=1,
                              included=False, subtotal_minor=200, applies_to=['s2']),
                         dict(id='bag-ticket', kind='bag', amount_minor=500, quantity=1,
                              included=True, subtotal_minor=0, applies_to=['ticket-a']),
                     ]),
                dict(ticket='ticket-b', seller='Synthetic Air', segments=['r1'],
                     currency='USD', total_minor=4000, age_seconds=30, lines=[]),
            ],
            transfers=[dict(segments=['s1', 's2'], decision='compliant', scope={'ticket': 'ticket-a'})],
        )
        row.update(changes)
        return row

    def coverage(self):
        return dict(total=1, closed=1, missing=0, complete=True, unresolved=0,
                    conditional=0, known_holes=[], denominators=['denominator-a'],
                    statement='complete within listed sources and scope', sources=['synthetic-air'],
                    policy_revision='policy-a', authority='supplied-only')

    def save(self, rows=None, run_id='trip-a', revision=1, request_id=None, coverage=None):
        self.sequence += 1
        rows = rows if rows is not None else [self.row()]
        return save(self.store, run_id, revision, request_id or 'snapshot-request-' + str(self.sequence),
                    rows, coverage if coverage is not None else self.coverage(), order(rows, self.now), self.now)

    def load(self, snapshot, run_id='trip-a', revision=1):
        return load(self.store, run_id, revision, snapshot['id'], self.now)

    def plan(self, ledger, revision=1, expires_in=3600):
        return ledger.execute('plan', 'plan-' + str(revision), 'trip-a', revision,
                              dict(request={}, policy_revision='policy-a', tasks=[], expires_in=expires_in))

    def test_save_without_plan_persists_full_detached_snapshot_across_reopen(self):
        rows = [self.row()]
        coverage = self.coverage()
        snapshot = self.save(rows=rows, coverage=coverage)
        original = deepcopy(snapshot)
        rows[0]['tickets'][0]['lines'][0]['amount_minor'] = 999999
        coverage['known_holes'].append('changed-by-caller')
        snapshot['rows'][0]['segments'][0]['origin'] = 'ZZZ'
        self.store.close()
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.assertEqual(self.load(original), original)
        self.assertEqual(original['run_id'], 'trip-a')
        self.assertEqual(original['rows'][0]['tickets'][0]['lines'][0]['amount_minor'], 100)
        self.assertEqual(original['ordering'], order([self.row()], self.now))

    def test_request_replay_ignores_computed_ages_without_renewing_handle(self):
        rows = [self.row()]
        snapshot = self.save(rows=rows, request_id='same-request')
        self.now += 20
        replay_rows = deepcopy(rows)
        for ticket in replay_rows[0]['tickets']:
            ticket['age_seconds'] += 20
        self.assertEqual(self.save(rows=replay_rows, request_id='same-request'), snapshot)
        self.assertEqual(self.load(snapshot)['as_of'], self.now - 20)
        changed = deepcopy(rows)
        changed[0]['total_minor'] += 1
        with self.assertRaises(SnapshotError):
            self.save(rows=changed, request_id='same-request')
        with self.assertRaises(SnapshotError):
            self.save(rows=rows, run_id='trip-b', request_id='same-request')
        self.now = snapshot['expires_at']
        with self.assertRaises(SnapshotError):
            self.save(rows=rows, request_id='same-request')

    def test_new_snapshot_invalidates_old_handle_and_old_request_replay(self):
        rows = [self.row()]
        old = self.save(rows=rows, request_id='old-request')
        new = self.save(rows=rows)
        self.assertNotEqual(old['id'], new['id'])
        with self.assertRaises(SnapshotError):
            self.load(old)
        with self.assertRaises(SnapshotError):
            self.save(rows=rows, request_id='old-request')
        self.assertEqual(self.load(new), new)

    def test_wrong_trip_revision_and_revision_rollback_are_refused(self):
        snapshot = self.save()
        for run_id, revision in [('trip-b', 1), ('trip-a', 2)]:
            with self.subTest(run_id=run_id, revision=revision), self.assertRaises(SnapshotError):
                self.load(snapshot, run_id=run_id, revision=revision)
        newer = self.save(revision=2)
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        with self.assertRaises(SnapshotError):
            self.save(revision=1)
        self.assertEqual(self.load(newer, revision=2), newer)

    def test_history_is_preserved_but_handle_ends_at_next_comparison_transition(self):
        rows = [self.row(observed_at=self.now - 1000, current_until=self.now - 1,
                         compare_until=self.now + 50)]
        snapshot = self.save(rows=rows)
        self.assertEqual(snapshot['expires_at'], self.now + 50)
        self.assertEqual(snapshot['rows'][0]['state'], 'eligible')
        self.assertEqual(snapshot['ordering']['current']['picks'], [])
        self.assertTrue(snapshot['ordering']['as_observed']['picks'])
        self.now += 49
        self.assertEqual(self.load(snapshot), snapshot)
        self.now += 1
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        self.assertEqual(snapshot['rows'], rows)

    def test_current_transition_and_seller_deadline_expire_handle_exactly(self):
        rows = [self.row(current_until=self.now + 5)]
        snapshot = self.save(rows=rows)
        self.assertEqual(snapshot['expires_at'], self.now + 5)
        self.now += 5
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        historical = self.save(rows=rows)
        self.assertTrue(historical['ordering']['as_observed']['picks'])
        seller = self.save(rows=[self.row(current_until=self.now + 7, compare_until=self.now + 7)])
        self.assertEqual(seller['expires_at'], self.now + 7)
        self.now += 7
        with self.assertRaises(SnapshotError):
            self.load(seller)

    def test_handle_never_exceeds_fifteen_minutes_and_rejects_clock_rewind(self):
        rows = [self.row(observed_at=self.now, current_until=self.now + 900,
                         compare_until=self.now + 86400)]
        snapshot = self.save(rows=rows)
        self.assertEqual(snapshot['expires_at'], self.now + 900)
        self.now -= 1
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        self.now = snapshot['expires_at']
        with self.assertRaises(SnapshotError):
            self.load(snapshot)

    def test_unpriced_and_preexpired_seating_rows_remain_available(self):
        rows = [self.row('unpriced', state='lead', total_minor=None, current_until=0,
                         compare_until=0, path=[], tickets=[]),
                self.row('stale-seats', state='conditional', observed_at=self.now,
                         current_until=self.now - 200, compare_until=self.now + 100)]
        snapshot = self.save(rows=rows)
        self.assertEqual(self.load(snapshot)['rows'], rows)
        self.assertEqual([row['id'] for row in view(snapshot, {'snapshot_id': snapshot['id']})['rows']],
                         ['unpriced', 'stale-seats'])

    def test_ledger_cancellation_generation_and_revision_changes_invalidate(self):
        ledger = Ledger(self.store, clock=lambda: self.now)
        self.plan(ledger)
        snapshot = self.save()
        with self.store.transaction() as db:
            db.execute('UPDATE ledger_runs SET generation=generation+1 WHERE run_id=?', ('trip-a',))
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        snapshot = self.save()
        self.plan(ledger, revision=2)
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        with self.assertRaises(SnapshotError):
            self.save(revision=1)
        latest = self.save(revision=2)
        ledger.execute('cancel', 'cancel-request', 'trip-a', 2, {})
        with self.assertRaises(SnapshotError):
            self.load(latest, revision=2)
        with self.assertRaises(SnapshotError):
            self.save(revision=2)

    def test_new_ledger_binding_and_ledger_deadline_are_enforced(self):
        unbound = self.save()
        ledger = Ledger(self.store, clock=lambda: self.now)
        self.plan(ledger, expires_in=3)
        with self.assertRaises(SnapshotError):
            self.load(unbound)
        snapshot = self.save()
        self.assertEqual(snapshot['expires_at'], self.now + 3)
        self.now += 3
        with self.assertRaises(SnapshotError):
            self.load(snapshot)

    def test_retention_boundary_is_checked_even_before_storage_reopens(self):
        self.store.create_run('trip-a')
        with self.store.transaction() as db:
            db.execute('UPDATE storage_runs SET created_at=? WHERE id=?',
                       (self.now - RETENTION_SECONDS + 1, 'trip-a'))
        snapshot = self.save()
        self.now += 1
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        with self.assertRaises(SnapshotError):
            self.save()
        self.store.expire()
        self.assertEqual(self.store.connection.execute('SELECT count(*) FROM ranking_snapshots').fetchone()[0], 0)

    def test_watch_retention_overrides_pin_but_normal_pin_is_retained(self):
        self.store.create_run('trip-a', pinned=True, watch_id='watch-a',
                              watch_expires_at=self.now - RETENTION_SECONDS + 1)
        snapshot = self.save()
        self.now += 1
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        self.store.create_run('pinned-trip', pinned=True)
        with self.store.transaction() as db:
            db.execute('UPDATE storage_runs SET created_at=? WHERE id=?',
                       (self.now - RETENTION_SECONDS - 1, 'pinned-trip'))
        pinned = self.save(run_id='pinned-trip')
        self.assertEqual(self.load(pinned, run_id='pinned-trip'), pinned)

    def test_purge_and_lost_storage_protection_refuse_reads(self):
        snapshot = self.save()
        self.protection.locked = True
        with self.assertRaises(SnapshotError) as error:
            self.load(snapshot)
        self.assertNotIn('synthetic', str(error.exception))
        self.protection.locked = False
        self.store.purge_run('trip-a')
        with self.assertRaises(SnapshotError):
            self.load(snapshot)
        self.assertEqual(self.store.connection.execute('SELECT count(*) FROM ranking_snapshot_heads').fetchone()[0], 0)

    def test_pagination_visits_rejected_provisional_and_suppressed_ids_once(self):
        rows = [self.row('winner'), self.row('suppressed', total_minor=20000),
                self.row('rejected', state='rejected', reasons=['hard-failure']),
                self.row('provisional', fallback=[True, True], primary_closed=[False, False],
                         cabins=['international_first', 'international_first'])]
        snapshot = self.save(rows=rows)
        self.assertIn('suppressed', snapshot['ordering']['current']['suppressed'])
        self.assertIn('provisional', snapshot['ordering']['current']['provisional'])
        cursor, seen = None, []
        while True:
            payload = dict(snapshot_id=snapshot['id'], limit=1)
            if cursor is not None:
                payload['cursor'] = cursor
            page = view(snapshot, payload)
            self.assertEqual(page['total'], 4)
            self.assertEqual(page['hidden_count'], 0)
            seen.extend(row['id'] for row in page['rows'])
            cursor = page['next_cursor']
            if cursor is None:
                break
        self.assertEqual(seen, [row['id'] for row in rows])
        self.assertEqual(len(set(seen)), 4)

    def test_page_carries_horizon_labels_ages_scopes_and_native_suppression_totals(self):
        rows = [self.row('winner'), self.row('suppressed', total_minor=20000)]
        snapshot = self.save(rows=rows)
        page = view(snapshot, dict(snapshot_id=snapshot['id'], limit=1))
        summary = page['rows'][0]
        self.assertEqual(summary['age_seconds'], 30)
        self.assertIn('lowest_total', summary['labels']['current'])
        self.assertEqual(summary['route'], [dict(direction='outbound', airports=['AAA', 'BBB', 'CCC']),
                                            dict(direction='return', airports=['CCC', 'AAA'])])
        self.assertEqual(summary['scope']['party'], ['traveler-ref'])
        for field in ('tickets', 'segments', 'transfers', 'path'):
            self.assertNotIn(field, summary)
        current = page['ordering']['current']
        self.assertEqual(current['suppressed_count'], 1)
        self.assertEqual(current['suppressed_best_totals']['USD'][0]['total_minor'], 20000)
        self.assertEqual(current['ages_seconds'], {'winner': 30})
        suppressed = view(snapshot, dict(snapshot_id=snapshot['id'], cursor=page['next_cursor']))
        self.assertIn('suppressed', suppressed['ordering']['current']['suppressed'])
        self.assertNotIn('winner', suppressed['ordering']['current']['savings'])

    def test_foreign_and_malformed_cursors_and_detail_pagination_are_refused(self):
        snapshot = self.save(rows=[self.row('a'), self.row('b')])
        cursor = view(snapshot, dict(snapshot_id=snapshot['id'], limit=1))['next_cursor']
        newer = self.save(rows=[self.row('a'), self.row('b')])
        for payload in [dict(snapshot_id=newer['id'], cursor=cursor),
                        dict(snapshot_id=snapshot['id'], cursor=snapshot['id'] + ':0'),
                        dict(snapshot_id=snapshot['id'], cursor=snapshot['id'] + ':999'),
                        dict(snapshot_id=snapshot['id'], cursor=snapshot['id'] + ':+1'),
                        dict(snapshot_id=snapshot['id'], cursor='unrelated'),
                        dict(snapshot_id=snapshot['id'], limit=True),
                        dict(snapshot_id=snapshot['id'], limit=101),
                        dict(snapshot_id=snapshot['id'], offer_id='a', limit=1),
                        dict(snapshot_id=snapshot['id'], section='fare'),
                        dict(snapshot_id='wrong-handle')]:
            with self.subTest(payload=payload), self.assertRaises(SnapshotError):
                view(snapshot if payload['snapshot_id'] != newer['id'] else newer, payload)

    def test_fare_only_lookup_preserves_required_fee_lines_without_route_or_seating(self):
        snapshot = self.save()
        fare = view(snapshot, dict(snapshot_id=snapshot['id'], offer_id='sale-a', section='fare'))
        self.assertEqual(fare['tickets'][0]['lines'][0]['subtotal_minor'], 100)
        self.assertEqual(fare['tickets'][0]['lines'][2]['subtotal_minor'], 0)
        self.assertEqual(fare['total_minor'], 10000)
        self.assertEqual(fare['offer_revision'], 1)
        for field in ('segments', 'transfers', 'seating', 'coverage', 'ordering', 'rows'):
            self.assertNotIn(field, fare)
        fare['tickets'][0]['lines'][0]['subtotal_minor'] = 999
        self.assertEqual(snapshot['rows'][0]['tickets'][0]['lines'][0]['subtotal_minor'], 100)

    def test_segment_details_never_include_unrelated_segments_or_sections(self):
        snapshot = self.save()
        payload = dict(snapshot_id=snapshot['id'], offer_id='sale-a', segment_id='s1')
        route = view(snapshot, dict(payload, section='route'))
        self.assertEqual([segment['id'] for segment in route['segments']], ['s1'])
        self.assertNotIn('seating', route['segments'][0])
        self.assertNotIn('seat_rows', route['segments'][0])
        seats = view(snapshot, dict(payload, section='seats'))
        self.assertEqual([segment['id'] for segment in seats['segments']], ['s1'])
        self.assertEqual(seats['segments'][0]['seating']['state'], 'fit-verified')
        self.assertNotIn('origin', seats['segments'][0])
        fare = view(snapshot, dict(payload, section='fare'))
        self.assertEqual([ticket['ticket'] for ticket in fare['tickets']], ['ticket-a'])
        self.assertEqual(fare['tickets'][0]['segments'], ['s1'])
        self.assertEqual([line['id'] for line in fare['tickets'][0]['lines']], ['seat-s1', 'bag-ticket'])
        self.assertEqual(fare['total_scope'], 'whole_party_itinerary')
        transfer = view(snapshot, dict(payload, section='transfer'))
        self.assertEqual(len(transfer['transfers']), 1)
        unrelated = view(snapshot, dict(payload, segment_id='r1', section='transfer'))
        self.assertEqual(unrelated['transfers'], [])
        for result in (route, seats, fare, transfer):
            self.assertNotIn('rows', result)
            self.assertNotIn('coverage', result)
        for change in (dict(segment_id='missing'), dict(offer_id='missing'), dict(section=[])):
            with self.subTest(change=change), self.assertRaises(SnapshotError):
                view(snapshot, dict(payload, **change))

    def test_arbitrary_storage_records_profiles_and_unknown_fields_are_never_projected(self):
        self.store.create_run('trip-a')
        self.store.put_profile('profile', {'name': 'SYNTHETIC_PRIVATE_NAME', 'passport': 'SYNTHETIC_PRIVATE_NUMBER'})
        self.store.put_record('unrelated-record', 'trip-a', 'arbitrary', {'body': 'SYNTHETIC_ARBITRARY_CONTENT'})
        snapshot = self.save()
        self.assertNotIn('SYNTHETIC_', str(snapshot))
        self.assertNotIn('SYNTHETIC_', str(view(snapshot, {'snapshot_id': snapshot['id']})))
        for kwargs in (dict(rows=[self.row(name='SYNTHETIC_PRIVATE_NAME')]),
                       dict(coverage=dict(self.coverage(), passport='SYNTHETIC_PRIVATE_NUMBER'))):
            with self.subTest(kwargs=kwargs), self.assertRaises(SnapshotError) as error:
                self.save(**kwargs)
            self.assertNotIn('SYNTHETIC_', str(error.exception))
        with self.assertRaises(SnapshotError):
            load(self.store, 'trip-a', 1, 'unrelated-record', self.now)

    def test_duplicate_offer_and_segment_ids_are_refused(self):
        for rows in ([self.row(), self.row()],
                     [self.row(segments=[dict(id='same'), dict(id='same')])]):
            with self.subTest(rows=rows), self.assertRaises(SnapshotError):
                self.save(rows=rows)

    def test_empty_snapshot_has_one_complete_empty_page(self):
        snapshot = self.save(rows=[])
        page = view(snapshot, {'snapshot_id': snapshot['id']})
        self.assertEqual(page['rows'], [])
        self.assertEqual(page['total'], 0)
        self.assertIsNone(page['next_cursor'])


if __name__ == '__main__':
    unittest.main()
