"""Pure sanitized trip intent, and a separate native-only preference controller."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
import textwrap
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flights import private
from flights.storage import Storage, StorageError

SCHEMA = 'flights.intent/v1'
MAX_INPUT = 256 * 1024
PROFILE = 'flights.preferences'


class IntentError(ValueError):
    """Malformed, unsupported or private input; messages never echo input values."""


def _object(value, allowed, required=()):
    if (not isinstance(value, dict) or value.keys() - set(allowed)
            or set(required) - value.keys()):
        raise IntentError('Unsupported or missing intent fields.')
    return value


def _code(value, pattern=r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}'):
    if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII):
        raise IntentError('Use a non-identifying code in the documented format.')
    return value


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise IntentError('Quantity is outside the supported integer range.')
    return value


def _choice(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise IntentError('Unsupported intent choice.')
    return value


def _boolean(value):
    if type(value) is not bool:
        raise IntentError('Expected a boolean policy value.')
    return value


def _date(value):
    if not isinstance(value, str):
        raise IntentError('Expected an ISO local calendar date.')
    try:
        parsed = dt.date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
    except ValueError:
        raise IntentError('Expected an ISO local calendar date.') from None
    return value


def _airport(value):
    return _code(value, r'[A-Z]{3}')


DEFAULTS = {
    'cabin_floor': 'business', 'long_haul_preference': 'first',
    'allow_first_premium': True, 'blocked_middle_business': True,
    'ranking': 'comfort_first', 'direct_seller_only': True,
    'max_connections': 1, 'connection_min_minutes': 120,
    'connection_max_minutes': 240, 'international_terminal_change': False,
    'self_transfer': False, 'baggage_reclaim': False,
    'same_operator': False, 'allowed_terminal_pairs': [],
    'fallback_tier': 'primary', 'preferred_hub_region': 'europe',
    'overnight': 'if_needed_or_first', 'seat_groups': ['private_direct_aisle'],
    'hotel_rooms': 'ask', 'hotel_transfer': 'ask',
}
IMMUTABLE = {'direct_seller_only': True, 'self_transfer': False, 'max_connections': 1}
BOOLEAN_FIELDS = {'allow_first_premium', 'blocked_middle_business', 'direct_seller_only',
                  'international_terminal_change', 'self_transfer', 'baggage_reclaim', 'same_operator'}
CHOICES = {
    'cabin_floor': {'business', 'first', 'premium_economy', 'economy'},
    'long_haul_preference': {'first', 'business'},
    'ranking': {'comfort_first', 'lowest_total', 'fastest'},
    'fallback_tier': {'primary', 'last_resort', 'excluded'},
    'preferred_hub_region': {'europe', 'north_america', 'none'},
    'overnight': {'if_needed_or_first', 'requested', 'never'},
    'hotel_rooms': {'ask', 'one', 'connecting', 'two'},
    'hotel_transfer': {'ask', 'walk', 'hotel_shuttle', 'private_transfer'},
}
SEAT_GROUPS = {'private_direct_aisle', 'adult_child_pairs', 'central_adults_flanked_children',
               'pairs_consecutive_rows', 'adjacent_pairs'}


def _policy_value(field, value):
    if field in BOOLEAN_FIELDS:
        return _boolean(value)
    if field in CHOICES:
        return _choice(value, CHOICES[field])
    if field == 'max_connections':
        return _integer(value, 0, 2)
    if field in {'connection_min_minutes', 'connection_max_minutes'}:
        return _integer(value, 0, 1440)
    if field == 'seat_groups':
        if not isinstance(value, list) or not 1 <= len(value) <= 8:
            raise IntentError('Supply a bounded ordered list of seat patterns.')
        result = [_choice(v, SEAT_GROUPS) for v in value]
        if len(set(result)) != len(result):
            raise IntentError('Duplicate seat patterns.')
        return result
    if field == 'allowed_terminal_pairs':
        if not isinstance(value, list) or len(value) > 32:
            raise IntentError('Supply a bounded list of terminal pairs.')
        result = []
        for pair in value:
            if not isinstance(pair, list) or len(pair) != 2:
                raise IntentError('Each terminal rule needs an ordered pair.')
            result.append([_code(v, r'[A-Z0-9]{1,8}') for v in pair])
        if len({tuple(p) for p in result}) != len(result):
            raise IntentError('Duplicate terminal pairs.')
        return result
    raise IntentError('Unsupported policy field.')


def _scope(value, *, trip=False):
    _object(value, {'kind', 'airport'}, {'kind'})
    kind = _choice(value['kind'], {'trip'} if trip else {'general', 'solo', 'family', 'work', 'vacation', 'airport'})
    if kind == 'airport':
        return {'kind': kind, 'airport': _airport(value.get('airport'))}
    if 'airport' in value:
        raise IntentError('Airport only applies to airport-scoped rules.')
    return {'kind': kind}


def _rules(value, *, revision, trip=False, proposal=False):
    if not isinstance(value, list) or len(value) > 128:
        raise IntentError('Supply a bounded list of typed policy rules.')
    result, seen = [], set()
    required = {'id', 'field', 'value', 'scope', 'direction', 'strength'}
    for rule in value:
        _object(rule, required if proposal or trip else required | {'source', 'version', 'reason'}, required)
        rule_id = _code(rule['id'])
        if rule_id in seen:
            raise IntentError('Policy rule IDs must be unique.')
        seen.add(rule_id)
        field = _choice(rule['field'], set(DEFAULTS))
        # A revision label is not proof of a gesture. Only the private store
        # knows which saved revision is currently active.
        source = 'trip' if trip else 'supplied'
        reason = 'explicit_trip' if trip else 'supplied_rule'
        if not proposal and not trip:
            if (rule.get('source', source) != source or rule.get('version', revision) != revision
                    or rule.get('reason', reason) != reason):
                raise IntentError('Policy provenance does not match its snapshot.')
        result.append({'id': rule_id, 'field': field, 'value': _policy_value(field, rule['value']),
                       'scope': _scope(rule['scope'], trip=trip),
                       'direction': _choice(rule['direction'], {'outbound', 'return', 'both'}),
                       'strength': _choice(rule['strength'], {'hard', 'preference'}),
                       'source': source, 'version': revision, 'reason': reason})
    return result


def _snapshot(value):
    _object(value, {'revision', 'rules'}, {'revision', 'rules'})
    revision = _code(value['revision'])
    return {'revision': revision, 'rules': _rules(value['rules'], revision=revision)}


def _issue(issues, code, field, reason):
    issue = {'code': code, 'field': field, 'reason': reason}
    if issue not in issues:
        issues.append(issue)


def _request(value, issues):
    allowed = {'origin', 'destination', 'outbound_date', 'return_date', 'trip_type', 'date_mode',
               'anchor_kind', 'nights', 'party', 'seating_relationships', 'cabin_floor_by_segment',
               'point_of_sale', 'currency', 'required_bags', 'price_limit', 'hard_bounds',
               'travel_mode', 'policy_revision', 'date_window', 'constraints'}
    _object(value, allowed)
    result = {}
    for field in ('origin', 'destination'):
        if field in value:
            result[field] = _airport(value[field])
    for field in ('outbound_date', 'return_date'):
        if field in value:
            result[field] = _date(value[field])
    enums = {'trip_type': {'one_way', 'round_trip'}, 'date_mode': {'exact', 'flexible'},
             'anchor_kind': {'home_departure', 'destination_arrival'}, 'travel_mode': {'work', 'vacation'}}
    for field, choices in enums.items():
        if field in value:
            result[field] = _choice(value[field], choices)
    for field, pattern in (('point_of_sale', r'[A-Z]{2}'), ('currency', r'[A-Z]{3}')):
        if field in value:
            result[field] = _code(value[field], pattern)
    if 'policy_revision' in value:
        result['policy_revision'] = _code(value['policy_revision'])
    if 'nights' in value:
        result['nights'] = _integer(value['nights'], 0, 365)
    if 'party' in value:
        party = value['party']
        if not isinstance(party, list) or not 1 <= len(party) <= 20:
            raise IntentError('Supply every traveler; an empty party is not one adult.')
        refs, members = set(), []
        for member in party:
            _object(member, {'traveler_ref', 'age_outbound', 'age_return', 'individually_ticketed'}, {'traveler_ref'})
            ref = _code(member['traveler_ref'])
            if ref in refs:
                raise IntentError('Traveler references must be unique.')
            refs.add(ref)
            item = {'traveler_ref': ref}
            for field in ('age_outbound', 'age_return'):
                if field in member:
                    item[field] = _integer(member[field], 0, 120)
            if 'individually_ticketed' in member:
                item['individually_ticketed'] = _boolean(member['individually_ticketed'])
            if 'age_outbound' not in item:
                _issue(issues, 'missing_party_age', 'party', 'Provide age on travel dates, not birth dates or names.')
            if result.get('trip_type') == 'round_trip' and 'age_return' not in item:
                _issue(issues, 'missing_party_age', 'party', 'Provide return-date ages; do not assume no birthday.')
            if 'age_outbound' in item and 'age_return' in item:
                delta = item['age_return'] - item['age_outbound']
                if delta < 0 or delta > 1:
                    _issue(issues, 'party_age_conflict', 'party', 'Check ages against both travel dates.')
            ages = [item[k] for k in ('age_outbound', 'age_return') if k in item]
            if ages and min(ages) < 18 and not item.get('individually_ticketed'):
                _issue(issues, 'child_ticketing_required', 'party', 'Confirm an individual ticket for each child.')
            members.append(item)
        result['party'] = members
        if all('age_outbound' in m and m['age_outbound'] < 18 for m in members):
            _issue(issues, 'party_adult_required', 'party', 'Confirm an accompanying adult and applicable carrier rules.')
    if 'seating_relationships' in value:
        relationships = value['seating_relationships']
        if not isinstance(relationships, list) or len(relationships) > 64:
            raise IntentError('Supply bounded traveler seating relationships.')
        result['seating_relationships'] = []
        refs = {m['traveler_ref'] for m in result.get('party', [])}
        for relationship in relationships:
            _object(relationship, {'adult', 'child', 'relationship'}, {'adult', 'child', 'relationship'})
            item = {k: _code(relationship[k]) for k in ('adult', 'child')}
            item['relationship'] = _choice(relationship['relationship'], {'adjacent', 'same_row', 'within_reach'})
            members = {m['traveler_ref']: m for m in result.get('party', [])}
            adult, child = members.get(item['adult'], {}), members.get(item['child'], {})
            if (item['adult'] == item['child'] or not {item['adult'], item['child']} <= refs
                    or adult.get('age_outbound', -1) < 18 or child.get('age_outbound', 18) >= 18):
                _issue(issues, 'party_relationship_conflict', 'seating_relationships', 'Link a child to a different accompanying adult.')
            result['seating_relationships'].append(item)
    children = [m['traveler_ref'] for m in result.get('party', []) if m.get('age_outbound', 18) < 18]
    related = {r['child'] for r in result.get('seating_relationships', [])}
    if set(children) - related:
        _issue(issues, 'missing_seating_relationship', 'seating_relationships', 'Confirm an adult-child seating relationship for each child; carrier rules still require verification.')
    if 'cabin_floor_by_segment' in value:
        cabins = value['cabin_floor_by_segment']
        if not isinstance(cabins, list) or len(cabins) > 4:
            raise IntentError('Supply bounded per-segment cabin requirements.')
        result['cabin_floor_by_segment'] = []
        seen = set()
        for cabin in cabins:
            _object(cabin, {'direction', 'segment', 'cabin'}, {'direction', 'segment', 'cabin'})
            item = {'direction': _choice(cabin['direction'], {'outbound', 'return'}),
                    'segment': _integer(cabin['segment'], 0, 1),
                    'cabin': _choice(cabin['cabin'], CHOICES['cabin_floor'])}
            key = (item['direction'], item['segment'])
            if key in seen:
                _issue(issues, 'hard_rule_conflict', 'cabin_floor_by_segment', 'Provide one cabin floor per operating segment.')
            seen.add(key)
            if item['cabin'] not in {'first', 'business'}:
                _issue(issues, 'business_floor_required', 'cabin_floor_by_segment', 'Every flight must sell business or first, including feeders.')
            result['cabin_floor_by_segment'].append(item)
    if 'required_bags' in value:
        bags = _object(value['required_bags'], {'checked_per_traveler', 'cabin_per_traveler'}, {'checked_per_traveler', 'cabin_per_traveler'})
        result['required_bags'] = {k: _integer(v, 0, 5) for k, v in bags.items()}
    if 'price_limit' in value:
        limit = _object(value['price_limit'], {'currency', 'party_total_minor'}, {'currency', 'party_total_minor'})
        result['price_limit'] = {'currency': _code(limit['currency'], r'[A-Z]{3}'),
                                 'party_total_minor': _integer(limit['party_total_minor'], 0, 10**12)}
        if result.get('currency') and limit['currency'] != result['currency']:
            _issue(issues, 'currency_conflict', 'price_limit', 'Express the party limit in the requested pricing currency.')
    if 'hard_bounds' in value:
        bounds = value['hard_bounds']
        if not isinstance(bounds, list) or len(bounds) > 16:
            raise IntentError('Supply bounded dated time constraints.')
        result['hard_bounds'] = []
        for bound in bounds:
            _object(bound, {'direction', 'kind', 'at', 'zone'}, {'direction', 'kind', 'at', 'zone'})
            item = {'direction': _choice(bound['direction'], {'outbound', 'return'}),
                    'kind': _choice(bound['kind'], {'arrival_before', 'arrival_after', 'departure_before', 'departure_after'})}
            try:
                at = dt.datetime.fromisoformat(bound['at'])
                zone = ZoneInfo(bound['zone'])
                if (at.utcoffset() is None or at.astimezone(zone).replace(tzinfo=None) != at.replace(tzinfo=None)
                        or at.astimezone(zone).utcoffset() != at.utcoffset()):
                    raise ValueError
            except (ValueError, TypeError, ZoneInfoNotFoundError):
                raise IntentError('Hard times require a dated offset matching an IANA zone.') from None
            item.update(at=at.isoformat(), zone=zone.key)
            result['hard_bounds'].append(item)
        for direction in ('outbound', 'return'):
            for event in ('arrival', 'departure'):
                lower = [dt.datetime.fromisoformat(b['at']) for b in result['hard_bounds'] if b['direction'] == direction and b['kind'] == event + '_after']
                upper = [dt.datetime.fromisoformat(b['at']) for b in result['hard_bounds'] if b['direction'] == direction and b['kind'] == event + '_before']
                if lower and upper and max(lower) > min(upper):
                    _issue(issues, 'hard_time_conflict', 'hard_bounds', 'The hard time interval is empty.')
    if 'constraints' in value:
        rules = _rules(value['constraints'], revision='trip', trip=True)
        result['constraints'] = [{k: v for k, v in r.items() if k not in {'source', 'version', 'reason'}} for r in rules]
    if 'date_window' in value:
        window = _object(value['date_window'], {'before', 'after'}, {'before', 'after'})
        result['date_window'] = {k: _integer(v, 0, 366) for k, v in window.items()}
    elif result.get('date_mode'):
        offset = 10 if result['date_mode'] == 'flexible' else 0
        result['date_window'] = {'before': offset, 'after': offset}
    if result.get('date_mode') == 'exact' and any(result.get('date_window', {}).values()):
        _issue(issues, 'exact_anchor_conflict', 'date_window', 'An exact anchor cannot be shifted.')
    for field in ('origin', 'destination', 'outbound_date', 'trip_type', 'date_mode', 'anchor_kind', 'party', 'point_of_sale', 'currency', 'required_bags'):
        if field not in result:
            _issue(issues, 'missing_trip_field', field, 'Confirm this material trip choice before searching.')
    if result.get('origin') and result.get('origin') == result.get('destination'):
        _issue(issues, 'airport_conflict', 'destination', 'Choose distinct origin and destination airports.')
    if result.get('trip_type') == 'round_trip' and 'return_date' not in result:
        _issue(issues, 'missing_trip_field', 'return_date', 'A round trip needs a return anchor.')
    if result.get('trip_type') == 'one_way' and 'return_date' in result:
        _issue(issues, 'trip_type_conflict', 'return_date', 'A one-way request cannot also specify a return anchor.')
    if 'return_date' in result and 'outbound_date' in result and result['return_date'] < result['outbound_date']:
        _issue(issues, 'date_conflict', 'return_date', 'The return anchor precedes the outbound anchor.')
    return result


def _effective(request, rules, direction, airport, issues, provenance):
    family = len(request.get('party', [])) > 1 or any(m.get('age_outbound', 18) < 18 for m in request.get('party', []))
    party_kind = 'family' if family else 'solo'
    levels = {'general': 1, party_kind: 2, request.get('travel_mode'): 3, 'airport': 4, 'trip': 5}
    applicable = [r for r in rules if r['direction'] in {direction, 'both'}
                  and r['scope']['kind'] in levels
                  and (r['scope']['kind'] != 'airport' or r['scope']['airport'] == airport)]
    effective = {}
    for field, default in DEFAULTS.items():
        if field == 'seat_groups' and family:
            default = ['central_adults_flanked_children', 'pairs_consecutive_rows']
        candidates = [r for r in applicable if r['field'] == field]
        hard = [r for r in candidates if r['strength'] == 'hard']
        pool = hard or candidates
        top = max((levels[r['scope']['kind']] for r in pool), default=0)
        winners = sorted((r for r in pool if levels[r['scope']['kind']] == top), key=lambda r: r['id'])
        if winners and any(r['value'] != winners[0]['value'] for r in winners[1:]):
            _issue(issues, 'hard_rule_conflict' if hard else 'preference_conflict', field, 'Equally scoped rules disagree; choose the intended value.')
        chosen = winners[0] if winners else {'id': 'default.' + field, 'source': 'builtin', 'version': '1', 'reason': 'comfort_and_safety_default', 'value': default}
        value = chosen['value']
        if chosen['source'] == 'builtin' and isinstance(value, list):
            value = [list(v) if isinstance(v, list) else v for v in value]
        if ((field in IMMUTABLE and value != IMMUTABLE[field] and not (field == 'max_connections' and value == 0))
                or (field == 'cabin_floor' and value not in {'business', 'first'})):
            _issue(issues, 'nondelegable_policy_conflict', field, 'This request would relax the supported safety or seller boundary.')
        # Airport defaults can tighten, but not silently relax, the same-day envelope.
        if chosen.get('scope', {}).get('kind') == 'airport':
            relaxes = ((field == 'connection_min_minutes' and value < 120)
                       or (field == 'connection_max_minutes' and value > 240)
                       or (field in {'international_terminal_change', 'baggage_reclaim'} and value))
            if relaxes:
                _issue(issues, 'airport_override_conflict', field, 'An airport override may tighten rules; a relaxation requires an explicit trip constraint.')
        effective[field] = value
        provenance.append({k: chosen[k] for k in ('id', 'source', 'version', 'reason')} | {
            'field': field, 'direction': direction, 'airport': airport,
            'overridden_rule_ids': sorted(r['id'] for r in candidates if r is not chosen)})
    if effective['connection_min_minutes'] > effective['connection_max_minutes']:
        _issue(issues, 'hard_rule_conflict', 'connection_minutes', 'The permitted connection interval is empty.')
    return effective


def resolve(payload):
    """Validate supplied sanitized data only; never read storage, profiles or the clock."""
    _object(payload, {'request', 'policy'}, {'request'})
    issues = []
    request = _request(payload['request'], issues)
    policy = _snapshot(payload.get('policy', {'revision': 'builtin-v1', 'rules': []}))
    if request.get('policy_revision', policy['revision']) != policy['revision']:
        _issue(issues, 'policy_revision_conflict', 'policy_revision', 'The request and supplied policy snapshot revisions differ.')
    request['policy_revision'] = policy['revision']
    rules = policy['rules'] + _rules(request.get('constraints', []), revision='trip', trip=True)
    directions = ['outbound', 'return'] if request.get('trip_type') == 'round_trip' else ['outbound']
    provenance = []
    effective = {d: _effective(request, rules, d, None, issues, provenance) for d in directions}
    airports = sorted({r['scope']['airport'] for r in rules if r['scope']['kind'] == 'airport'})
    effective['airports'] = {a: {d: _effective(request, rules, d, a, issues, provenance) for d in directions} for a in airports}
    return {'schema': SCHEMA, 'status': 'needs_input' if issues else 'ok', 'request': request,
            'policy': policy, 'effective_policy': effective, 'issues': issues, 'provenance': provenance}


def _review(title, detail):
    """Fit the existing native fail-closed dialog; every page needs a real gesture."""
    rows = []
    for line in detail.splitlines():
        rows.extend(textwrap.wrap(line, width=56) or [''])
    pages = [rows[i:i + 12] for i in range(0, len(rows), 12)] or [[]]
    for number, page in enumerate(pages, 1):
        if private.dialog(title, f'Page {number} of {len(pages)}; cancel leaves stored values unchanged.\n'
                          + '\n'.join(page)) is None:
            return False
    return True


def _display_snapshot(snapshot):
    if snapshot is None:
        return 'No active saved preferences.'
    rows = ['Revision: ' + snapshot['revision']]
    for rule in snapshot['rules']:
        scope = rule['scope']['kind']
        if scope == 'airport':
            scope += ':' + rule['scope']['airport']
        rows.append(f"{rule['id']} [{scope}; {rule['direction']}; {rule['strength']}] "
                    f"{rule['field']}={json.dumps(rule['value'], separators=(',', ':'))}")
    return '\n'.join(rows)


class Preferences:
    """Trusted operator surface. Not registered on the public model operation channel."""
    def __init__(self, store):
        self.store = store

    def snapshot(self):
        record = self.store.get_profile(PROFILE)
        if record is None or record['status'] != 'active':
            return None
        return _snapshot(self.store.get_policy(record['revision']))

    def view(self):
        snapshot = self.snapshot()
        _review('Local flight preferences', _display_snapshot(snapshot)
                + '\nBuilt-in defaults apply where not overridden. No active plans change.')
        return {'status': 'ok', 'active': snapshot is not None,
                'revision': snapshot['revision'] if snapshot else None}

    def correct(self, rules):
        revision = 'preferences-' + uuid.uuid4().hex
        normalized = _rules(rules, revision=revision, proposal=True)
        # Native approval cannot authorize an unsupported hard boundary.
        issues, provenance = [], []
        for airport in [None] + sorted({r['scope']['airport'] for r in normalized if r['scope']['kind'] == 'airport'}):
            for mode in ('work', 'vacation'):
                for party in ([{'age_outbound': 30}], [{'age_outbound': 30}, {'age_outbound': 8}]):
                    for direction in ('outbound', 'return'):
                        _effective({'travel_mode': mode, 'party': party}, normalized, direction, airport, issues, provenance)
        if issues:
            raise IntentError('Resolve conflicting or unsupported preference rules before native review.')
        old = self.snapshot()
        new = {'revision': revision, 'rules': normalized}
        detail = ('Old values and scopes:\n' + _display_snapshot(old)
                  + '\nNew values and scopes:\n' + _display_snapshot(new)
                  + '\nApplies to future explicitly chosen profiles only. Existing plans and watches do not change.')
        if not _review('Save these flight preferences?', detail):
            return {'status': 'cancelled', 'changed': False}
        with self.store.transaction() as db:
            db.execute('INSERT INTO storage_policies VALUES (?,?)', (revision, json.dumps(new, allow_nan=False)))
            record = self.store.get_profile(PROFILE) or {'revisions': []}
            record.update(status='active', revision=revision, revisions=record['revisions'] + [revision])
            db.execute('INSERT INTO private.profiles VALUES (?,?) ON CONFLICT(id) DO UPDATE SET fields=excluded.fields',
                       (PROFILE, json.dumps(record, allow_nan=False)))
        return {'status': 'ok', 'changed': True, 'revision': revision}

    def revoke(self):
        record = self.store.get_profile(PROFILE)
        if record is None or record['status'] == 'revoked':
            return {'status': 'ok', 'changed': False}
        detail = ('Stop using the saved preference revision for future trips. Existing plan and watch snapshots '
                  'remain unchanged. Stored revisions remain available locally until forgotten.')
        if not _review('Revoke saved flight preferences?', detail):
            return {'status': 'cancelled', 'changed': False}
        record['status'] = 'revoked'
        self.store.put_profile(PROFILE, record)
        return {'status': 'ok', 'changed': True}

    def forget(self):
        record = self.store.get_profile(PROFILE)
        if record is None:
            return {'status': 'ok', 'changed': False}
        if not _review('Forget saved flight preferences?',
                       'Delete this preference profile and its stored revisions. Existing plan snapshots do not change. '
                       'Logical deletion does not erase OS snapshots or external backups.'):
            return {'status': 'cancelled', 'changed': False}
        with self.store.transaction() as db:
            for revision in record['revisions']:
                db.execute('DELETE FROM storage_policies WHERE id=?', (revision,))
            db.execute('DELETE FROM private.profiles WHERE id=?', (PROFILE,))
        self.store._truncate()
        return {'status': 'ok', 'changed': True}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise IntentError('Duplicate JSON fields are not supported.')
        result[key] = value
    return result


def _invalid_constant(_):
    raise IntentError('Non-finite JSON is unsupported.')


def preferences(argv):
    """Operator-only CLI. Typed proposals enter stdin; consent comes only from native UI."""
    parser = argparse.ArgumentParser(prog='flights preferences', description='Review local defaults with a native macOS gesture; never changes existing plans.')
    parser.add_argument('action', choices=('view', 'apply', 'correct', 'revoke', 'forget'))
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code)
    try:
        proposal = None
        if args.action in ('correct','apply'):
            raw = sys.stdin.read(MAX_INPUT + 1)
            if len(raw) > MAX_INPUT:
                raise IntentError('Preference proposal exceeds the input limit.')
            proposal = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_constant)
            if args.action == 'correct':
                _object(proposal, {'rules'}, {'rules'})
                _rules(proposal['rules'], revision='proposal', proposal=True)
            else:
                _object(proposal, {'request'}, {'request'})
        with Storage() as store:
            controller = Preferences(store)
            if args.action == 'apply':
                current = controller.snapshot()
                if current is None:
                    raise IntentError('No active preferences. Use intent with explicit trip rules.')
                result = resolve({'request': proposal['request'], 'policy': current})
                if not _review('Apply this policy to the supplied request?',
                               _display_snapshot(current) + '\nRelease these sanitized rules and resolved trip to local output for this request only.'):
                    result = {'status':'cancelled','changed':False}
            else:
                result = controller.correct(proposal['rules']) if proposal is not None else getattr(controller, args.action)()
        print(json.dumps(result, sort_keys=True))
        return 0
    except (IntentError, private.ConsentError, StorageError) as exc:
        print(json.dumps({'status': 'blocked', 'reason': str(exc)}, sort_keys=True))
        return 2
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        print(json.dumps({'status': 'blocked', 'reason': 'Malformed preference proposal.'}))
        return 2
    except (sqlite3.Error, OSError):
        print(json.dumps({'status': 'failed', 'reason': 'Private preference storage unavailable.'}))
        return 1
