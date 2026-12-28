"""Pure changes from normalized comparison evidence; never collect or change travel."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import re


_FEATURES = ('seat_type', 'direct_aisle_access', 'privacy_door', 'bed_length', 'pitch', 'width')


def _known(value):
    return value is not None and value != '' and value != 'unknown' and value != {} and value != []


def _fresh(observed, until, now):
    return (type(observed) is int and type(until) is int
            and observed <= now < min(until, observed + 900))


def _pair(transfer, segments):
    if transfer.get('segments'):
        return transfer['segments']
    direction = transfer.get('direction', transfer.get('scope', {}).get('direction'))
    path = [leg['id'] for leg in segments if leg.get('direction') == direction]
    index = transfer.get('index')
    return path[index:index + 2] if type(index) is int else []


def _terminal(transfer, field, ref):
    resolved = transfer.get('resolved_facts', {}).get(field, {})
    if not _known(resolved.get('value')):
        return None
    facts = [fact for fact in transfer.get('evidence', [])
             if fact.get('field') == field and fact.get('scope', {}).get('segments') == [ref]
             and not fact.get('issue') and not fact.get('superseded')
             and fact.get('value') == resolved['value']
             and fact.get('confidence') == resolved.get('confidence')]
    if not facts:
        return None
    fact = max(facts, key=lambda item: item['observed_at'])
    return dict(value=deepcopy(resolved['value']), confidence=fact['confidence'],
                observed_at=fact['observed_at'], valid_until=fact.get('valid_until'))


def project(row):
    """Project one minimized extra dictionary per ordered, normalized segment.

    ``watch_patterns`` is the effective ordered policy, not a caller's score.
    Proposals remain proposals. ``assigned_seats`` is retained only when a
    private purchase/update confirmation has independently established it.
    """
    segments = row['segments']
    projected = []
    for leg in segments:
        patterns = list(row.get('watch_patterns', {}).get(leg.get('direction'), []))
        feasible = set()
        for proposal in leg.get('seating', {}).get('proposals', []):
            pricing = proposal.get('pricing', {})
            assignment = proposal.get('assignment', {})
            if (proposal.get('pattern') in patterns and proposal.get('state') == 'fit-verified'
                    and pricing.get('selectable') is True and type(pricing.get('total_minor')) is int
                    and set(assignment) == set(row['party'])
                    and len(set(assignment.values())) == len(assignment)):
                feasible.add(patterns.index(proposal['pattern']))
        extra = dict(features={key: deepcopy(leg['features'][key]) for key in _FEATURES
                               if key in leg.get('features', {})},
                     topology_key=leg.get('topology_key'),
                     layout_rows={str(item['number']): deepcopy(item['blocks'])
                                  for item in leg.get('seat_rows', [])},
                     seat_options=dict(patterns=patterns, feasible=sorted(feasible), state=leg.get('fit')),
                     terminals={}, transfers=[])
        if isinstance(leg.get('assigned_seats'), dict) and leg['assigned_seats']:
            assignment = leg['assigned_seats']
            if set(assignment) == set(row['party']) and len(set(assignment.values())) == len(assignment):
                extra['assigned_seats'] = dict(assignment)
        for transfer in row.get('transfers', []):
            pair = _pair(transfer, segments)
            if len(pair) != 2 or leg['id'] not in pair:
                continue
            # This watch capability does not extend to independent/overnight tickets.
            if transfer.get('boundary_type', 'protected') != 'protected':
                continue
            extra['transfers'].append(dict(segments=list(pair), decision=transfer.get('decision'),
                reasons=sorted(item['code'] for item in transfer.get('reasons', [])),
                complete=not transfer.get('gaps')))
            side = 'arrival' if leg['id'] == pair[0] else 'departure'
            terminal = _terminal(transfer, side + '_terminal', leg['id'])
            if terminal:
                extra['terminals'][side] = terminal
        projected.append(extra)
    return projected


def _compare(old, new):
    return old != new if _known(old) and _known(new) else None


def _event(kind, checks, confirmed=True):
    """Unknown components cannot clear another component's ongoing condition."""
    changed = sorted({reason for reason, value in checks if value is True})
    if changed:
        return dict(kind=kind, state='active', detail=dict(
            reason=changed[0] if len(changed) == 1 else 'multiple-changes', reasons=changed,
            confidence='confirmed' if confirmed else 'inferred'))
    if checks and confirmed and all(value is False for _, value in checks):
        return dict(kind=kind, state='recovered', detail=dict(reason='baseline-restored', confidence='confirmed'))
    return None


