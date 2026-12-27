from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from flights import inventory, ranking
from test_seats import family
from test_inventory import offer_for


def research(now, age=0):
    seating = family()
    check = now - age
    requested = seating.pop('intent')
    aircraft = seating['layout']
    aircraft['now'] = check
    seating['rules']['leg'].update(observed_at=check-10,valid_until=check+2000)
    for fact in aircraft['observations'] + aircraft['plans'] + seating['rights']['leg']:
        fact['observed_at'] = check-5
    flight = aircraft['segments'][0]
    graph = dict(origin='BOS',destination='VIE',outbound=flight['date'],return_date=None,
                 segments=[flight,dict(flight,id='lead',operating='ZZ77',marketed=['ZZ77']),
                           dict(flight,id='hidden',operating='ZZ99',marketed=['ZZ99'],stops=1)],through=[])
    value = dict(graph=graph,party=aircraft['context']['party'],market='US',now=now,frozen_at=check-100,
                 hubs=[],sources=[dict(id='timetable',kind='schedule'),dict(id='YY',kind='airline')],
                 cabin_plans=[dict(id='biz',outbound='business')],ticket_shapes=['directional'],observations=[])
    result = inventory.evaluate(value)
    target = next(r['route_id'] for r in result['routes'] if r['segments']==['leg'])
    branch = next(b for b in result['branches'] if b.get('routes',{}).get('outbound') == target)
    offer = offer_for(value,result,branch)
    ticket = offer['quote']['tickets'][0]
    ticket.update(id='ticket',observed_at=check,required=['central-pair'],displayed_minor=822000,
                  fees=[dict(id='central-pair',kind='seat',currency='USD',amount_minor=22000,quantity=1,
                             included=False,applies_to=['adult1','adult2','leg'],locator='pair-line')])
    value['observations'] = [dict(branch_id=branch['branch_id'],revision=1,outcome='exhausted',observed_at=check,
                                  valid_until=check+86400,evidence=['read'],confirmed=True,pagination_end=True,
                                  party_confirmed=True,returns_complete=True,offers=[offer])]
    sale = inventory.evaluate(value)['sales'][0]['sale_id']
    return dict(intent=requested, searches=[dict(inventory=value,evidence={sale:dict(seats=[seating])},regions={})])


