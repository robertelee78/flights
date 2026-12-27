"""Pure, bounded whole-party seat fitting over a verified layout graph."""
from __future__ import annotations

from itertools import combinations


class FitError(ValueError):
    """Invalid input or exhausted evaluation; never a partial fit proof."""


_PATTERNS = frozenset(('private_direct_aisle', 'adult_child_pairs',
                       'central_adults_flanked_children', 'pairs_consecutive_rows',
                       'adjacent_pairs'))
_RELATIONS = frozenset(('adjacent', 'within_reach', 'same_row'))
_LIMIT = 60000


def _require(condition):
    if not condition:
        raise FitError('Invalid seat-fit input. Use the documented seat-fit contract.')


class _Budget:
    def __init__(self):
        self.remaining = _LIMIT

    def spend(self):
        self.remaining -= 1
        if self.remaining < 0:
            raise FitError('Seat-fit evaluation limit reached. No partial fit proof is available.')


def _edges(graph):
    result = {}
    for edge in graph['edges']:
        pair = tuple(sorted((edge['from'], edge['to'])))
        result.setdefault(pair, {}).setdefault(edge['kind'], set()).add(edge['value'])
    return result


def _relation(nodes, evidence, left, right, relation):
    """Return permitted, denied or unresolved; never infer reach from seat letters."""
    a, b = nodes[left], nodes[right]
    if left == right or a['row'] != b['row']:
        return False
    same_block = a['block'] == b['block']
    if relation == 'adjacent' and (not same_block or abs(a['position'] - b['position']) != 1):
        return False
    edge = evidence.get(tuple(sorted((left, right))), {})
    required = {'companion_eligibility': True, 'partition': False}
    if relation != 'same_row':
        required['adjacency'] = True
    if not same_block:
        required['aisle_separation'] = True
    elif edge.get('aisle_separation') == {True}:
        return False
    if edge.get('row_alignment') == {False}:
        return False
    for kind, expected in required.items():
        values = edge.get(kind)
        if values == {not expected}:
            return False
    if any(edge.get(kind) != {expected} for kind, expected in required.items()):
        return None
    # Conflicting or uninterpretable separation evidence cannot establish safe reach.
    if 'aisle_separation' in edge and edge['aisle_separation'] not in ({True}, {False}):
        return None
    return True


def _rules(graph, nodes, party, ages, relationships, gaps, rejections):
    domains = {ref: set(nodes) for ref in party}
    capacities, companions = [], {}
    for rule in graph['restrictions']:
        kind, value, unit = rule['kind'], rule['value'], rule['unit']
        scoped = set(rule['seats']) & nodes.keys()
        if not scoped:
            continue
        if kind in ('minimum_age', 'suite_minimum_age', 'exit_minimum_age') and unit == 'years' and type(value) is int and value >= 0:
            for ref in party:
                if ages[ref] < value:
                    domains[ref].difference_update(scoped)
                    rejections.add(kind.replace('_', '-'))
        elif kind in ('suite_allowed', 'exit_allowed') and unit == 'boolean' and type(value) is bool:
            if not value:
                for domain in domains.values():
                    domain.difference_update(scoped)
                rejections.add(kind.replace('_allowed', '-forbidden'))
        elif kind == 'oxygen_capacity' and unit == 'persons' and type(value) is int and value >= 0:
            capacities.append((set(rule['seats']), value))
        elif kind == 'accompanying_adult' and unit == 'relationship' and value in _RELATIONS:
            for seat in scoped:
                companions.setdefault(seat, set()).add(value)
        else:
            gaps.add('restriction-unresolved')
            for domain in domains.values():
                domain.difference_update(scoped)
    adults = {ref: set() for ref in party if ages[ref] < 18}
    for item in relationships:
        adults[item['child']].add(item['adult'])
    if any(not values for values in adults.values()):
        gaps.add('child-relationship-unresolved')
        return domains, capacities, companions, adults, False
    return domains, capacities, companions, adults, True