def _equipment(old, new):
    checks = []
    before, after = old.get('equipment'), new.get('equipment')
    if isinstance(before, dict):
        for field in ('family', 'subtype'):
            if _known(before.get(field)):
                checks.append(('equipment-changed', _compare(before[field], after.get(field) if isinstance(after, dict) else None)))
    elif _known(before):
        checks.append(('equipment-changed', _compare(before, after)))
    for field, reason in (('configuration', 'configuration-changed'), ('cabin', 'cabin-changed')):
        if _known(old.get(field)):
            checks.append((reason, _compare(old[field], new.get(field))))
    for field, value in old.get('features', {}).items():
        if _known(value):
            checks.append(('product-changed', _compare(value, new.get('features', {}).get(field))))
    if _known(old.get('topology_key')):
        checks.append(('layout-changed', _compare(old['topology_key'], new.get('topology_key'))))
    else:
        # Older normalized rows retain only proposed seats' complete rows.
        # A newly selected row is not a refit, nor proof of layout recovery.
        rows, current = old.get('layout_rows', {}), new.get('layout_rows', {})
        if rows:
            overlap = rows.keys() & current.keys()
            value = (True if any(rows[key] != current[key] for key in overlap)
                     else False if rows.keys() <= current.keys() else None)
            checks.append(('layout-changed', value))
    return checks


def _instant(value):
    if type(value) is int:
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return int(parsed.timestamp()) if parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _schedule(old, new, now):
    checks, confirmed = [], True
    for field in ('departure', 'arrival'):
        if _known(old.get(field)):
            checks.append((field + '-changed', _compare(_instant(old[field]), _instant(new.get(field)))))
    if _known(old.get('flight')):
        checks.append(('operating-flight-changed', _compare(old['flight'], new.get('flight'))))
    for side, fact in old.get('terminals', {}).items():
        current = new.get('terminals', {}).get(side, {})
        observed, until = current.get('observed_at'), current.get('valid_until')
        fresh = (type(observed) is int and observed <= now
                 and now < (until if type(until) is int else observed + 86400))
        value = _compare(fact.get('value'), current.get('value')) if fresh else None
        if current.get('confidence') == 'inferred':
            if value is True:
                confirmed = False
            else:
                value = None
        elif current.get('confidence') != 'confirmed':
            value = None
        checks.append((side + '-terminal-changed', value))
    return checks, confirmed


def _seats(old, new):
    checks = []
    before, after = old.get('seat_options', {}), new.get('seat_options', {})
    if before.get('patterns'):
        value = None
        known_states = ('fit-verified', 'layout-capable', 'needs-acceptance', 'rejected')
        if (before['patterns'] == after.get('patterns') and before.get('state') in known_states
                and after.get('state') in known_states):
            a, b = before.get('feasible', []), after.get('feasible', [])
            if after.get('state') == 'fit-verified' and b:
                value = not a or min(b) < min(a)
            elif after.get('state') in ('layout-capable', 'needs-acceptance', 'rejected'):
                value = False
        checks.append(('superior-party-seating', value))
    if old.get('assigned_seats'):
        checks.append(('seat-reassignment', _compare(old['assigned_seats'], new.get('assigned_seats'))))
    return checks


def _transfers(old, new):
    checks = []
    current = {tuple(item['segments']): item for item in new.get('transfers', [])}
    for previous in old.get('transfers', []):
        if previous.get('decision') != 'compliant' or not previous.get('complete'):
            continue
        item = current.get(tuple(previous['segments']), {})
        value = (True if item.get('decision') == 'rejected' and item.get('reasons')
                 else False if item.get('decision') == 'compliant' and item.get('complete') else None)
        checks.append(('broken-transfer', value))
    return checks


