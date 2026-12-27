from copy import deepcopy
import json
from pathlib import Path
import subprocess
import unittest

from flights.seats import SeatError, evaluate
from test_intent import request
from test_layout import fixture, NOW


def _pair(edges, a, b, aisle=False):
    for kind, value in [('adjacency', True), ('companion_eligibility', True),
                        ('partition', False), ('aisle_separation', aisle)]:
        edges.append({'from': a, 'to': b, 'kind': kind, 'value': value})


def family():
    ages = {'adult1':35,'adult2':36,'child1':7,'child2':10}
    members = [dict(traveler_ref=ref,age_outbound=age,individually_ticketed=True) for ref,age in ages.items()]
    relationships = [dict(adult=f'adult{i}',child=f'child{i}',relationship='within_reach') for i in (1,2)]
    req = request(origin='BOS', destination='VIE', outbound_date='2033-05-18', trip_type='one_way',
                  date_mode='exact', party=members, seating_relationships=relationships)
    req.pop('return_date')
    packet = fixture()
    packet['context']['party'] = list(ages)
    scope = packet['observations'][0]['scope']
    scope['party'] = list(ages)
    rows = [dict(number=1,cabin='business',blocks=[['1A'],['1D','1G'],['1K']]),
            dict(number=2,cabin='business',blocks=[['2D','2G']]),
            dict(number=3,cabin='business',blocks=[['3D','3G']])]
    edges = []
    for n in range(1,4):
        _pair(edges, f'{n}D', f'{n}G')
    _pair(edges,'1A','1D',True)
    _pair(edges,'1G','1K',True)
    for row in (1,2):
        for letter in 'DG':
            edges.append({'from':f'{row}{letter}','to':f'{row+1}{letter}','kind':'row_alignment','value':True})
    geometry = dict(rows=rows, edges=edges, restrictions=[])
    packet['plans'][0]['geometry'] = geometry
    packet['observations'][2]['value']['geometry'] = deepcopy(geometry)
    labels = [seat for row in rows for block in row['blocks'] for seat in block]
    observation = dict(segment='leg', source_kind='seller', locator='seller-map', observed_at=NOW-5,
                       scope=dict(scope,configuration='private',map_revision='map-v1'),confidence='confirmed')
    availability = dict(selection='available', seats={s:'available' for s in labels})
    charges = {s:dict(status='included',amount_minor=0,fee_id=None) for s in labels}
    for seat in ('1D','1G'):
        charges[seat] = dict(status='paid',amount_minor=22000,fee_id='central-pair')
    rights = [dict(observation,id='map',kind='seat_map',unit='seat_availability',value=availability),
              dict(observation,id='rights',kind='seat_rights',unit='seat_entitlement',
                   value=dict(currency='USD',seats=charges))]
    rules = dict(operator='XX', flight_revision='flight-1', equipment_revision='equipment-1',
                 configuration='private', date='2033-05-18', ages=ages, locator='child-policy',
                 observed_at=NOW-10, valid_until=NOW+1200, complete=True)
    return dict(intent=dict(request=req),layout=packet,directions={'leg':'outbound'},
                rules={'leg':rules},rights={'leg':rights})


