"""Pure D12 ordering of immutable, controller-normalized comparison rows.

Ticket IDs identify evidence, not comparison classes. Boundary and payment
vectors retain their order; native cash and program points are never converted.
"""

from collections import defaultdict

from flights.ordering import _CLOCKS, _FITS, _buffer, _cabin, _dominates, _known


_ACCESS = {"verified": 0, "unknown": 1, "inaccessible": 2}
_RECOVERY = {"protected": 0, "independent": 1, "unknown": 2}


def _freeze(value):
    if isinstance(value, dict):
        return tuple((key, _freeze(item)) for key, item in sorted(value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _payment(row):
    # Deliberately omit opaque ticket IDs, but never sort ticket positions.
    return (row["payment_basis"], tuple(row.get("rest_currencies", ())), tuple(
        (item["payment"], item.get("currency") or "", item.get("program") or "")
        for item in row["payments"]))


def _class(row):
    return (_freeze(row["boundaries"]), tuple(row["overnight"]),
            tuple(row["cabins"]), _freeze(row["ticket_shape"]), _payment(row))


def _scope(row):
    return (tuple(row["party"]), tuple(row["dates"]), row["nights"])


def _comparison(row):
    return (_scope(row), _class(row))


def _family_scope(row):
    # Cabin, ticket packaging and a useful night cannot hide safer family fit.
    # Keep protection per direction separate, without treating an overnight
    # protected ticket as an independent transfer (or vice versa).
    protection = tuple((direction, any("independent" in boundary for boundary in vector))
                       for direction, vector in sorted(row["boundaries"].items()))
    return (_scope(row), protection, _payment(row))


def _costs(row):
    """Return a native cost vector, or None for incomplete required totals."""
    basis = row["payment_basis"]
    payments = row["payments"]
    kinds = {item["payment"] for item in payments}
    if (not payments or basis not in ("cash", "mixed", "award") or
            kinds != ({"cash", "award"} if basis == "mixed" else {basis})):
        return None
    if any((item["payment"] == "cash" and not item.get("currency")) or
           (item["payment"] == "award" and not item.get("program"))
           for item in payments):
        return None
    result = []
    for kind, entries, expected in (
            ("cash", row["cash_totals"],
             {item["currency"] for item in payments if item.get("currency")} | set(row.get("rest_currencies", ()))),
            ("points", row["points_totals"],
             {item["program"] for item in payments if item["payment"] == "award"})):
        units = set()
        for item in entries:
            if (item["unit"] in units or item["complete"] is not True or
                    item["total"] is None):
                return None
            units.add(item["unit"])
            result.append((kind, item["unit"], item["total"]))
        if units != expected:
            return None
    if not result:
        return None
    if basis == "cash" and len(row["cash_totals"]) == 1:
        if row["total_minor"] != row["cash_totals"][0]["total"]:
            return None
    return tuple(sorted(result))


def _values(row):
    return tuple(item[2] for item in _costs(row))


def _safe(row):
    return (row["fit"] == "fit-verified" and
            (not row["family"] or row["adult_access"] == "verified"))


def _stress(row):
    return (_FITS[row["fit"]], _ACCESS[row["adult_access"]],
            sum(row["stops"]), _known(row["bag_steps"]),
            _known(row["processes"]), _buffer(row),
            _known(-row["rest_minutes"] if row["rest_minutes"] is not None else None),
            _RECOVERY[row["recovery"]])


def _price_tie(row):
    # A scalar cash tie-break is not a cash/points valuation or a currency mix.
    return row["total_minor"] if row["payment_basis"] == "cash" and row["total_minor"] is not None else 0


def _comfort(row):
    preferences = (_cabin(row), _FITS[row["fit"]], _known(row["product"]),
                   _known(row["processes"]), _buffer(row),
                   _known(row["elapsed_minutes"]), _price_tie(row),
                   not row["preferred_region"], row["id"])
    return ((_stress(row),) + preferences) if row["family"] else preferences


def _family(row):
    return (_stress(row), _cabin(row), _known(row["product"]),
            _known(row["elapsed_minutes"]), _price_tie(row),
            not row["preferred_region"], row["id"])


def _tradeoffs(row):
    values = (*row["stops"], _FITS[row["fit"]], _known(row["product"]),
              _known(row["processes"]), _buffer(row), _known(row["elapsed_minutes"]))
    if row["family"]:
        values += (_ACCESS[row["adult_access"]], _known(row["bag_steps"]),
                   _known(-row["rest_minutes"] if row["rest_minutes"] is not None else None),
                   _RECOVERY[row["recovery"]])
    return values + _values(row)


def _exclusion(row, now, name):
    if row["state"] != "eligible":
        return row["state"]
    if row["fit"] not in _FITS:
        return "fit_unresolved"
    if row["family"] and row["adult_access"] == "inaccessible":
        return "adult_access_inaccessible"
    if _costs(row) is None:
        return "total_unverified"
    if not row["observed_at"]:
        return "observation_unverified"
    if row["observed_at"] > now:
        return "not_yet_observed"
    deadline, lifetime = _CLOCKS[name]
    if now >= min(row[deadline] or 0, row["observed_at"] + lifetime):
        return "quote_expired"
    return None


def _groups(rows, key=_comparison):
    result = defaultdict(list)
    for row in rows:
        result[key(row)].append(row)
    return result


def _least(rows):
    # A cheapest vector must be no worse in *every* native unit than every
    # alternative. Conflicting cash/points or currency costs have no cheapest.
    minima = tuple(min(values) for values in zip(*(_values(row) for row in rows)))
    return [row for row in rows if _values(row) == minima]


def _cash(row):
    return row["payment_basis"] == "cash" and row["total_minor"] is not None


def _savings_key(row):
    return (tuple(row["party"]), row["nights"], _class(row),
            row["fit"], row["adult_access"], row["restrictions"])


def _savings(rows):
    anchors = {}
    for row in rows:
        if _cash(row) and row["offset"] == 0:
            key = _savings_key(row)
            anchors[key] = min(anchors.get(key, row["total_minor"]), row["total_minor"])
    return {row["id"]: (anchors[_savings_key(row)] - row["total_minor"]
                         if _cash(row) and _savings_key(row) in anchors else None)
            for row in rows}


def _best_totals(rows):
    # Keep the old currency -> list of scalar totals shape, but disclose each
    # exact class rather than manufacturing a winner across protection classes.
    result = defaultdict(list)
    for _, group in sorted(_groups([row for row in rows if _cash(row)]).items(), key=lambda item: repr(item[0])):
        first = group[0]
        result[first["currency"]].append({
            "party": list(first["party"]),
            "total_minor": min(row["total_minor"] for row in group),
        })
    return dict(sorted(result.items()))


def _horizon(rows, now, name, flexible):
    excluded, candidates = {}, []
    for row in rows:
        reason = _exclusion(row, now, name)
        if reason is None:
            candidates.append(row)
        else:
            excluded[row["id"]] = reason
    pending_primary = defaultdict(set)
    for row in rows:
        if row["state"] == "conditional" or (row["state"] == "eligible" and row["id"] in excluded):
            for direction, fallback in enumerate(row["fallback"]):
                if not fallback:
                    pending_primary[_comparison(row)].add(direction)
    suppressed, suppressed_by = {}, {}
    provisional, released = [], []
    for key, group in _groups(candidates).items():
        primaries = defaultdict(list)
        for primary in group:
            if _safe(primary):
                for direction, fallback in enumerate(primary["fallback"]):
                    if not fallback:
                        primaries[direction].append(primary["id"])
        for row in group:
            holders = set()
            pending = False
            for direction, fallback in enumerate(row["fallback"]):
                if fallback:
                    holders.update(primaries[direction])
                    pending |= (not row["primary_closed"][direction] or
                                direction in pending_primary[key])
            if holders:
                suppressed[row["id"]] = "fallback_held"
                suppressed_by[row["id"]] = sorted(holders)
            elif pending:
                provisional.append(row["id"])
            else:
                released.append(row)
    stop_survivors = []
    for group in _groups(released).values():
        verified = [row for row in group if _safe(row)]
        for row in group:
            dominators = [other["id"] for other in verified
                          if _dominates(other["stops"], row["stops"])
                          and (not row["family"] or all(a <= b for a, b in
                               zip(_stress(other), _stress(row))))]
            if dominators:
                suppressed[row["id"]] = "stop_dominated"
                suppressed_by[row["id"]] = sorted(dominators)
            else:
                stop_survivors.append(row)
    frontier = []
    for group in _groups(stop_survivors).values():
        verified = [(row, _tradeoffs(row)) for row in group if _safe(row)]
        for row in group:
            tradeoffs = _tradeoffs(row)
            dominators = [other["id"] for other, values in verified
                          if _dominates(values, tradeoffs)]
            if dominators:
                suppressed[row["id"]] = "pareto_dominated"
                suppressed_by[row["id"]] = sorted(dominators)
            else:
                frontier.append(row)
    picks = {}

    def pick(row, label):
        item = picks.setdefault(row["id"], {"id": row["id"], "labels": []})
        if label not in item["labels"]:
            item["labels"].append(label)

    # Keep every payment class's own picks, but never lead with a family
    # arrangement that has not been verified. No cross-currency price key.
    families = _groups((row for row in frontier if row["family"] and _safe(row)), _family_scope)
    leads = [min(group, key=_family) for group in families.values()]
    for lead in sorted(leads, key=lambda r: (_stress(r), _cabin(r), _known(r["product"]),
                                             _known(r["elapsed_minutes"]), r["id"])):
        pick(lead, "family_comfort")
    classes = _groups(frontier)
    for key in sorted(classes, key=repr):
        group = classes[key]
        safe = [row for row in group if _safe(row)]
        pool = safe if group[0]["family"] and safe else group
        pick(min(pool, key=_comfort), "comfort")
        cheapest = _least(pool)
        if cheapest:
            winner = min(cheapest, key=_comfort)
            pick(winner, "lowest_total")
            if flexible:
                pick(winner, "class_lowest")
        timed = [row for row in pool if row["elapsed_minutes"] is not None]
        if timed:
            pick(min(timed, key=lambda row: (row["elapsed_minutes"], _comfort(row))), "fastest")
    # Every pick is visible before other frontier rows, family leads first.
    priority = {identity: i for i, identity in enumerate(picks)}
    frontier.sort(key=lambda row: (priority.get(row["id"], len(priority)),
                                   repr(_comparison(row)), _comfort(row)))
    savings = _savings(candidates)
    result = {
        "picks": list(picks.values()),
        "frontier": [row["id"] for row in frontier],
        "suppressed": dict(sorted(suppressed.items())),
        "suppressed_by": dict(sorted(suppressed_by.items())),
        "suppressed_count": len(suppressed),
        "provisional": sorted(provisional),
        "provisional_reasons": {identity: "primary_coverage_open" for identity in sorted(provisional)},
        "excluded": excluded,
        "savings": {row["id"]: savings.get(row["id"]) for row in rows},
        "no_anchor_baseline": sorted(identity for identity, value in savings.items() if value is None),
        "best_totals": _best_totals(frontier),
        "suppressed_best_totals": _best_totals([row for row in candidates if row["id"] in suppressed]),
        "seating_risk": [row["id"] for row in frontier if not _safe(row)],
        "all_ids": [row["id"] for row in rows],
        "ages_seconds": {row["id"]: max(0, now - row["observed_at"]) for row in rows},
    }
    if name == "current":
        result["unrefreshed"] = [row["id"] for row in rows
                                 if row["id"] in excluded and _exclusion(row, now, "as_observed") is None]
        result["lowest_total_scope"] = ("current_quotes_only" if result["unrefreshed"]
                                         else "complete_comparison_set")
    else:
        result["lowest_total_scope"] = "as_observed_only"
    return result


def order(rows, now):
    """Return the existing ordering horizon shape for normalized D12 rows.

    Both clocks apply the same eligibility, fallback, stop and Pareto rules.
    Each exact class receives comfort, fastest and (when a componentwise least
    native cost exists) lowest_total picks. Family leads span cabin tiers and
    rest alternatives within the same party/date/stay, directional protection
    and ordered payment families. Plan and design IDs do not split comparisons.
    Flexible cash savings require an equivalent anchor; award savings are None.
    Inputs and evidence are never changed and all IDs survive in all_ids.
    """
    ordered = sorted(rows, key=lambda row: row["id"])
    flexible = any(row["offset"] != 0 for row in ordered)
    return {name: _horizon(ordered, now, name, flexible) for name in _CLOCKS}