def _public_equipment(before, after):
    if isinstance(before, dict) and isinstance(after, dict):
        return _equipment({'equipment': before}, {'equipment': after})
    if isinstance(before, str) and isinstance(after, str):
        return [('equipment-changed', _compare(before, after))]
    if not isinstance(before, dict) or not isinstance(after, str):
        return []
    family, subtype = before.get('family'), before.get('subtype')
    if after in (family, subtype):
        return []
    # Timetables publish labels, while layout evidence uses family/subtype codes.
    # Compare explicit common code forms or known distinct model families only;
    # unfamiliar labels and differently spelled variants stay unverified.
    if (isinstance(subtype, str)
            and any(re.fullmatch(pattern, subtype) and re.fullmatch(pattern, after)
                    for pattern in (r'A\d{3}', r'B\d{2}[A-Z0-9]'))):
        return [('equipment-changed', True)]
    def model(value):
        if not isinstance(value, str):
            return None
        match = re.fullmatch(r'(?:Airbus )?(A\d{3})(?:-\d{3,4})?', value, re.IGNORECASE)
        if match:
            return match[1].upper()
        match = re.fullmatch(r'(?:Boeing )?B?(7\d7)(?:-\d{1,3}[A-Z]*)?(?: \((?:WL|Sharklets)\))?',
                             value, re.IGNORECASE)
        return match[1] if match else None
    old_model, new_model = model(family), model(after)
    return [('equipment-changed', old_model != new_model)] if old_model and new_model else []


def detect(spec, source, observation, now):
    """Return at most one aggregate transition per enrolled kind for this leg.

    A ``refreshed`` leg must be supplied by the trusted private comparison path;
    this pure helper cannot authenticate a caller. Public timetables are only
    inferred change evidence, never proof of cancellation or recovery.
    """
    old = next((leg for leg in spec['legs'] if leg['id'] == source.get('leg')), None)
    if (old is None or type(now) is not int or now >= spec.get('expires_at', now + 1)
            or (_instant(old.get('departure')) is not None and _instant(old['departure']) <= now)):
        return []
    enrolled = spec.get('events', [])
    if 'refreshed' not in observation:
        if source.get('access') != 'public' or source.get('action') != 'schedule':
            return []
        checks = []
        for field in ('departure', 'arrival'):
            value = observation.get(field)
            baseline = old.get(field + '_local')
            if baseline and _known(value):
                checks.append((field + '-changed', _compare(baseline[:16], value[:16])))
        events = [_event('schedule', checks, False)] if 'schedule' in enrolled else []
        if 'equipment' in enrolled:
            equipment = _public_equipment(old.get('equipment'), observation.get('equipment'))
            events.append(_event('equipment', equipment, False))
        return [event for event in events if event]
    new = observation['refreshed']
    if (not isinstance(new, dict) or new.get('id') != old['id'] or observation.get('confidence') != 'confirmed'
            or not _fresh(observation.get('observed_at'), observation.get('current_until'), now)
            or observation['observed_at'] < spec.get('baseline', {}).get('observed_at', 0)):
        return []
    events = []
    checks = {}
    checks['equipment'] = (_equipment(old, new), True)
    checks['schedule'] = _schedule(old, new, now)
    checks['seats'] = (_seats(old, new), True)
    checks['transfer'] = (_transfers(old, new), True)
    cancellation = new.get('cancellation', {})
    if (cancellation.get('confidence') == 'confirmed' and cancellation.get('source_kind') in ('airline', 'airport')
            and type(cancellation.get('value')) is bool
            and _fresh(cancellation.get('observed_at'), cancellation.get('valid_until'), now)):
        checks['cancellation'] = ([('official-cancellation', cancellation['value'])], True)
    for kind, (comparisons, confirmed) in checks.items():
        if kind in enrolled:
            event = _event(kind, comparisons, confirmed)
            if event:
                events.append(event)
    return events
