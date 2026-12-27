import json
from pathlib import Path
import subprocess
import unittest

from flights.routes import enumerate_routes, RouteError


def leg(ref, origin, destination, departure, arrival, **kwargs):
    data = dict(id=ref, origin=origin, destination=destination, date=departure[:10],
                departure=departure, arrival=arrival, operating='XX'+ref, marketed=['XX'+ref],
                stops=0, source='timetable')
    return {**data, **kwargs}


def graph():
    return dict(origin='BOS', destination='VIE', outbound='2028-05-01', return_date='2028-05-12',
                segments=[
        leg('1','BOS','VIE','2028-05-01T16:00-04:00','2028-05-02T07:00+02:00'),
        leg('2','BOS','FRA','2028-05-01T17:00-04:00','2028-05-02T06:30+02:00'),
        leg('3','FRA','VIE','2028-05-02T09:00+02:00','2028-05-02T10:30+02:00'),
        leg('4','FRA','VIE','2028-05-03T08:00+02:00','2028-05-03T09:30+02:00'),
        leg('5','BOS','JFK','2028-05-01T12:00-04:00','2028-05-01T13:00-04:00'),
        leg('6','JFK','VIE','2028-05-01T16:00-04:00','2028-05-02T07:00+02:00'),
        leg('7','VIE','BOS','2028-05-12T13:00+02:00','2028-05-12T18:00-04:00'),
        leg('8','BOS','FRA','2028-05-01T21:00Z','2028-05-02T06:30+02:00',
            source='partner', operating='XX2', marketed=['YY107']),
        leg('9','FRA','VIE','2028-05-02T05:59+02:00','2028-05-02T07:00+02:00'),
        leg('10','JFK','FRA','2028-05-01T16:00-04:00','2028-05-02T06:00+02:00'),
        leg('11','BOS','VIE','2028-05-01T10:00-04:00','2028-05-02T04:00+02:00',stops=1),
        leg('12','BOS','AMS','2028-05-01T16:00-04:00','2028-05-02T06:00+02:00',source='through'),
        leg('13','AMS','VIE','2028-05-02T09:00+02:00','2028-05-02T10:40+02:00',source='through')],
        through=[dict(direction='outbound',source='seller',segments=path)
                 for path in (['5','10','3'],['5','3'],['8','3'],['12','13'])])


class Routes(unittest.TestCase):
    def invoke(self, op, payload):
        cli = Path(__file__).resolve().parents[1]/'bin/flights'
        envelope = dict(schema='flights/v1', operation=op, run_id='graph', revision=1,
                        request_id='walk', payload=payload)
        result = json.loads(subprocess.check_output([cli,'local'], input=json.dumps(envelope), text=True))
        self.assertEqual(result['authority'], 'local-only')
        return result['result']

    def test_exact_cli_reference_and_aliases(self):
        leaf = 'search/routes/GUIDE.md'
        self.assertIn(leaf, self.invoke('guide', {'path':'SKILL.md'})['text'])
        self.assertIn('../GUIDE.md', self.invoke('guide', {'path':leaf,'from':'SKILL.md'})['text'])
        self.assertEqual('search/GUIDE.md', self.invoke('guide', {'path':'search/GUIDE.md','from':leaf})['path'])
        result = self.invoke('routes', graph())
        expected = {('outbound', p): [] for p in ('1','2,3','2,4','5,6','12,13')}
        expected['return','7'] = []
        expected['outbound','5,10,3'] = ['extra-connection']
        expected['outbound','5,3'] = ['airport-change']
        expected['outbound','2,9'] = ['onward-not-after-arrival']
        expected['outbound','11'] = ['technical-stop']
        actual = {(r['direction'], ','.join(r['segments'])): r['reasons'] for r in result['routes']}
        self.assertEqual(expected, actual)
        self.assertEqual(len(expected), len(result['routes']))
        for row in result['routes']:
            self.assertEqual(row['state'], 'rejected' if row['reasons'] else 'candidate')
        physical = next(s for s in result['segments'] if s['id']=='2')
        self.assertEqual(physical['marketed'], ['XX2', 'YY107'])
        partner = next(r for r in result['routes'] if r['segments']==['2','3'])
        self.assertEqual(partner['through'][0]['segments'], ['8','3'])
        self.assertEqual(result['inventory'], 'not-checked')

    def test_missing_identity_does_not_collapse_and_conflict_is_not_confirmed(self):
        data = graph()
        first = data['segments'][0]
        data['segments'].extend([dict(first, id='a', operating=None), dict(first, id='b', operating=None),
                                 dict(first, id='c', departure=None), dict(first, id='d', departure=None),
                                 dict(first, id='e', arrival='2028-05-02T08:00+02:00')])
        rows = enumerate_routes(data)['routes']
        self.assertEqual({r['segments'][0] for r in rows if r['state']=='unresolved'}, {'1','a','b','c','d'})

    def test_offset_aliases_hub_day_and_conflicting_stop_counts(self):
        data = graph()
        data['segments'][7]['arrival'] = '2028-05-02T04:30Z'
        data['segments'][4]['arrival'] = '2028-05-02T00:30Z'
        data['segments'][5]['departure'] = '2028-05-01T22:30-04:00'
        data['segments'].append(dict(data['segments'][0], id='disputed', stops=1))
        rows = {tuple(r['segments']):r for r in enumerate_routes(data)['routes']}
        self.assertEqual(rows['2','3']['state'], 'candidate')
        self.assertEqual(rows['5','6']['state'], 'candidate')
        self.assertEqual(rows['1',]['state'], 'unresolved')
        self.assertEqual(rows['1',]['reasons'], ['conflicting-observations'])

    def test_one_way_and_rejected_day_and_limits(self):
        data = graph()
        data['return_date'] = None
        data['segments'].append(dict(data['segments'][2], id='late', date='2028-05-04',
                                     departure='2028-05-04T10:00+02:00', arrival='2028-05-04T11:00+02:00'))
        rows = enumerate_routes(data)['routes']
        self.assertEqual({r['direction'] for r in rows}, {'outbound'})
        self.assertEqual(next(r for r in rows if 'late' in r['segments'])['reasons'], ['outside-onward-window'])
        for bad in [dict(data, segments=data['segments']*40), dict(data, through=[{'direction':'outbound',
                    'source':'a', 'segments':['absent']}]), dict(data, segments=[dict(data['segments'][0], stops=True)])]:
            with self.assertRaises(RouteError):
                enumerate_routes(bad)
