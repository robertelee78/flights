"""Synthetic whole-party geometry and mandatory-rule scenarios."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from flights.layout import evaluate
from flights.seat_fit import FitError, solve
from test_layout import fixture


def edge(left, right, kind, value):
    return {'from': left, 'to': right, 'kind': kind, 'value': value}


def safe_pair(left, right, aisle=False):
    return [edge(left, right, 'adjacency', True),
            edge(left, right, 'companion_eligibility', True),
            edge(left, right, 'partition', False),
            edge(left, right, 'aisle_separation', aisle)]


def leg_for(rows=None, edges=None, restrictions=None, party=None):
    data = fixture()
    data['plans'] = data['plans'][:1]
    if rows is not None:
        geometry = dict(rows=rows, edges=edges or [], restrictions=restrictions or [],
                        markers=[], orientations={})
        data['plans'][0]['geometry'] = deepcopy(geometry)
        data['observations'][2]['value']['geometry'] = deepcopy(geometry)
    if party is not None:
        data['context']['party'] = party
        data['observations'][0]['scope']['party'] = party
    return evaluate(data)['legs'][0]


def rights(leg, status='included', **changes):
    result = {node['id']: dict(status=status, fee_id=None, amount_minor=0 if status == 'included' else None)
              for node in leg['seat_graph']['nodes']}
    for seat, values in changes.items():
        result[seat].update(values)
    return result


def row(number, *blocks, cabin='business'):
    return dict(number=number, cabin=cabin, blocks=list(blocks))


def rule(kind, seats, value, unit, ref=None):
    return dict(id=ref or kind.replace('_', '-'), kind=kind, seats=seats, value=value, unit=unit)


def relation(adult='adult', child='child', kind='adjacent'):
    return dict(adult=adult, child=child, relationship=kind)


def seat_sets(result):
    return [frozenset(item['assignment'].values()) for item in result['proposals']]


class SeatFit(unittest.TestCase):
    def test_exact_layout_graph_produces_paid_pair_without_mutation(self):
        leg = leg_for()
        seats = rights(leg, **{'1D': dict(status='paid', fee_id='pair', amount_minor=2400),
                               '1G': dict(status='paid', fee_id='pair', amount_minor=2400)})
        before = deepcopy((leg, seats))
        result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], seats)
        self.assertEqual(result['proposals'][0]['pattern'], 'adult_child_pairs')
        self.assertEqual(seat_sets(result), [frozenset(('1D', '1G'))])
        self.assertEqual(result['proposals'][0]['drawbacks'], [])
        self.assertEqual((leg, seats), before)

    def test_forbidden_suite_exit_and_age_rules_precede_private_preference(self):
        rows = [row(1, ['1A'], ['1D'], ['1K']), row(2, ['2A'], ['2D'], ['2K'])]
        rules = [rule('suite_allowed', ['1A'], False, 'boolean'),
                 rule('exit_minimum_age', ['1D'], 50, 'years'),
                 rule('minimum_age', ['1K'], 45, 'years'),
                 rule('suite_minimum_age', ['2A'], 41, 'years'),
                 rule('exit_allowed', ['2D'], False, 'boolean')]
        leg = leg_for(rows, restrictions=rules, party=['solo'])
        result = solve(leg, {'solo': 40}, [], ['private_direct_aisle'], rights(leg))
        self.assertEqual(result['proposals'][0]['assignment'], {'solo': '2K'})
        self.assertEqual(result['proposals'][0]['pattern'], 'private_direct_aisle')
        self.assertIn('suite-forbidden', result['rejections'])
        self.assertIn('exit-minimum-age', result['rejections'])

    def test_unknown_rules_and_units_withhold_affected_seats(self):
        for restriction in (rule('unknown_operator_rule', ['1D', '1G'], True, 'boolean'),
                            rule('minimum_age', ['1D', '1G'], 8, 'months')):
            with self.subTest(rule=restriction):
                leg = leg_for([row(1, ['1D', '1G'])], safe_pair('1D', '1G'), [restriction])
                result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
                self.assertEqual(result['proposals'], [])
                self.assertIn('restriction-unresolved', result['gaps'])

    def test_selectable_child_pair_survives_multiple_unpriced_rows(self):
        rows = [row(n, [f'{n}D',f'{n}G']) for n in range(1,7)]
        edges = [item for n in range(1,7) for item in safe_pair(f'{n}D',f'{n}G')]
        leg = leg_for(rows, edges)
        seats = rights(leg)
        for n in range(1,5):
            seats[f'{n}G'].update(status='paid', amount_minor=None, fee_id=f'fee{n}')
        result = solve(leg, {'adult':40, 'child':8}, [relation()], ['adult_child_pairs'], seats)
        self.assertEqual(seat_sets(result)[:2], [frozenset(('5D','5G')),frozenset(('6D','6G'))])

    def test_missing_minor_relationship_is_not_treated_as_an_adult_party(self):
        leg = leg_for()
        result = solve(leg, {'adult': 40, 'child': 8}, [], ['adjacent_pairs'], rights(leg))
        self.assertEqual(result['proposals'], [])
        self.assertIn('child-relationship-unresolved', result['gaps'])

    def test_partition_and_companion_denials_exclude_even_preferred_pairs(self):
        for kind, value in (('partition', True), ('companion_eligibility', False), ('adjacency', False)):
            with self.subTest(kind=kind):
                edges = [item for item in safe_pair('1D', '1G') if item['kind'] != kind]
                edges.append(edge('1D', '1G', kind, value))
                leg = leg_for([row(1, ['1D', '1G'])], edges)
                result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
                self.assertEqual(result['proposals'], [])
                self.assertEqual(result['gaps'], [])
                self.assertIn('no-permitted-assignment', result['rejections'])

    def test_missing_edges_do_not_invent_reach_from_seat_letters(self):
        for missing in ('adjacency', 'companion_eligibility', 'partition'):
            with self.subTest(missing=missing):
                edges = [item for item in safe_pair('1D', '1G') if item['kind'] != missing]
                leg = leg_for([row(1, ['1D', '1G'])], edges)
                result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
                self.assertEqual(result['proposals'], [])
                self.assertIn('relationship-evidence-unresolved', result['gaps'])

    def test_aisle_requires_explicit_reach_and_cannot_be_called_adjacent(self):
        leg = leg_for([row(1, ['1A'], ['1D'])], safe_pair('1A', '1D', aisle=True))
        seats = rights(leg)
        adjacent = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], seats)
        self.assertEqual(adjacent['proposals'], [])
        reachable = solve(leg, {'adult': 40, 'child': 8}, [relation(kind='within_reach')], ['adult_child_pairs'], seats)
        self.assertIsNone(reachable['proposals'][0]['pattern'])
        self.assertIn('needs-acceptance', reachable['proposals'][0]['drawbacks'])
        leg['seat_graph']['edges'] = [item for item in leg['seat_graph']['edges'] if item['kind'] != 'aisle_separation']
        unproven = solve(leg, {'adult': 40, 'child': 8}, [relation(kind='within_reach')], ['adult_child_pairs'], seats)
        self.assertEqual(unproven['proposals'], [])
        self.assertIn('relationship-evidence-unresolved', unproven['gaps'])

    def test_same_row_is_distinct_from_reach_and_respects_partitions(self):
        leg = leg_for([row(1, ['1A', '1B', '1C'])], [edge('1A', '1C', 'companion_eligibility', True),
                                                              edge('1A', '1C', 'partition', False)])
        seats = rights(leg, **{'1B': dict(status='blocked')})
        result = solve(leg, {'adult': 40, 'child': 8}, [relation(kind='same_row')], ['adjacent_pairs'], seats)
        self.assertEqual(seat_sets(result), [frozenset(('1A', '1C'))])
        self.assertIsNone(result['proposals'][0]['pattern'])
        self.assertEqual(solve(leg, {'adult': 40, 'child': 8}, [relation(kind='within_reach')],
                               ['adjacent_pairs'], seats)['proposals'], [])

    def test_actual_central_geometry_not_traveler_or_seat_label_order(self):
        party = ['kid-right', 'parent-right', 'kid-left', 'parent-left']
        rows = [row(7, ['outer-left'], ['center-left', 'center-right'], ['outer-right'])]
        edges = (safe_pair('center-left', 'center-right')
                 + safe_pair('outer-left', 'center-left', True)
                 + safe_pair('center-right', 'outer-right', True))
        leg = leg_for(rows, edges, party=party)
        ages = {'parent-left': 40, 'parent-right': 38, 'kid-left': 8, 'kid-right': 10}
        relationships = [relation('parent-left', 'kid-left', 'within_reach'),
                         relation('parent-right', 'kid-right', 'within_reach')]
        result = solve(leg, ages, relationships, ['central_adults_flanked_children'], rights(leg))
        proposal = result['proposals'][0]
        self.assertEqual(proposal['pattern'], 'central_adults_flanked_children')
        assigned = proposal['assignment']
        self.assertEqual({assigned['parent-left'], assigned['parent-right']}, {'center-left', 'center-right'})
        self.assertEqual({assigned['kid-left'], assigned['kid-right']}, {'outer-left', 'outer-right'})
        self.assertEqual(len(set(assigned.values())), 4)

    def test_consecutive_paired_rows_and_feasible_alternate_are_nonoverlapping(self):
        rows = [row(n, [str(n) + 'A', str(n) + 'B']) for n in (1, 2, 3)]
        edges = sum((safe_pair(str(n) + 'A', str(n) + 'B') for n in (1, 2, 3)), [])
        edges += [edge(str(n) + letter, str(n + 1) + letter, 'row_alignment', True)
                  for n in (1, 2) for letter in ('A', 'B')]
        leg = leg_for(rows, edges, party=['a1', 'c1', 'a2', 'c2'])
        result = solve(leg, dict(a1=40, a2=40, c1=8, c2=8),
                       [relation('a1', 'c1'), relation('a2', 'c2')],
                       ['pairs_consecutive_rows'], rights(leg))
        proposals = result['proposals']
        self.assertEqual([item['pattern'] for item in proposals[:2]], ['pairs_consecutive_rows'] * 2)
        self.assertEqual(set(seat_sets(result)[:2]), {frozenset(('1A', '1B', '2A', '2B')),
                                                      frozenset(('2A', '2B', '3A', '3B'))})
        for item in proposals:
            self.assertEqual(len(set(item['assignment'].values())), 4)

    def test_row_numbers_do_not_invent_alignment(self):
        rows = [row(n, [str(n) + 'A', str(n) + 'B']) for n in (1, 2)]
        edges = safe_pair('1A', '1B') + safe_pair('2A', '2B')
        leg = leg_for(rows, edges, party=['a1', 'c1', 'a2', 'c2'])
        result = solve(leg, dict(a1=40, a2=40, c1=8, c2=8),
                       [relation('a1', 'c1'), relation('a2', 'c2')],
                       ['pairs_consecutive_rows'], rights(leg))
        self.assertIsNone(result['proposals'][0]['pattern'])
        self.assertIn('needs-acceptance', result['proposals'][0]['drawbacks'])

    def test_confirmed_fallback_precedes_preferred_locked_rows(self):
        party = ['a1', 'c1', 'a2', 'c2']
        rows = [row(1, ['1A'], ['1D', '1G'], ['1K']),
                row(2, ['2A', '2B']), row(3, ['3A', '3B'])]
        edges = (safe_pair('1D', '1G') + safe_pair('1A', '1D', True) + safe_pair('1G', '1K', True)
                 + safe_pair('2A', '2B') + safe_pair('3A', '3B')
                 + [edge('2A', '3A', 'row_alignment', True), edge('2B', '3B', 'row_alignment', True)])
        leg = leg_for(rows, edges, party=party)
        seats = rights(leg)
        for ref in ('1A', '1D', '1G', '1K'):
            seats[ref].update(status='locked')
        result = solve(leg, dict(a1=40, a2=40, c1=8, c2=8),
                       [relation('a1', 'c1', 'within_reach'), relation('a2', 'c2', 'within_reach')],
                       ['central_adults_flanked_children', 'pairs_consecutive_rows'], seats)
        self.assertEqual(result['proposals'][0]['pattern'], 'pairs_consecutive_rows')
        central = next(item for item in result['proposals'] if item['pattern'] == 'central_adults_flanked_children')
        self.assertIn('selection-locked', central['drawbacks'])
        self.assertLess(result['proposals'].index(result['proposals'][0]), result['proposals'].index(central))

    def test_unknown_map_is_risk_not_occupied_and_known_unavailable_is_excluded(self):
        leg = leg_for(party=['solo'])
        seats = rights(leg, **{'1A': dict(status='occupied'), '1D': dict(status='blocked')})
        del seats['1G']
        seats['1K']['status'] = 'locked'
        result = solve(leg, {'solo': 40}, [], ['private_direct_aisle'], seats)
        self.assertEqual(set(seat_sets(result)), {frozenset(('1G',)), frozenset(('1K',))})
        self.assertTrue(all(item['drawbacks'] for item in result['proposals']))
        self.assertIn('occupied-seats', result['rejections'])
        self.assertIn('blocked-seats', result['rejections'])

    def test_oxygen_capacity_is_a_group_limit_not_individual_permission(self):
        rows = [row(1, ['1A', '1B']), row(2, ['2A', '2B'])]
        restrictions = [rule('oxygen_capacity', ['1A', '1B'], 1, 'persons')]
        leg = leg_for(rows, safe_pair('1A', '1B') + safe_pair('2A', '2B'), restrictions)
        result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
        self.assertEqual(seat_sets(result), [frozenset(('2A', '2B'))])

    def test_known_occupants_already_consume_shared_oxygen_capacity(self):
        rows = [row(1, ['1A', '1B', '1C']), row(2, ['2A', '2B'])]
        restrictions = [rule('oxygen_capacity', ['1A', '1B', '1C'], 2, 'persons')]
        leg = leg_for(rows, safe_pair('1B', '1C') + safe_pair('2A', '2B'), restrictions)
        seats = rights(leg, **{'1A': dict(status='occupied')})
        result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], seats)
        self.assertEqual(seat_sets(result), [frozenset(('2A', '2B'))])

    def test_accompanying_adult_rule_can_strengthen_declared_minimum(self):
        rows = [row(1, ['1A', '1B', '1C'])]
        edges = [edge('1A', '1C', 'companion_eligibility', True), edge('1A', '1C', 'partition', False)]
        restriction = rule('accompanying_adult', ['1A', '1C'], 'adjacent', 'relationship')
        leg = leg_for(rows, edges, [restriction])
        result = solve(leg, {'adult': 40, 'child': 8}, [relation(kind='same_row')], ['adjacent_pairs'],
                       rights(leg, **{'1B': dict(status='blocked')}))
        self.assertEqual(result['proposals'], [])

    def test_two_adults_have_a_bounded_distinct_seat_set_alternate(self):
        leg = leg_for(party=['left', 'right'])
        with patch('flights.seat_fit._LIMIT', 300):
            result = solve(leg, dict(left=40, right=40), [], ['adjacent_pairs'], rights(leg))
        self.assertEqual(result['proposals'][0]['pattern'], 'adjacent_pairs')
        self.assertGreaterEqual(len(set(seat_sets(result))), 2)
        self.assertTrue(any(item['pattern'] is None for item in result['proposals']))

    def test_many_equivalent_adults_do_not_enumerate_permutations(self):
        party = ['adult-' + str(n) for n in range(16)]
        rows = [row(n + 1, ['seat-' + str(n)]) for n in range(16)]
        leg = leg_for(rows, party=party)
        with patch('flights.seat_fit._LIMIT', 2000):
            result = solve(leg, {ref: 40 for ref in party}, [], ['private_direct_aisle'], rights(leg))
        self.assertEqual(len(result['proposals']), 1)
        self.assertEqual(len(set(result['proposals'][0]['assignment'].values())), 16)

    def test_extra_solo_alternatives_retain_the_approved_pattern(self):
        leg = leg_for(party=['solo'])
        result = solve(leg, {'solo': 40}, [], ['private_direct_aisle'], rights(leg))
        self.assertEqual(set(seat_sets(result)), {frozenset((seat,)) for seat in ('1A', '1D', '1G', '1K')})
        for proposal in result['proposals']:
            self.assertEqual(proposal['pattern'], 'private_direct_aisle')
            self.assertNotIn('needs-acceptance', proposal['drawbacks'])

    def test_search_limit_refuses_without_partial_proposals_or_sensitive_values(self):
        leg = leg_for()
        with patch('flights.seat_fit._LIMIT', 0):
            with self.assertRaises(FitError) as caught:
                solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
        self.assertIn('No partial fit proof', str(caught.exception))
        self.assertNotIn('adult', str(caught.exception))

    def test_never_moves_an_entire_party_into_another_cabin(self):
        rows = [row(1, ['1A'], cabin='business'), row(2, ['2A', '2B'], cabin='first')]
        leg = leg_for(rows, safe_pair('2A', '2B'))
        result = solve(leg, {'adult': 40, 'child': 8}, [relation()], ['adult_child_pairs'], rights(leg))
        self.assertEqual(result['proposals'], [])
        self.assertIn('no-permitted-assignment', result['rejections'])


if __name__ == '__main__':
    unittest.main()