def _matching(domains, budget):
    """Hall feasibility via augmenting paths, rather than enumerating seat permutations."""
    if len(set().union(*domains.values())) < len(domains):
        return False
    owners = {}

    def augment(ref, visited):
        budget.spend()
        for seat in domains[ref]:
            if seat in visited:
                continue
            visited.add(seat)
            if seat not in owners or augment(owners[seat], visited):
                owners[seat] = ref
                return True
        return False

    return all(augment(ref, set()) for ref in sorted(domains, key=lambda ref: len(domains[ref])))


def _pairing(left, right, compatible, budget):
    if len(left) != len(right):
        return False
    return _matching({ref: tuple(other for other in right if compatible(ref, other)) for ref in left}, budget)


def _adjacent_pairs(refs, assignment, safe, budget):
    """Small exact general matching for an approved adjacent-pairs preference."""
    if not refs:
        return True
    budget.spend()
    ref = min(refs, key=lambda item: sum(safe(assignment[item], assignment[other], 'adjacent')
                                       for other in refs if other != item))
    rest = tuple(item for item in refs if item != ref)
    return any(safe(assignment[ref], assignment[other], 'adjacent')
               and _adjacent_pairs(tuple(item for item in rest if item != other), assignment, safe, budget)
               for other in rest)


class _Search:
    def __init__(self, leg, ages, relationships, domains, capacities, companions, adults,
                 evidence, budget, seat_order):
        self.leg = leg
        self.nodes = {node['id']: node for node in leg['seat_graph']['nodes']}
        self.party = leg['party']
        self.ages = ages
        self.domains = domains
        self.capacities = capacities
        self.companions = companions
        self.adults = adults
        self.evidence = evidence
        self.budget = budget
        self.seat_order = seat_order
        self.major = tuple(ref for ref in self.party if ages[ref] >= 18)
        self.minor = tuple(ref for ref in self.party if ages[ref] < 18)
        self.links = {ref: {} for ref in self.party}
        for item in relationships:
            a, b = item['adult'], item['child']
            self.links[a].setdefault(b, set()).add(item['relationship'])
            self.links[b].setdefault(a, set()).add(item['relationship'])
        self.allowed = {relation: {} for relation in _RELATIONS}
        for left, right in evidence:
            for relation in _RELATIONS:
                if _relation(self.nodes, evidence, left, right, relation) is True:
                    self.allowed[relation].setdefault(left, set()).add(right)
                    self.allowed[relation].setdefault(right, set()).add(left)

    def safe(self, left, right, relation):
        return right in self.allowed[relation].get(left, ())

    def _aligned(self, left, right):
        a, b = self.nodes[left], self.nodes[right]
        return (a['block'], a['position']) == (b['block'], b['position']) and self.evidence.get(
            tuple(sorted((left, right))), {}).get('row_alignment') == {True}

    def _pattern_possible(self, pattern):
        size = len(self.party)
        if pattern is None:
            return True
        if pattern == 'private_direct_aisle':
            features = self.leg['features']
            return features.get('direct_aisle_access') is True and (
                features.get('privacy_door') is True or features.get('seat_type') == 'suite')
        if pattern == 'central_adults_flanked_children':
            return len(self.major) == len(self.minor) == 2
        if pattern in ('adult_child_pairs', 'pairs_consecutive_rows'):
            return (len(self.minor) >= (2 if pattern == 'pairs_consecutive_rows' else 1)
                    and len(self.major) == len(self.minor))
        return size % 2 == 0

    def _pattern(self, pattern, assignment, complete):
        if pattern is None or pattern == 'private_direct_aisle':
            return True
        if pattern == 'central_adults_flanked_children':
            values = [self.nodes[seat] for seat in assignment.values()]
            if len({node['row'] for node in values}) > 1:
                return False
            majors = sorted((assignment[ref] for ref in self.major if ref in assignment),
                            key=lambda seat: self.nodes[seat]['position'])
            minors = [assignment[ref] for ref in self.minor if ref in assignment]
            if len(majors) == 2 and not self.safe(*majors, 'adjacent'):
                return False
            if len(minors) == 2 and self.nodes[minors[0]]['block'] == self.nodes[minors[1]]['block']:
                return False
            if len(majors) == 2:
                for seat in minors:
                    side = 0 if self.nodes[seat]['block'] < self.nodes[majors[0]]['block'] else 1
                    if not self.safe(majors[side], seat, 'within_reach'):
                        return False
            return True
        if pattern == 'pairs_consecutive_rows':
            values = [self.nodes[seat] for seat in assignment.values()]
            rows = {node['row'] for node in values}
            if rows and max(rows) - min(rows) >= len(self.minor):
                return False
            for refs in (self.major, self.minor):
                seats = [assignment[ref] for ref in refs if ref in assignment]
                if len({self.nodes[seat]['row'] for seat in seats}) != len(seats):
                    return False
                for index, left in enumerate(seats):
                    for right in seats[index + 1:]:
                        a, b = self.nodes[left], self.nodes[right]
                        if (a['block'], a['position']) != (b['block'], b['position']):
                            return False
                        if abs(a['row'] - b['row']) == 1 and not self._aligned(left, right):
                            return False
        if not complete:
            return True
        if pattern in ('adult_child_pairs', 'pairs_consecutive_rows'):
            return _pairing(self.minor, self.major,
                            lambda child, adult: self.safe(assignment[child], assignment[adult], 'adjacent'), self.budget)
        return _adjacent_pairs(tuple(self.party), assignment, self.safe, self.budget)

    def _companions(self, assignment, domains):
        for ref, seat in assignment.items():
            if self.ages[ref] >= 18:
                continue
            for relation in self.companions.get(seat, ()):
                if not any((adult in assignment and self.safe(seat, assignment[adult], relation))
                           or (adult in domains and any(self.safe(seat, candidate, relation)
                                                      for candidate in domains[adult]))
                           for adult in self.adults[ref]):
                    return False
        return True

    def _domain_pattern(self, pattern, ref, seat):
        if pattern != 'central_adults_flanked_children':
            return True
        node = self.nodes[seat]
        row = next(row for row in self.leg['seat_graph']['rows'] if row['number'] == node['row'])
        count = len(row['blocks'])
        if count < 3 or count % 2 == 0:
            return False
        return node['block'] == count // 2 if self.ages[ref] >= 18 else node['block'] in (0, count - 1)

    def find(self, pattern, available, excluded, anchor=None):
        if not self._pattern_possible(pattern):
            return []
        domains = {ref: tuple(sorted((seat for seat in self.domains[ref] & available
                                    if self._domain_pattern(pattern, ref, seat)), key=self.seat_order))
                   for ref in self.party}
        if any(not domain for domain in domains.values()):
            return []
        # Unconstrained equivalent adults need combinations of seat sets, never
        # permutations of travelers. At most the retained exclusions precede a result.
        if (pattern in (None, 'private_direct_aisle') and not self.capacities and not self.companions
                and not any(self.links.values()) and len(set(domains.values())) == 1):
            pool = domains[self.party[0]]
            found, seen = [], set(excluded)
            required = (tuple(seat for seat in pool if seat in anchor[1]) if anchor is not None else (None,))
            for forced in required:
                candidates = tuple(seat for seat in pool if seat != forced)
                for values in combinations(candidates, len(self.party) - (forced is not None)):
                    self.budget.spend()
                    selected = values + ((forced,) if forced is not None else ())
                    key = frozenset(selected)
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append(dict(zip(self.party, sorted(selected, key=self.seat_order))))
                    if len(found) == 2:
                        return found
            return found
        # Interchangeable travelers must not create factorially many duplicate seat sets.
        signatures, earlier = {}, {}
        for ref in self.party:
            signature = (domains[ref], self.ages[ref] < 18,
                         tuple(sorted((other, tuple(sorted(kinds))) for other, kinds in self.links[ref].items())),
                         tuple(sorted(self.adults.get(ref, ()))))
            earlier[ref] = signatures.get(signature)
            signatures[signature] = ref
        if anchor is not None:
            ref, risky = anchor
            domains[ref] = tuple(seat for seat in domains[ref] if seat in risky)
        found, seen = [], set(excluded)

        def walk(assignment, remaining, used):
            self.budget.spend()
            if len(found) == 2:
                return
            if not remaining:
                seat_set = frozenset(used)
                if seat_set not in seen and self._pattern(pattern, assignment, True):
                    seen.add(seat_set)
                    found.append(dict(assignment))
                return
            viable = {}
            for ref, candidates in remaining.items():
                prior = earlier[ref]
                values = []
                for index, seat in enumerate(candidates):
                    if index % 32 == 0:
                        self.budget.spend()
                    if seat in used or (prior in assignment and self.seat_order(seat) <= self.seat_order(assignment[prior])):
                        continue
                    if any(other in assignment and not all(self.safe(seat, assignment[other], kind) for kind in kinds)
                           for other, kinds in self.links[ref].items()):
                        continue
                    if any(sum(value in scoped for value in used) >= capacity and seat in scoped
                           for scoped, capacity in self.capacities):
                        continue
                    if pattern in (None, 'private_direct_aisle') or self._pattern(pattern, dict(assignment, **{ref: seat}), False):
                        values.append(seat)
                if not values:
                    return
                viable[ref] = values
            if not self._companions(assignment, viable) or not _matching(viable, self.budget):
                return
            # Assign a symmetry predecessor first; otherwise a later equivalent ref could
            # incorrectly bypass its ordering constraint when MRV chooses it first.
            choices = [ref for ref in viable if earlier[ref] is None or earlier[ref] in assignment]
            ref = min(choices, key=lambda item: (len(viable[item]), -len(self.links[item]), self.party.index(item)))
            rest = {other: values for other, values in viable.items() if other != ref}
            for seat in viable[ref]:
                assignment[ref] = seat
                used.add(seat)
                if self._companions(assignment, rest):
                    walk(assignment, rest, used)
                used.remove(seat)
                del assignment[ref]
                if len(found) == 2:
                    break

        walk({}, domains, set())
        return found


