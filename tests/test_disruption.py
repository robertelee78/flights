"""Synthetic normalized evidence only; no sites, private storage or notifications."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import unittest

from flights import class_evidence, disruption, ranking
from test_class_evidence import verified_case, NOW
from test_ranking import research


PATTERNS = ['central_adults_flanked_children', 'pairs_consecutive_rows']


def normalize(args):
    row = class_evidence.normalize(*args)
    row['watch_patterns'] = {'outbound': ['adult_child_pairs']}
    return row


def leg_specs(row):
    legs = []
    for leg, extra in zip(row['segments'], disruption.project(row)):
        value = {key: deepcopy(leg.get(key)) for key in (
            'id', 'origin', 'destination', 'date', 'equipment', 'configuration', 'cabin')}
        value.update(flight=leg['operating'])
        for field in ('departure', 'arrival'):
            value[field] = int(datetime.fromisoformat(leg[field]).timestamp())
            value[field + '_local'] = leg[field][:16]
        legs.append(dict(value, **extra))
    return legs


def spec_for(row):
    return dict(events=['equipment', 'schedule', 'seats', 'transfer', 'cancellation'],
                baseline=dict(observed_at=row['observed_at']), expires_at=NOW + 86400,
                legs=leg_specs(row))


def observe(leg, now=NOW):
    return dict(refreshed=leg, observed_at=now, current_until=now + 600, confidence='confirmed')


def by_kind(events):
    return {event['kind']: event for event in events}


class Disruption(unittest.TestCase):
    def setUp(self):
        self.args = verified_case(('protected', 'protected'))
        self.row = normalize(self.args)
        self.spec = spec_for(self.row)
        self.source = dict(leg=self.spec['legs'][1]['id'], action='schedule', access='attended')

    def detect(self, leg, now=NOW, spec=None):
        return by_kind(disruption.detect(spec or self.spec, self.source, observe(leg, now), now))

    def test_projection_preserves_real_ranking_and_class_order_without_aliases(self):
        rows, _, _ = ranking.build(research(NOW), NOW)
        row = next(item for item in rows if item['state'] == 'eligible')
        row['watch_patterns'] = {'outbound': PATTERNS}
        untouched = deepcopy(row)
        extra, = disruption.project(row)
        self.assertEqual(extra['seat_options'], dict(patterns=PATTERNS, feasible=[0, 1], state='fit-verified'))
        self.assertTrue(extra['layout_rows'])
        self.assertNotIn('assigned_seats', extra)
        self.assertEqual(row, untouched)
        extra['layout_rows'].clear()
        self.assertTrue(row['segments'][0]['seat_rows'])
        extras = disruption.project(self.row)
        self.assertEqual([len(item['transfers']) for item in extras], [1, 2, 1])
        self.assertEqual(set(extras[1]['terminals']), {'arrival', 'departure'})
        self.assertEqual(extras[1]['transfers'][0]['segments'], ['leg0', 'leg1'])
        self.assertEqual(extras[1]['transfers'][1]['segments'], ['leg1', 'leg2'])

    def test_same_type_refit_and_layout_change_are_independent_of_price(self):
        args = list(deepcopy(self.args))
        for packet in args[5]['seats']:
            packet['layout']['plans'][0]['configuration'] = 'refit'
            for fact in packet['layout']['observations']:
                if fact['kind'] in ('equipment', 'seat_map'):
                    fact['value']['configuration'] = 'refit'
            for rules in packet['rules'].values():
                rules['configuration'] = 'refit'
            for facts in packet['rights'].values():
                for fact in facts:
                    fact['scope']['configuration'] = 'refit'
        updated = normalize(args)
        new = leg_specs(updated)[1]
        self.assertEqual(new['equipment']['family'], self.spec['legs'][1]['equipment']['family'])
        event = self.detect(new)['equipment']
        self.assertEqual((event['state'], event['detail']['confidence']), ('active', 'confirmed'))
        self.assertIn('configuration-changed', event['detail']['reasons'])
        new = deepcopy(self.spec['legs'][1])
        baseline = deepcopy(self.spec)
        baseline['legs'][1]['topology_key'] = 'original-topology'
        new['topology_key'] = 'refitted-topology'
        self.assertEqual(self.detect(new, spec=baseline)['equipment']['detail']['reason'], 'layout-changed')

    def test_normalized_topology_catches_same_configuration_partition_refit(self):
        args = list(deepcopy(self.args))
        packet = args[5]['seats'][0]
        for geometry in (packet['layout']['plans'][0]['geometry'],
                         *[fact['value']['geometry'] for fact in packet['layout']['observations']
                           if fact['kind'] == 'seat_map']):
            for edge in geometry['edges']:
                if edge['kind'] == 'partition' and {edge['from'], edge['to']} == {'3D', '3G'}:
                    edge['value'] = True
        new = leg_specs(normalize(args))[1]
        old = self.spec['legs'][1]
        self.assertEqual((new['equipment'], new['configuration'], new['layout_rows']),
                         (old['equipment'], old['configuration'], old['layout_rows']))
        self.assertIsNotNone(old['topology_key'])
        self.assertNotEqual(new['topology_key'], old['topology_key'])
        self.assertEqual(self.detect(new)['equipment']['detail']['reason'], 'layout-changed')

    def test_schedule_terminal_and_broken_transfer_recompute_from_real_facts(self):
        args = list(deepcopy(self.args))
        args[5]['boundaries'][0]['check']['evidence']['departure_terminal']['value'] = 'T9'
        new = leg_specs(normalize(args))[1]
        events = self.detect(new)
        self.assertEqual(events['schedule']['detail']['reason'], 'departure-terminal-changed')
        self.assertEqual(events['transfer']['state'], 'active')
        self.assertEqual(events['equipment']['state'], 'recovered')
        args = list(deepcopy(self.args))
        first = args[0]['outbound'][0]
        onward = args[0]['outbound'][1]
        departure = datetime.fromisoformat(first['arrival']) + timedelta(minutes=119)
        onward['departure'] = departure.isoformat(timespec='minutes')
        args[5]['boundaries'][0]['check']['transfer']['departure']['at'] = onward['departure']
        args[5]['seats'][0]['layout']['segments'][1]['departure'] = onward['departure']
        new = leg_specs(normalize(args))[1]
        events = self.detect(new)
        self.assertIn('departure-changed', events['schedule']['detail']['reasons'])
        self.assertEqual(events['transfer']['state'], 'active')

    def test_multiple_schedule_changes_share_one_kind_and_safe_summary(self):
        new = deepcopy(self.spec['legs'][1])
        new['departure'] += 60
        new['arrival'] += 120
        new['terminals']['arrival']['value'] = 'PRIVATE-TERMINAL'
        new['terminals']['departure']['value'] = 'ANOTHER-PRIVATE-TERMINAL'
        events = self.detect(new)
        schedule = events['schedule']
        self.assertEqual(schedule['detail']['reason'], 'multiple-changes')
        self.assertEqual(schedule['detail']['reasons'], [
            'arrival-changed', 'arrival-terminal-changed', 'departure-changed', 'departure-terminal-changed'])
        serialized = json.dumps(events)
        for private in ('PRIVATE-TERMINAL', 'leg1', 'adult1', '1D', 'XX102'):
            self.assertNotIn(private, serialized)
        self.assertEqual(len([event for event in events.values() if event['kind'] == 'schedule']), 1)

    def test_public_timetable_is_inferred_never_cancellation_or_recovery(self):
        source = dict(self.source, access='public')
        old = self.spec['legs'][1]
        observation = dict(departure=old['departure_local'], arrival=old['arrival_local'],
                           equipment=deepcopy(old['equipment']), confidence='confirmed', cancellation=True)
        self.assertEqual(disruption.detect(self.spec, source, observation, NOW), [])
        observation['departure'] = '2033-05-19T22:30'
        observation['equipment']['subtype'] = 'A351'
        events = by_kind(disruption.detect(self.spec, source, observation, NOW))
        self.assertEqual(set(events), {'schedule', 'equipment'})
        self.assertTrue(all(event['state'] == 'active' and event['detail']['confidence'] == 'inferred'
                            for event in events.values()))
        self.assertEqual(disruption.detect(self.spec, source, {}, NOW), [])
        self.assertEqual(disruption.detect(self.spec, self.source, observation, NOW), [])

    def test_existing_timetable_labels_compare_only_known_equipment_forms(self):
        source = dict(self.source, access='public')
        for label in ('A350', 'A359', 'Airbus A350-900', 'unresolved-fleet-label', None):
            self.assertEqual(disruption.detect(self.spec, source, dict(equipment=label), NOW), [])
        for label in ('737-800 (WL)', 'A351', 'Boeing 787-9', '787-10', 'B787-9'):
            event, = disruption.detect(self.spec, source, dict(equipment=label), NOW)
            self.assertEqual((event['kind'], event['state'], event['detail']['confidence']),
                             ('equipment', 'active', 'inferred'))

    def test_inferred_terminal_changes_never_prove_recovery(self):
        new = deepcopy(self.spec['legs'][1])
        new['terminals']['arrival']['confidence'] = 'inferred'
        self.assertNotIn('schedule', self.detect(new))
        new['terminals']['arrival']['value'] = 'T9'
        self.assertEqual(self.detect(new)['schedule']['detail']['confidence'], 'inferred')
        new['terminals'].pop('arrival')
        new['departure'] += 60
        self.assertEqual(self.detect(new)['schedule']['detail']['confidence'], 'confirmed')

    def test_private_operating_flight_change_requires_explicit_evidence(self):
        new = deepcopy(self.spec['legs'][1])
        new['flight'] = 'ZZ999'
        event = self.detect(new)['schedule']
        self.assertEqual((event['state'], event['detail']['reason']),
                         ('active', 'operating-flight-changed'))
        new['flight'] = None
        self.assertNotIn('schedule', self.detect(new))

    def test_timezone_representation_and_duplicate_equipment_reasons(self):
        new = deepcopy(self.spec['legs'][1])
        new['departure'] = datetime.fromtimestamp(new['departure']).astimezone().isoformat()
        self.assertEqual(self.detect(new)['schedule']['state'], 'recovered')
        new['equipment'].update(family='A330', subtype='A333')
        new['features'].update(direct_aisle_access=False, privacy_door=False)
        self.assertEqual(self.detect(new)['equipment']['detail']['reasons'],
                         ['equipment-changed', 'product-changed'])

    def test_refreshed_legs_ignore_action_but_not_scope_or_freshness(self):
        new = deepcopy(self.spec['legs'][1])
        new['configuration'] = 'refit'
        source = dict(self.source, action='seats')
        self.assertEqual(by_kind(disruption.detect(self.spec, source, observe(new), NOW))['equipment']['state'], 'active')
        for change in (dict(confidence='inferred'), dict(observed_at=NOW+1),
                       dict(observed_at=NOW-901, current_until=NOW+100), dict(current_until=NOW)):
            self.assertEqual(disruption.detect(self.spec, source, dict(observe(new), **change), NOW), [])
        self.assertEqual(disruption.detect(self.spec, source, observe(dict(new, id='another-leg')), NOW), [])
        self.assertEqual(disruption.detect(self.spec, dict(source, leg='missing'), observe(new), NOW), [])
        self.assertEqual(disruption.detect(dict(self.spec, expires_at=NOW), source, observe(new), NOW), [])

    def test_unknown_equipment_or_layout_does_not_recover(self):
        topology = 'topology_key' if self.spec['legs'][1].get('topology_key') else 'layout_rows'
        for missing in ('equipment', 'configuration', 'features', topology, 'cabin'):
            new = deepcopy(self.spec['legs'][1])
            new.pop(missing)
            self.assertNotIn('equipment', self.detect(new))
        new = deepcopy(self.spec['legs'][1])
        new['configuration'] = None
        new['cabin'] = 'first'
        self.assertEqual(self.detect(new)['equipment']['state'], 'active')

    def test_partial_terminal_and_transfer_knowledge_do_not_clear_a_kind(self):
        for field in ('arrival', 'departure'):
            new = deepcopy(self.spec['legs'][1])
            new['terminals'].pop(field)
            self.assertNotIn('schedule', self.detect(new))
        new = deepcopy(self.spec['legs'][1])
        new['transfers'][1].update(decision='conditional', complete=False)
        self.assertNotIn('transfer', self.detect(new))
        new['transfers'][0].update(decision='rejected', reasons=['mandatory_reclaim'])
        self.assertEqual(self.detect(new)['transfer']['state'], 'active')
        new['terminals']['arrival'].update(valid_until=NOW)
        self.assertNotIn('schedule', self.detect(new))

    def test_changed_proposal_is_not_an_assigned_seat(self):
        changed = deepcopy(self.spec['legs'][1])
        changed.update(layout_rows={'9': [['9D', '9G']]}, topology_key=None)
        events = self.detect(changed)
        self.assertNotIn('equipment', events)
        self.assertEqual(events['seats']['state'], 'recovered')
        baseline = deepcopy(self.spec)
        baseline['legs'][1]['assigned_seats'] = {'adult1': '1D', 'child1': '1G'}
        self.assertNotIn('seats', self.detect(changed, spec=baseline))
        changed['assigned_seats'] = {'adult1': '2D', 'child1': '2G'}
        event = self.detect(changed, spec=baseline)['seats']
        self.assertEqual(event['detail']['reason'], 'seat-reassignment')
        self.assertNotIn('2D', json.dumps(event))

    def test_real_verified_superior_seating_opening_and_return(self):
        payload = research(NOW)
        packet = next(iter(payload['searches'][0]['evidence'].values()))['seats'][0]
        for record in packet['rights']['leg'][1]['value']['seats'].values():
            if record['status'] == 'paid':
                record.update(status='occupied', fee_id=None, amount_minor=None)
        rows, _, _ = ranking.build(payload, NOW)
        baseline = next(row for row in rows if row['tickets'])
        baseline['watch_patterns'] = {'outbound': PATTERNS}
        self.assertEqual(baseline['segments'][0]['seating']['proposals'][0]['pattern'], 'pairs_consecutive_rows')
        spec = spec_for(baseline)
        source = dict(leg=spec['legs'][0]['id'], action='seats', access='attended')
        rows, _, _ = ranking.build(research(NOW), NOW)
        improved = next(row for row in rows if row['state'] == 'eligible')
        improved['watch_patterns'] = {'outbound': PATTERNS}
        event = by_kind(disruption.detect(spec, source, observe(leg_specs(improved)[0]), NOW))['seats']
        self.assertEqual((event['state'], event['detail']['reason']), ('active', 'superior-party-seating'))
        returned = by_kind(disruption.detect(spec, source, observe(spec['legs'][0]), NOW))['seats']
        self.assertEqual(returned['state'], 'recovered')

    def test_cancellation_requires_explicit_current_official_evidence(self):
        new = deepcopy(self.spec['legs'][1])
        cancellation = dict(value=True, confidence='confirmed', source_kind='airline',
                            observed_at=NOW, valid_until=NOW+600)
        for change in (dict(source_kind='seller'), dict(confidence='inferred'), dict(valid_until=NOW),
                       dict(value='cancelled'), dict(observed_at=NOW+1)):
            new['cancellation'] = dict(cancellation, **change)
            self.assertNotIn('cancellation', self.detect(new))
        new['cancellation'] = cancellation
        self.assertEqual(self.detect(new)['cancellation']['state'], 'active')
        new['cancellation'] = dict(cancellation, value=False)
        self.assertEqual(self.detect(new)['cancellation']['state'], 'recovered')
        new.pop('cancellation')
        self.assertNotIn('cancellation', self.detect(new))

    def test_timeline_repetition_unknown_recovery_recurrence_and_enrollment(self):
        new = deepcopy(self.spec['legs'][1])
        new['configuration'] = 'refit'
        active = self.detect(new)['equipment']
        self.assertEqual(active, self.detect(new, NOW+20)['equipment'])
        unknown = dict(new, equipment=None, configuration=None, features={}, layout_rows={}, topology_key=None, cabin=None)
        self.assertNotIn('equipment', self.detect(unknown, NOW+40))
        self.assertEqual(self.detect(self.spec['legs'][1], NOW+60)['equipment']['state'], 'recovered')
        self.assertEqual(active, self.detect(new, NOW+80)['equipment'])
        restricted = dict(self.spec, events=['seats'])
        self.assertEqual(set(self.detect(new, spec=restricted)), {'seats'})
        departed = deepcopy(self.spec)
        departed['legs'][1]['departure'] = NOW
        self.assertEqual(self.detect(new, spec=departed), {})


if __name__ == '__main__':
    unittest.main()