class PartySeats(unittest.TestCase):
    def call(self, op, data):
        envelope = dict(schema='flights/v1',request_id='first',run_id='synthetic',revision=1,operation=op,payload=data)
        command = [Path(__file__).resolve().parents[1]/'bin/flights','local']
        return json.loads(subprocess.check_output(command,input=json.dumps(envelope),text=True))['result']

    def test_direct_disclosure_and_paid_central_pair(self):
        leaf = 'compare/seats/GUIDE.md'
        self.assertIn(leaf,self.call('guide',{'path':'SKILL.md'})['text'])
        self.assertIn('../GUIDE.md',self.call('guide',{'path':leaf,'from':'SKILL.md'})['text'])
        self.assertIn('seats/GUIDE.md',self.call('guide',{'path':'compare/GUIDE.md','from':leaf})['text'])
        result = self.call('seats',family())
        self.assertEqual(result['state'],'fit-verified')
        self.assertEqual(result['seat_fees_minor'],22000)
        best, alternate = result['legs'][0]['proposals']
        self.assertEqual(best['pattern'],'central_adults_flanked_children')
        self.assertEqual({best['assignment'][f'adult{i}'] for i in (1,2)}, {'1D','1G'})
        self.assertEqual(len(best['pricing']['lines']),1)
        self.assertNotEqual(alternate['assignment'], best['assignment'])
        self.assertEqual(result['inventory'], 'not-checked')

    def test_restricted_window_suites_cannot_host_children(self):
        data = family()
        rule = dict(id='suite-age',kind='suite_minimum_age',unit='years',value=18,seats=['1A','1K'])
        data['layout']['plans'][0]['geometry']['restrictions'].append(rule)
        result = evaluate(data)
        self.assertEqual(result['state'], 'fit-verified')
        best = result['legs'][0]['proposals'][0]
        self.assertEqual(best['pattern'],'pairs_consecutive_rows')
        for proposal in result['legs'][0]['proposals']:
            self.assertEqual(len(set(proposal['assignment'].values())),4)
            for traveler in ('child1','child2'):
                self.assertNotIn(proposal['assignment'][traveler], ['1A','1K'])

    def test_more_than_four_hundred_seats_on_a_two_cabin_aircraft(self):
        data = family()
        economy = [dict(number=n, cabin='economy', blocks=[[f'{n}{c}' for c in 'ABC'],
                  [f'{n}{c}' for c in 'DEFG'],[f'{n}{c}' for c in 'HJK']]) for n in range(10,55)]
        for geometry in (data['layout']['plans'][0]['geometry'], data['layout']['observations'][2]['value']['geometry']):
            geometry['rows'].extend(economy)
        result = evaluate(data)
        self.assertEqual(result['state'], 'fit-verified')
        self.assertEqual(result['seat_fees_minor'], 22000)

    def test_segment_first_floor_cannot_be_overridden_by_comfort(self):
        data = family()
        data['intent']['request']['cabin_floor_by_segment'] = [dict(direction='outbound',segment=0,cabin='first')]
        result = evaluate(data)
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(result['legs'][0]['proposals'], [])

    def test_free_selectable_pairs_survive_earlier_unpriced_or_paid_sets_and_locked_rows(self):
        for amount, locked in [(None, False), (None, True), (3000, False)]:
            data = family()
            rows, edges, prices = [], [], {}
            for n in range(1,9):
                blocks = [[f'{n}A', f'{n}C'], [f'{n}D', f'{n}F']]
                rows.append(dict(number=n, cabin='business', blocks=blocks))
                for left, right in blocks:
                    _pair(edges, left, right)
                for letter in 'ACDF':
                    seat = f'{n}{letter}'
                    prices[seat] = dict(status='included', fee_id=None, amount_minor=0)
                    if locked and n >= 7:
                        prices[seat]['status'] = 'locked'
                    elif n <= 3 and letter in 'CD':
                        prices[seat].update(status='paid', fee_id='fee-'+seat, amount_minor=amount)
                    if n > 1:
                        edges.append({'from':f'{n-1}{letter}', 'to':seat, 'kind':'row_alignment','value':True})
            layout = data['layout']
            layout['plans'][0]['geometry'] = layout['observations'][2]['value']['geometry'] = dict(rows=rows,edges=edges)
            rights = data['rights']['leg'].pop()
            rights['value']['seats'] = prices
            data['rights']['leg'] = [rights]
            result = evaluate(data)
            self.assertEqual((result['state'],result['seat_fees_minor']), ('fit-verified',0))
            self.assertTrue(result['legs'][0]['proposals'][0]['pricing']['selectable'])

    def test_selectable_unapproved_alternate_is_visible_beside_locked_pattern(self):
        data = family()
        rights = data['rights']['leg'][1]['value']['seats']
        for seat in ('1A','2D','2G'):
            rights[seat]['status'] = 'locked'
        proposals = evaluate(data)['legs'][0]['proposals']
        self.assertEqual([p['state'] for p in proposals], ['layout-capable','needs-acceptance'])
        self.assertTrue(proposals[1]['pricing']['selectable'])

    def test_locked_rights_are_not_an_assignment_or_an_unpriced_free_seat(self):
        data = family()
        availability, rights = data['rights']['leg']
        availability['value'] = {'selection':'locked','seats':{}}
        for record in rights['value']['seats'].values():
            record.update(status='locked',fee_id=None,amount_minor=0)
        result = evaluate(data)
        self.assertEqual(result['state'],'layout-capable')
        self.assertFalse(result['legs'][0]['proposals'][0]['pricing']['selectable'])
        self.assertEqual(result['seat_fees_minor'],0)
        for record in rights['value']['seats'].values():
            record['amount_minor'] = None
        result = evaluate(data)
        self.assertEqual(result['state'],'conditional')
        self.assertIsNone(result['seat_fees_minor'])

    def test_revalidate_scope_and_mandatory_safety_before_suggesting(self):
        for reason in ('missing','changed','expired'):
            data = family()
            if reason == 'missing':
                data['rules'] = {}
            elif reason == 'changed':
                data['rules']['leg']['flight_revision']='flight-2'
            else:
                data['rules']['leg']['valid_until']=NOW
            result = evaluate(data)
            self.assertEqual(result['state'],'conditional')
            self.assertEqual(result['legs'][0]['proposals'],[])
        data = family()
        data['layout']['context']['party'] = ['adult1']
        with self.assertRaises(SeatError):
            evaluate(data)