def solve(leg, ages, relationships, patterns, seats):
    """Return bounded approved proposals and explicitly unapproved, safe alternatives.

    Availability outranks preference. Unknown mandatory rules never establish a fit;
    exhausted evaluation raises FitError rather than returning a partial result.
    """
    _require(isinstance(leg, dict) and isinstance(leg.get('seat_graph'), dict))
    party = leg.get('party')
    _require(isinstance(party, list) and 1 <= len(party) <= 32 and len(set(party)) == len(party))
    _require(isinstance(ages, dict) and set(ages) == set(party)
             and all(type(age) is int and 0 <= age <= 130 for age in ages.values()))
    _require(isinstance(patterns, list) and len(patterns) <= 8 and all(pattern in _PATTERNS for pattern in patterns))
    _require(isinstance(relationships, list) and len(relationships) <= 128)
    for item in relationships:
        _require(isinstance(item, dict) and set(item) == {'adult', 'child', 'relationship'}
                 and item['adult'] in ages and item['child'] in ages
                 and ages[item['adult']] >= 18 and ages[item['child']] < 18
                 and item['relationship'] in _RELATIONS)
    _require(isinstance(seats, dict))
    graph = leg['seat_graph']
    all_nodes = {node['id']: node for node in graph['nodes']}
    _require(len(all_nodes) <= 1000 and set(seats) <= all_nodes.keys())
    for seat in seats.values():
        _require(isinstance(seat, dict) and set(seat) == {'status', 'fee_id', 'amount_minor'}
                 and seat['status'] in ('included', 'paid', 'occupied', 'blocked', 'locked', 'unknown')
                 and (seat['fee_id'] is None or isinstance(seat['fee_id'], str))
                 and (seat['amount_minor'] is None or type(seat['amount_minor']) is int and seat['amount_minor'] >= 0))
    _require(isinstance(leg.get('sold'), dict) and isinstance(leg.get('features'), dict))
    nodes = {ref: node for ref, node in all_nodes.items() if node['cabin'] == leg['sold']['cabin']}
    gaps, rejections = set(), set()
    for status in ('occupied', 'blocked'):
        if any(seats.get(ref, {}).get('status') == status for ref in nodes):
            rejections.add(status + '-seats')
    usable = {ref for ref in nodes if seats.get(ref, {}).get('status') not in ('occupied', 'blocked')}
    domains, capacities, companions, adults, covered = _rules(
        graph, nodes, party, ages, relationships, gaps, rejections)
    occupied = {ref for ref, right in seats.items() if right['status'] == 'occupied'}
    capacities = [(scoped, max(0, capacity - len(scoped & occupied))) for scoped, capacity in capacities]
    if not covered:
        return dict(proposals=[], gaps=sorted(gaps), rejections=sorted(rejections))
    evidence = _edges(graph)
    budget = _Budget()

    def seat_order(ref):
        node, right = nodes[ref], seats.get(ref, {})
        return (right.get('amount_minor') is None, right.get('amount_minor') or 0,
                node['row'], node['block'], node['position'], ref)

    search = _Search(leg, ages, relationships, domains, capacities, companions, adults,
                     evidence, budget, seat_order)
    confirmed = {ref for ref in usable if seats.get(ref, {}).get('status') in ('included', 'paid')}
    priced = {ref for ref in confirmed if seats[ref]['amount_minor'] is not None}
    free = {ref for ref in priced if seats[ref]['amount_minor'] == 0}
    locked = {ref for ref in usable - confirmed if seats.get(ref, {}).get('status') == 'locked'
              and seats[ref]['amount_minor'] is not None}
    approved = list(dict.fromkeys(patterns))
    proposals, seen = [], set()
    # Bound each pattern only after searching the fully priced domain. Earlier
    # unpriced or locked sets must never consume the verified proposal slots.
    for pool, required in ((free, free), (priced, priced - free),
                           (priced | locked, locked), (usable, usable - priced - locked)):
        if not required or len(pool) < len(party):
            continue
        for pattern in approved + [None]:
            found = []
            if pool == required:
                found = search.find(pattern, pool, seen)
            else:
                for ref in reversed(party):
                    if domains[ref] & required:
                        values = search.find(pattern, pool, seen | {frozenset(item.values()) for item in found},
                                             anchor=(ref, required))
                        found.extend(values[:2 - len(found)])
                    if len(found) == 2:
                        break
            for assignment in found:
                seen.add(frozenset(assignment.values()))
                chosen = next((candidate for candidate in approved if search._pattern_possible(candidate)
                               and all(search._domain_pattern(candidate, ref, seat) for ref, seat in assignment.items())
                               and search._pattern(candidate, assignment, True)), None)
                drawbacks = [] if chosen is not None else ['needs-acceptance']
                statuses = {seats.get(seat, {}).get('status', 'unknown') for seat in assignment.values()}
                if 'locked' in statuses:
                    drawbacks.append('selection-locked')
                if 'unknown' in statuses:
                    drawbacks.append('selection-unverified')
                proposals.append(dict(assignment={ref: assignment[ref] for ref in party},
                                      pattern=chosen, drawbacks=drawbacks))
    proposals.sort(key=lambda item: (
        any(code in item['drawbacks'] for code in ('selection-locked', 'selection-unverified')),
        approved.index(item['pattern']) if item['pattern'] is not None else len(approved)))
    if not proposals:
        # Distinguish absent mandatory relationship evidence from a known prohibition.
        def unresolved(lefts, rights, relation):
            for left in lefts:
                for right in rights:
                    budget.spend()
                    if _relation(nodes, evidence, left, right, relation) is None:
                        return True
            return False

        required_pairs = [(item['adult'], item['child'], item['relationship']) for item in relationships]
        for child, adult_refs in adults.items():
            for seat, required in companions.items():
                if seat in domains[child] & usable:
                    for adult in adult_refs:
                        for relation in required:
                            if unresolved((seat,), domains[adult] & usable, relation):
                                gaps.add('relationship-evidence-unresolved')
        for adult, child, relation in required_pairs:
            if unresolved(domains[adult] & usable, domains[child] & usable, relation):
                gaps.add('relationship-evidence-unresolved')
        if not gaps:
            rejections.add('no-permitted-assignment')
    return dict(proposals=proposals, gaps=sorted(gaps), rejections=sorted(rejections))