class Ranking(unittest.TestCase):
    def test_time_horizons_and_retention(self):
        for age, current, observed in [(0,True,True),(950,False,True),(86400,False,False)]:
            rows, receipt, order = ranking.build(research(2000000000,age),2000000000)
            self.assertEqual(len(rows),3)
            self.assertFalse(receipt['complete'])
            self.assertEqual(bool(order['current']['picks']), current)
            self.assertEqual(bool(order['as_observed']['picks']), observed)
            if current:
                winner = next(r for r in rows if r['state']=='eligible')
                self.assertEqual(winner['total_minor'],822000)
                self.assertEqual(winner['path'][0]['flights'][0]['marketed'],'YY201')
                self.assertEqual(winner['segments'][0]['seating']['state'],'fit-verified')
                self.assertEqual({r['state'] for r in rows},{'eligible','lead','rejected'})

    def test_one_stop_without_support_retains_terminal_and_reclaim_evidence(self):
        from test_connections import payload
        from test_inventory import scope, complete, select_branch, offer_for, attach, NOW
        data = payload()
        value = scope()
        value['graph'] = data['routes']
        value['party'] = [m['traveler_ref'] for m in data['intent']['request']['party']]
        receipt = complete(value)
        branch = select_branch(receipt)
        offer = offer_for(value, receipt, branch)
        connection = data['connections'][0]
        offer['quote']['tickets'][0]['id'] = connection['ticket']
        for fact in connection['evidence'].values():
            fact['observed_at'] = NOW-20
        connection['evidence']['mandatory_reclaim']['value'] = True
        attach(value, branch, offer)
        sale = inventory.evaluate(value)['sales'][0]['sale_id']
        evidence = {sale:dict(connections=dict(flights=data['flights'],connections=[connection]))}
        rows, _, order = ranking.build(dict(intent=data['intent'], searches=[dict(
            inventory=value,evidence=evidence,regions={'FRA':'europe'})]), NOW)
        row = next(r for r in rows if r['tickets'])
        self.assertEqual(row['state'],'rejected')
        self.assertIn('mandatory_reclaim',row['reasons'])
        self.assertEqual(row['transfers'][0]['layover_minutes'],150)
        self.assertFalse(order['current']['picks'])

    def test_missing_entitlement_line_cannot_be_promoted(self):
        payload = research(2000000000)
        ticket = payload['searches'][0]['inventory']['observations'][0]['offers'][0]['quote']['tickets'][0]
        ticket.update(fees=[],required=[],displayed_minor=800000)
        rows, _, order = ranking.build(payload,2000000000)
        self.assertIn('required-seat-fee-mismatch', next(r for r in rows if r['tickets'])['reasons'])
        self.assertFalse(order['current']['picks'])

    def test_material_constraints_and_missing_seats(self):
        for kind in ('price','deadline','party','seats'):
            payload = research(2000000000)
            request = payload['intent']['request']
            if kind=='price':
                request['price_limit'] = dict(party_total_minor=821999,currency='USD')
            elif kind=='deadline':
                request['hard_bounds']=[dict(kind='arrival_before',direction='outbound',at='2033-05-19T05:00+02:00',zone='Europe/Vienna')]
            elif kind=='party':
                request['party'].append(dict(traveler_ref='other',age_outbound=40))
                with self.assertRaises(ranking.RankingError):
                    ranking.build(payload,2000000000)
                continue
            else:
                payload['searches'][0]['evidence']={}
            rows, _, order = ranking.build(payload,2000000000)
            self.assertFalse(order['current']['picks'])
            self.assertEqual(next(r for r in rows if r['tickets'])['state'], 'conditional' if kind=='seats' else 'rejected')

    def test_cli_pages_detail_and_cross_snapshot_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(HOME=str(Path(tmp).resolve()), PATH=os.environ['PATH'])
            def call(op, data, expected=0, run='compare'):
                envelope = dict(operation=op, payload=data, schema='flights/v1', run_id=run,
                                revision=1, request_id=str(time.time_ns()))
                cmd = [Path(__file__).resolve().parents[1]/'bin/flights', 'local']
                process = subprocess.run(cmd, input=json.dumps(envelope),text=True,capture_output=True,env=env)
                self.assertEqual(process.returncode,expected,process.stdout+process.stderr)
                return json.loads(process.stdout).get('result')
            now = int(time.time())
            payload = research(now)
            full = call('rank',payload)
            handle = dict(snapshot_id=full['snapshot_id'])
            page = call('results',dict(handle,limit=1))
            ids = []
            while True:
                ids.extend(r['id'] for r in page['rows'])
                if not page['next_cursor']:
                    break
                page = call('results',dict(handle,limit=1,cursor=page['next_cursor']))
            self.assertEqual(ids,[r['id'] for r in full['rows']])
            self.assertEqual(len(set(ids)),3)
            winner = next(r for r in full['rows'] if r['state']=='eligible')
            selection = dict(handle, offer_id=winner['id'],offer_revision=winner['revision'])
            self.assertEqual(call('choose',selection)['authority'],'none')
            call('choose',dict(selection,offer_revision=3),2)
            detail = call('results',dict(handle,offer_id=winner['id'],section='fare'))
            self.assertIn('central-pair',json.dumps(detail))
            self.assertNotIn('seat_rows',json.dumps(detail))
            call('results',handle,2,run='other')
            changed=deepcopy(payload)
            changed['searches'][0]['evidence']={}
            call('rank',changed)
            call('results',handle,2)
            call('choose',selection,2)
