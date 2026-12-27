"""Pure, evidence-only recommendation ordering for normalized airline quotes.

The controller owns validation and quote invalidation. This module never upgrades
an unresolved row, combines tickets, converts currencies, or changes evidence.
"""

from collections import defaultdict
from math import inf
from typing import Any, Dict, Iterable, List, Tuple


_FITS = {"fit-verified": 0, "layout-capable": 1}
_CABINS = {"international_first": 0, "business": 1, "domestic_first": 2,
           "unknown": 3}
_CLOCKS = {"current": ("current_until", 900),
           "as_observed": ("compare_until", 86400)}


def _class(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (tuple(row["overnight"]), tuple(row["cabins"]), row["ticket_shape"])


def _universe(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (row["currency"], tuple(row["party"]))


def _comparison(row: Dict[str, Any]) -> Tuple[Any, ...]:
    # Unequal destination stays are an explicit tradeoff, not a dominance claim.
    return (_universe(row), tuple(row["dates"]), row["nights"], _class(row))


def _known(value: Any) -> Any:
    return inf if value is None else value


def _buffer(row: Dict[str, Any]) -> Any:
    value = row["buffer_minutes"]
    return inf if value is None else -value


def _cabin(row: Dict[str, Any]) -> Tuple[Any, ...]:
    tiers = tuple(_CABINS.get(value, 3) for value in row["cabins"])
    return (-tiers.count(0), max(tiers, default=3), tuple(sorted(tiers)))


def _comfort(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (_cabin(row), _FITS[row["fit"]], _known(row["product"]),
            _known(row["processes"]), _buffer(row),
            _known(row["elapsed_minutes"]), row["total_minor"],
            not row["preferred_region"], row["id"])


def _cost(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (row["total_minor"], _comfort(row))


def _fast(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (_known(row["elapsed_minutes"]), _comfort(row))


def _tradeoffs(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (tuple(row["stops"]) + (_FITS[row["fit"]], _known(row["product"]),
            _known(row["processes"]), _buffer(row),
            _known(row["elapsed_minutes"]), row["total_minor"]))


def _dominates(left: Iterable[Any], right: Iterable[Any]) -> bool:
    better = False
    for left_value, right_value in zip(left, right):
        if left_value > right_value:
            return False
        if left_value < right_value:
            better = True
    return better


def _exclusion(row: Dict[str, Any], now: int, deadline: str,
               lifetime: int) -> Any:
    if row["state"] != "eligible":
        return row["state"]
    if row["fit"] not in _FITS:
        return "fit_unresolved"
    if row["total_minor"] is None:
        return "total_unverified"
    if row["observed_at"] > now:
        return "not_yet_observed"
    if now >= min(row[deadline], row["observed_at"] + lifetime):
        return "quote_expired"
    return None


def _savings(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    anchors = {}
    for row in rows:
        if row["offset"] != 0:
            continue
        key = (_universe(row), _class(row), row["fit"], row["restrictions"])
        anchors[key] = min(anchors.get(key, row["total_minor"]),
                           row["total_minor"])
    result = {}
    for row in rows:
        key = (_universe(row), _class(row), row["fit"], row["restrictions"])
        anchor = anchors.get(key)
        result[row["id"]] = (None if anchor is None
                             else anchor - row["total_minor"])
    return result


def _horizon(rows: List[Dict[str, Any]], now: int, name: str,
             flexible: bool) -> Dict[str, Any]:
    deadline, lifetime = _CLOCKS[name]
    excluded = {}
    candidates = []
    for row in rows:
        reason = _exclusion(row, now, deadline, lifetime)
        if reason is None:
            candidates.append(row)
        else:
            excluded[row["id"]] = reason

    # A primary awaiting confirmation or refresh cannot hold a fallback, but
    # inventory closure alone cannot release the fallback as a firm pick.
    pending_primary = defaultdict(set)
    for row in rows:
        if row['state'] == 'conditional' or (row['state'] == 'eligible' and row['id'] in excluded):
            for i, fallback in enumerate(row['fallback']):
                if not fallback:
                    pending_primary[_comparison(row)].add(i)
    groups = defaultdict(list)
    for row in candidates:
        groups[_comparison(row)].append(row)
    suppressed = {}
    suppressed_by = {}
    provisional = []
    provisional_reasons = {}
    released = []
    for group in groups.values():
        verified = [row for row in group if row["fit"] == "fit-verified"]
        primaries = defaultdict(list)
        for primary in verified:
            for direction, fallback in enumerate(primary["fallback"]):
                if not fallback:
                    primaries[direction].append(primary["id"])
        for row in group:
            holders = set()
            pending = False
            for direction, fallback in enumerate(row["fallback"]):
                if not fallback:
                    continue
                holders.update(primaries[direction])
                if not row["primary_closed"][direction] or direction in pending_primary[_comparison(row)]:
                    pending = True
            if holders:
                suppressed[row["id"]] = "fallback_held"
                suppressed_by[row["id"]] = sorted(holders)
            elif pending:
                provisional.append(row["id"])
                provisional_reasons[row["id"]] = "primary_coverage_open"
            else:
                released.append(row)

    groups = defaultdict(list)
    for row in released:
        groups[_comparison(row)].append(row)
    stop_survivors = []
    for group in groups.values():
        verified = [row for row in group if row["fit"] == "fit-verified"]
        for row in group:
            dominators = [other["id"] for other in verified
                          if _dominates(other["stops"], row["stops"])]
            if dominators:
                suppressed[row["id"]] = "stop_dominated"
                suppressed_by[row["id"]] = sorted(dominators)
            else:
                stop_survivors.append(row)

    groups = defaultdict(list)
    for row in stop_survivors:
        groups[_comparison(row)].append(row)
    frontier = []
    for group in groups.values():
        verified = [(row, _tradeoffs(row)) for row in group
                    if row["fit"] == "fit-verified"]
        for row in group:
            tradeoffs = _tradeoffs(row)
            dominators = [other["id"] for other, values in verified
                          if _dominates(values, tradeoffs)]
            if dominators:
                suppressed[row["id"]] = "pareto_dominated"
                suppressed_by[row["id"]] = sorted(dominators)
            else:
                frontier.append(row)

    frontier.sort(key=lambda row: (_universe(row), _comfort(row)))
    # Never compare native payable totals, or choose a winner, across currencies
    # or distinct parties. Multiple labels on one sale produce one pick only.
    universes = defaultdict(list)
    for row in frontier:
        universes[_universe(row)].append(row)
    picks = {}

    def pick(row: Dict[str, Any], label: str) -> None:
        item = picks.setdefault(row["id"], {"id": row["id"], "labels": []})
        if label not in item["labels"]:
            item["labels"].append(label)

    for universe in sorted(universes):
        pool = universes[universe]
        pick(min(pool, key=_comfort), "comfort")
        pick(min(pool, key=_cost), "lowest_total")
        timed = [row for row in pool if row["elapsed_minutes"] is not None]
        if timed:
            pick(min(timed, key=_fast), "fastest")
        if flexible:
            classes = defaultdict(list)
            for row in pool:
                classes[_class(row)].append(row)
            for comparison_class in sorted(classes):
                pick(min(classes[comparison_class], key=_cost), "class_lowest")

    savings = _savings(candidates)
    best_totals = {}
    for universe in sorted(universes):
        pool = universes[universe]
        best_totals.setdefault(universe[0], []).append({
            "party": list(universe[1]),
            "total_minor": min(row["total_minor"] for row in pool),
        })
    suppressed_totals = defaultdict(dict)
    for row in candidates:
        if row["id"] in suppressed:
            party = tuple(row["party"])
            totals = suppressed_totals[row["currency"]]
            totals[party] = min(totals.get(party, row["total_minor"]),
                                row["total_minor"])
    result = {
        "picks": list(picks.values()),
        "frontier": [row["id"] for row in frontier],
        "suppressed": dict(sorted(suppressed.items())),
        "suppressed_by": dict(sorted(suppressed_by.items())),
        "suppressed_count": len(suppressed),
        "provisional": sorted(provisional),
        "provisional_reasons": dict(sorted(provisional_reasons.items())),
        "excluded": excluded,
        "savings": {row["id"]: savings.get(row["id"]) for row in rows},
        "no_anchor_baseline": sorted(key for key, value in savings.items()
                                     if value is None),
        "best_totals": best_totals,
        "suppressed_best_totals": {
            currency: [{"party": list(party), "total_minor": total}
                       for party, total in sorted(totals.items())]
            for currency, totals in sorted(suppressed_totals.items())
        },
        "seating_risk": [row["id"] for row in frontier
                         if row["fit"] == "layout-capable"],
        "all_ids": [row["id"] for row in rows],
        "ages_seconds": {row["id"]: max(0, now - row["observed_at"])
                         for row in rows},
    }
    if name == "current":
        unrefreshed = [row["id"] for row in rows
                       if _exclusion(row, now, "compare_until", 86400) is None
                       and row["id"] in excluded]
        result["unrefreshed"] = unrefreshed
        result["lowest_total_scope"] = ("current_quotes_only" if unrefreshed
                                        else "complete_comparison_set")
    else:
        result["lowest_total_scope"] = "as_observed_only"
    return result


def order(rows: Iterable[Dict[str, Any]], now: int) -> Dict[str, Any]:
    """Rank immutable normalized rows independently at both quote horizons.

    Inputs are controller-validated rows in a single market. Expiry boundaries
    are exclusive; explicit invalidation states end both horizons immediately.
    Every ID remains in ``all_ids`` and the caller retains the original facts.
    """
    ordered = sorted(rows, key=lambda row: row["id"])
    flexible = any(row["offset"] != 0 for row in ordered)
    return {name: _horizon(ordered, now, name, flexible) for name in _CLOCKS}
