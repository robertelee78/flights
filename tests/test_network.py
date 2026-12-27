import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights import engine, network, public_search
from flights.public_web import Stop
from flights.storage import Storage
from test_routes import graph, leg
from test_storage import IsolatedProtection


def request(payload, key='a'):
    return dict(schema='flights/v1', operation='network', run_id='run', revision=2, request_id=key, payload=payload)


class Network(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/'private'
        self.trip = {k:v for k,v in graph().items() if k not in ('segments', 'through')}
        self.start = dict(action='open', trip=self.trip, segments=graph()['segments'], through=graph()['through'])
        self.index = 0
        self.launch = self.enterContext(patch.object(public_search, '_launch', side_effect=AssertionError('seller call')))

    def store(self):
        return Storage(root=self.root, protection=IsolatedProtection())

    def call(self, action, **kwargs):
        self.index += 1
        data = dict(action=action, **kwargs)
        if action not in ('open', 'status'):
            data['network_id'] = self.handle
        with self.store() as store:
            result = network.run(store, request(data, str(self.index)))
        self.assertLess(len(json.dumps(result)), engine.MAX_INPUT-512)
        return result

    def rows(self, section):
        offset = 0
        while offset is not None:
            page = self.call('page', section=section, offset=offset)
            yield from page['rows']
            offset = page['next_offset']

    def opened(self):
        self.handle = self.call(**self.start)['network_id']
        return list(self.rows('paths'))

    def test_empty_then_extend_reopen_replay_and_scope(self):
        leaf = 'search/network/GUIDE.md'
        self.assertIn(leaf, engine.guide({'path':'SKILL.md'})['text'])
        guide = engine.guide({'path':leaf,'from':'SKILL.md'})['text']
        self.assertIn('network/GUIDE.md', engine.guide({'path':'search/GUIDE.md','from':leaf})['text'])
        example = json.loads(guide.split('```json\n')[1].split('```')[0])
        with patch.object(network, 'Storage', self.store):
            empty = engine.execute(example)
            self.assertEqual(empty['counts']['paths'], 0)
            self.assertGreater(empty['counts']['gaps'], 0)
            self.assertTrue(engine.execute(example)['historical'])
            with self.assertRaises(engine.Invalid):
                engine.execute(dict(example, payload=self.start))
            body = json.loads(guide.split('```json\n')[2].split('```')[0])
            body['network_id'] = empty['network_id']
            add = dict(example, payload=body, request_id='extend')
            for change in (dict(run_id='other'), dict(revision=3), dict(payload=dict(body, observations=['edge-'+'0'*64]))):
                with self.assertRaises(engine.Invalid):
                    engine.execute({**add, **change})
            current = engine.execute(add)
            self.assertEqual(current['counts']['paths'], 1)
            self.assertNotEqual(empty['network_id'], current['network_id'])
            self.assertTrue(engine.execute(add)['historical'])
            with self.assertRaises(engine.Invalid):
                engine.execute(dict(add, request_id='stale'))
            recovered = engine.execute(dict(example, request_id='status', payload=dict(example['payload'], action='status')))
            self.assertEqual(current, recovered)
        self.launch.assert_not_called()

    def test_persistent_complete_mixed_graph_after_interruption(self):
        # One directed bridge and two independent flight sets give 12^3
        # paths. A direct return must not create any reciprocal bridge.
        segments = [leg('9','VIE','BOS','2028-05-10T12:00Z','2028-05-10T20:00Z')]
        groups = []
        for n, (a,b) in enumerate([('BOS','AAA'),('AAA','BBB'),('BBB','VIE')]):
            numbers = []
            for i in range(12):
                number = ('AA','BB','CC')[n] + str(i+100)
                numbers.append(number)
                segments.append(leg(f'{n}{i}',a,b,f'2028-05-01T{10+3*n}:00Z',f'2028-05-01T{11+3*n}:00Z',
                                    operating=number, marketed=[number]))
            groups.append(numbers)
        initial = self.call('open', trip=dict(self.trip, return_date='2028-05-10'), segments=segments)
        self.handle = initial['network_id']
        self.assertEqual(initial['progress'], 'interrupted')
        final = self.call('resume')
        self.assertEqual(final['progress'], 'enumerated')
        flights = {f['id']:f['operating'] for f in self.rows('flights')}
        paths = list(self.rows('paths'))
        self.assertGreater(len(json.dumps(paths)), engine.MAX_INPUT)
        self.assertEqual(len({p['id'] for p in paths}), 1729)
        self.assertEqual({(p['direction'],tuple(flights[i] for i in p['segments'])) for p in paths},
                         {('outbound',(a,b,c)) for a in groups[0] for b in groups[1] for c in groups[2]} | {('return',('XX9',))})
        self.assertTrue(all(p['state']=='candidate' for p in paths))
        self.assertEqual(self.call('inspect',section='paths',id=paths[-1]['id'])['row'], paths[-1])
        self.launch.assert_not_called()

    def test_reserve_is_direction_date_and_protection_specific(self):
        paths = self.opened()
        reserve = next(p for p in paths if p['connections']==2 and p['state']=='candidate')
        shorter = [p for p in paths if p['direction']=='outbound' and p['connections']<2 and p['state']!='rejected']
        def check(protection='protected', explicit=False):
            return self.call('pricing',path_id=reserve['id'],protection=protection,include_reserve=explicit)
        self.assertEqual(check()['reason'],'shorter-unresolved')
        self.assertTrue(check(explicit=True)['eligible'])
        self.assertFalse(check()['eligible'])
        for p in shorter:
            self.call('assess',path_id=p['id'],protection='protected',finding='excluded',evidence='cabin-floor')
            if p['connections']:
                self.call('assess',path_id=p['id'],protection='same_day_independent',finding='viable',evidence='independent')
        self.assertTrue(check()['eligible'])
        self.assertTrue(check()['provisional'])
        self.assertEqual(check('same_day_independent')['reason'],'shorter-viable')
        self.handle = self.call('extend', segments=[leg('81','VIE','BOS','2028-05-12T18:00Z','2028-05-12T23:00Z')])['network_id']
        self.assertTrue(check()['eligible'])
        self.assertEqual(check('same_day_independent')['reason'],'shorter-viable')
        self.call('assess',path_id=shorter[0]['id'],protection='protected',finding='viable',evidence='verified-fit')
        self.assertEqual(check()['reason'],'shorter-viable')
        rejected = next(p for p in paths if p['state']=='rejected')
        self.assertFalse(self.call('pricing',path_id=rejected['id'],protection='protected',include_reserve=True)['eligible'])
        self.launch.assert_not_called()

    def test_real_schedule_record_joins_without_seller_or_clock_guess(self):
        handle = 'edge-' + 'a'*64
        q = dict(site='flyteam',kind='schedule',origin='BOS',destination='VIE',date=self.trip['outbound'],
                 locale='en-US',market='US')
        item = dict(kind='schedule-lead',origin='BOS',destination='VIE',flight='XX1',aliases=['YY2'],
                    departure=dict(local='2028-05-01T17:00', terminal_lead='T1'),
                    arrival=dict(local='2028-05-02T08:00', terminal_lead='T3'),equipment='A330',
                    duration_minutes=540,technical_stops=None)
        with self.store() as store:
            store.create_run('run')
            store.put_record(handle,'run','directed-schedule',dict(query=q,revision=2,generation=1,adapter='a'*64,
                observed_at=int(store.clock()), result=dict(state='partial',reason='third-party-schedule',results=[item])))
        first = self.call('open',trip=self.trip,observations=[handle])
        self.handle = first['network_id']
        path, = self.rows('paths')
        self.assertEqual(path['state'],'unresolved')
        flight, = self.rows('flights')
        self.assertIsNone(flight['departure'])
        self.assertIn('YY2', flight['marketed'])
        updated = self.call('extend',zones={'BOS':'America/New_York','VIE':'Europe/Vienna'})
        self.handle = updated['network_id']
        flight, = self.rows('flights')
        self.assertEqual(flight['arrival'],'2028-05-02T08:00+02:00')
        self.assertIn('A330', json.dumps(list(self.rows('sources'))))
        self.assertEqual(next(self.rows('paths'))['state'],'unresolved')
        failed = 'edge-' + 'b'*64
        with self.store() as store:
            store.put_record(failed,'run','directed-schedule',dict(query=q,revision=2,generation=1,adapter='a'*64,
                observed_at=int(store.clock()), result=dict(state='blocked',reason='site-disabled',results=[])))
        self.handle = self.call('extend',observations=[failed])['network_id']
        self.assertEqual(next(self.rows('paths'))['state'],'unresolved')
        self.assertIn('observation-blocked', {row['reason'] for row in self.rows('gaps')})
        self.launch.assert_not_called()

    def test_attended_price_queries_require_current_matching_route_inventory(self):
        q = dict(self.trip,site='sas',market='US',locale='en-US',cabin='business',adults=1,children=[])
        def search(**extra):
            return public_search._execute(dict(request(dict(q, **extra)),operation='qualify-public'),lambda:True)
        with self.assertRaisesRegex(Stop,'route-inventory-required'):
            search()
        paths = self.opened()
        def choose(direction, stops):
            return next(p['id'] for p in paths if p['state']=='candidate' and p['connections']==stops and p['direction']==direction)
        pick = {'network_id':self.handle,'outbound':choose('outbound',0),'return':choose('return',0),'include_reserve':False}
        with patch.object(public_search,'Storage',self.store), patch.object(public_search,'_enrolled',return_value={}), \
                patch.object(public_search.manager,'mutation_lock'), patch.object(public_search,'run',return_value={'state':'partial'}) as read:
            for change in ({'return':pick['outbound']},{'outbound':choose('outbound',2)},{'network_id':'foreign'}):
                with self.assertRaisesRegex(Stop,'route-ineligible-or-stale'):
                    search(selection={**pick,**change})
            with self.assertRaises(Stop):
                search(selection=pick,return_date='2028-05-16')
            read.assert_not_called()
            self.assertEqual(search(selection=pick)['state'],'partial')
            self.assertEqual(read.call_args.args[0]['payload'], q)
            self.assertTrue(search(selection=pick)['historical'])
            read.assert_called_once()
