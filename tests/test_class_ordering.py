"""Synthetic D12 comparisons; no live observations or identifying data."""

from copy import deepcopy
import unittest

from flights.class_ordering import order


NOW = 100000


def row(identity, **changes):
    value = dict(
        id=identity, revision=1, state="eligible", reasons=[],
        design_id="design-" + identity, plan_id="plan-" + identity,
        observed_at=NOW - 100, current_until=NOW + 800,
        compare_until=NOW + 86300, total_minor=100000, currency="GBP",
        dates=["2027-06-01", "2027-06-08"], offset=0, nights=7,
        party=["adult", "child"], restrictions="flex", ticket_shape="round_trip",
        overnight=[False, False], cabins=["business", "business"], stops=[1, 1],
        fit="fit-verified", adult_access="verified", family=True,
        product=0, processes=2, bag_steps=0, buffer_minutes=45,
        rest_minutes=0, recovery="protected", elapsed_minutes=1600,
        preferred_region=False, fallback=[False, False], primary_closed=[True, True],
        boundaries={"outbound": ["protected"], "return": ["protected"]},
        payment_basis="cash", payments=[dict(ticket="ticket-" + identity,
            payment="cash", currency="GBP", program=None)],
        cash_totals=[dict(unit="GBP", total=100000, complete=True,
                         known_subtotal=100000, tickets=["ticket-" + identity])],
        points_totals=[], comfort_reasons=[], seat_summary=[],
        path=[], segments=[], tickets=[], transfers=[])
    value.update(changes)
    if "total_minor" in changes and "cash_totals" not in changes and value["payment_basis"] == "cash":
        value["cash_totals"][0].update(total=value["total_minor"],
                                      known_subtotal=value["total_minor"])
    return value


def award(identity, points=60000, cash=7500, program="synthetic_miles", **changes):
    return row(identity, payment_basis="award", total_minor=None,
               payments=[dict(ticket="ticket-" + identity, payment="award",
                              currency="GBP", program=program)],
               cash_totals=[dict(unit="GBP", total=cash, complete=True,
                                known_subtotal=cash, tickets=["ticket-" + identity])],
               points_totals=[dict(unit=program, total=points, complete=True,
                                  known_subtotal=points, tickets=["ticket-" + identity])],
               **changes)


def labels(horizon, label):
    return [pick["id"] for pick in horizon["picks"] if label in pick["labels"]]


class ClassOrderingTests(unittest.TestCase):
    def test_empty_and_replay_preserve_input_and_original_horizon_keys(self):
        self.assertEqual(order([], NOW)["current"]["picks"], [])
        rows = [row("z"), row("a")]
        original = deepcopy(rows)
        result = order(rows, NOW)
        self.assertEqual(result, order(reversed(rows), NOW))
        self.assertEqual(rows, original)
        self.assertEqual(set(result), {"current", "as_observed"})
        self.assertEqual(result["current"]["all_ids"], ["a", "z"])
        self.assertEqual(set(result["current"]), {
            "picks", "frontier", "suppressed", "suppressed_by", "suppressed_count",
            "provisional", "provisional_reasons", "excluded", "savings",
            "no_anchor_baseline", "best_totals", "suppressed_best_totals",
            "seating_risk", "all_ids", "ages_seconds", "unrefreshed", "lowest_total_scope"})

    def test_unpriced_invalid_unapproved_and_unknown_clocks_never_win(self):
        rows = [row("valid"), row("lead", state="lead"),
                row("conditional", state="conditional"), row("rejected", state="rejected"),
                row("expired", state="expired"), row("approval", fit="needs-acceptance"),
                row("unpriced", total_minor=None), row("no-observation", observed_at=0),
                row("no-deadline", current_until=0, compare_until=0),
                row("future", observed_at=NOW + 1),
                row("unsafe", adult_access="inaccessible")]
        for horizon in order(rows, NOW).values():
            self.assertEqual(horizon["frontier"], ["valid"])
            self.assertEqual(set(horizon["all_ids"]), {item["id"] for item in rows})
            self.assertEqual(len(horizon["excluded"]), len(rows) - 1)

    def test_two_clocks_use_identical_pipeline_and_do_not_claim_stale_cheapest(self):
        rows = [row("old", observed_at=NOW - 1000, current_until=NOW - 100,
                    total_minor=50000), row("fresh", total_minor=80000)]
        result = order(rows, NOW)
        self.assertEqual(result["current"]["frontier"], ["fresh"])
        self.assertEqual(result["current"]["unrefreshed"], ["old"])
        self.assertEqual(result["current"]["lowest_total_scope"], "current_quotes_only")
        self.assertEqual(result["as_observed"]["frontier"], ["old"])
        self.assertEqual(result["as_observed"]["suppressed"], {"fresh": "pareto_dominated"})
        self.assertEqual(result["as_observed"]["ages_seconds"]["old"], 1000)
        for age, current, observed in [(899, True, True), (900, False, True),
                                       (86399, False, True), (86400, False, False)]:
            with self.subTest(age=age):
                horizons = order([row("quote", observed_at=NOW - age,
                                       current_until=NOW + 900000,
                                       compare_until=NOW + 900000)], NOW)
                self.assertEqual(bool(horizons["current"]["picks"]), current)
                self.assertEqual(bool(horizons["as_observed"]["picks"]), observed)
        for horizon in order([row("ended", current_until=NOW, compare_until=NOW)], NOW).values():
            self.assertEqual(horizon["excluded"], {"ended": "quote_expired"})

    def test_classes_ignore_plan_design_and_ticket_ids_but_not_directions(self):
        rows = [row("better", total_minor=50000), row("worse", total_minor=80000)]
        for horizon in order(rows, NOW).values():
            self.assertEqual(horizon["frontier"], ["better"])
            self.assertEqual(horizon["suppressed_by"], {"worse": ["better"]})
        variants = [
            dict(boundaries={"outbound": ["same_day_independent"], "return": ["protected"]}),
            dict(boundaries={"outbound": ["protected"], "return": ["same_day_independent"]}),
            dict(boundaries={"outbound": ["overnight_protected"], "return": ["protected"]}),
            dict(cabins=["international_first", "business"]),
            dict(cabins=["business", "international_first"]),
            dict(ticket_shape="directional"), dict(nights=6), dict(party=["adult"]),
            dict(dates=["2027-06-02", "2027-06-09"])]
        rows = [row("base", total_minor=1)] + [row("variant-%d" % i, **changes)
                                                         for i, changes in enumerate(variants)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {item["id"] for item in rows})
        self.assertEqual(set(labels(horizon, "comfort")), {item["id"] for item in rows})

    def test_ordered_boundary_and_payment_vectors_are_never_sorted_together(self):
        boundaries = {"outbound": ["same_day_independent", "overnight_protected"], "return": []}
        reverse = {"outbound": list(reversed(boundaries["outbound"])), "return": []}
        payment = [dict(ticket="one", payment="cash", currency="GBP", program=None),
                   dict(ticket="two", payment="award", currency="GBP", program="synthetic_miles")]
        def mixed(identity, vector, payments):
            return row(identity, payment_basis="mixed", total_minor=None, boundaries=vector,
                payments=payments, points_totals=[dict(unit="synthetic_miles", total=1000,
                    complete=True, known_subtotal=1000, tickets=["two"])])
        rows = [mixed("original", boundaries, payment), mixed("reversed-boundary", reverse, payment),
                mixed("reversed-payment", boundaries, list(reversed(payment)))]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(labels(horizon, "lowest_total")), {item["id"] for item in rows})
        self.assertEqual(horizon["suppressed"], {})

    def test_asymmetric_stop_vectors_and_mixed_overnight_flags_stay_visible(self):
        rows = [row("outbound-direct", stops=[0, 1]),
                row("return-direct", stops=[1, 0]),
                row("both-stops", stops=[1, 1], total_minor=1),
                row("independent-night", overnight=[True, False],
                    boundaries={"outbound": ["same_day_independent", "overnight_protected"],
                                "return": ["protected"]}),
                row("protected-night", overnight=[True, False],
                    boundaries={"outbound": ["protected", "overnight_protected"],
                                "return": ["protected"]})]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["suppressed"], {"both-stops": "stop_dominated"})
        self.assertEqual(set(horizon["frontier"]), {
            "outbound-direct", "return-direct", "independent-night", "protected-night"})
        self.assertIn("independent-night", labels(horizon, "family_comfort"))
        self.assertIn("protected-night", labels(horizon, "comfort"))

    def test_family_lead_spans_cabins_without_hiding_first_or_rest(self):
        rows = [row("business-pairs", product=1, total_minor=200000),
                row("locked-first", cabins=["international_first"] * 2,
                    fit="layout-capable", adult_access="unknown", total_minor=10000,
                    elapsed_minutes=800),
                row("rest-first", cabins=["international_first"] * 2,
                    boundaries={"outbound": ["overnight_protected"], "return": ["protected"]},
                    overnight=[True, False], bag_steps=1, rest_minutes=480,
                    total_minor=300000, elapsed_minutes=2400)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(labels(horizon, "family_comfort"), ["business-pairs"])
        self.assertEqual(horizon["picks"][0]["id"], "business-pairs")
        self.assertEqual(horizon["frontier"][0], "business-pairs")
        self.assertEqual(set(labels(horizon, "comfort")), {item["id"] for item in rows})
        self.assertIn("locked-first", horizon["seating_risk"])

    def test_verified_fit_leads_over_locked_maps_in_other_payment_classes(self):
        rows = [row('verified-pairs',total_minor=150000),
                award('locked-award',fit='layout-capable',adult_access='unknown'),
                row('locked-first',currency='EUR',total_minor=1,fit='layout-capable',adult_access='unknown',
                    cabins=['international_first']*2, payments=[dict(payment='cash',ticket='e',currency='EUR')],
                    cash_totals=[dict(unit='EUR',total=1,complete=True,known_subtotal=1,tickets=['e'])])]
        for horizon in order(rows,NOW).values():
            self.assertEqual(labels(horizon,'family_comfort'),['verified-pairs'])
            self.assertEqual(horizon['picks'][0]['id'],'verified-pairs')
            self.assertEqual(len(labels(horizon,'comfort')),3)
        self.assertFalse(labels(order(rows[1:],NOW)['current'],'family_comfort'))

    def test_family_stress_precedes_premium_speed_and_cash(self):
        cases = [("fit", dict(fit="layout-capable")),
                 ("access", dict(adult_access="unknown")),
                 ("moves", dict(stops=[2, 1])),
                 ("bags", dict(bag_steps=1)),
                 ("margin", dict(buffer_minutes=10)),
                 ("rest", dict(rest_minutes=None)),
                 ("recovery", dict(recovery="unknown"))]
        for reason, changes in cases:
            with self.subTest(reason=reason):
                good = row("family-fit", product=1, total_minor=200000)
                worse = row("premium-fast-cheap", product=0, elapsed_minutes=800,
                            total_minor=1, **changes)
                horizon = order([good, worse], NOW)["current"]
                self.assertEqual(labels(horizon, "family_comfort"), ["family-fit"])
                self.assertEqual(labels(horizon, "comfort"), ["family-fit"])
                if reason in ("fit", "access"):
                    self.assertEqual(labels(horizon, "lowest_total"), ["family-fit"])
                    self.assertEqual(labels(horizon, "fastest"), ["family-fit"])

    def test_better_rest_survives_stop_dominance_and_pareto(self):
        rows = [row("fewer-moves", stops=[0, 0]),
                row("useful-rest", rest_minutes=480, total_minor=150000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {"fewer-moves", "useful-rest"})
        self.assertEqual(horizon["suppressed"], {})

    def test_independent_and_payment_families_cannot_hold_or_suppress_protected(self):
        rows = [row("protected-fallback", fallback=[True, False], total_minor=300000),
                row("independent", boundaries={"outbound": ["same_day_independent"],
                    "return": ["same_day_independent"]}, total_minor=1,
                    elapsed_minutes=800, recovery="independent"),
                award("award-primary", points=1, cash=1)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {item["id"] for item in rows})
        self.assertEqual(set(labels(horizon, "family_comfort")), {item["id"] for item in rows})
        self.assertEqual(horizon["suppressed"], {})

    def test_fallback_and_unverified_rules_apply_in_each_exact_class(self):
        rows = [row("primary", total_minor=200000),
                row("fallback", fallback=[True, False], total_minor=10000)]
        self.assertEqual(order(rows, NOW)["current"]["suppressed"], {"fallback": "fallback_held"})
        rows[0]["adult_access"] = "unknown"
        self.assertNotIn("fallback", order(rows, NOW)["current"]["suppressed"])
        rows[0].update(state="conditional")
        self.assertEqual(order(rows, NOW)["current"]["provisional"], ["fallback"])
        rows[0].update(state="eligible", observed_at=NOW - 1000, current_until=NOW - 100)
        result = order(rows, NOW)
        self.assertEqual(result["current"]["provisional"], ["fallback"])
        rows[0]["adult_access"] = "verified"
        self.assertEqual(order(rows, NOW)["as_observed"]["suppressed"], {"fallback": "fallback_held"})

    def test_awards_use_pareto_native_vectors_without_single_conflicting_cheapest(self):
        rows = [award("less-points", points=40000, cash=15000),
                award("less-cash", points=60000, cash=5000),
                award("inferior", points=70000, cash=16000)]
        for horizon in order(rows, NOW).values():
            self.assertEqual(set(horizon["frontier"]), {"less-points", "less-cash"})
            self.assertEqual(horizon["suppressed"], {"inferior": "pareto_dominated"})
            self.assertEqual(labels(horizon, "lowest_total"), [])
            self.assertEqual(horizon["best_totals"], {})
            self.assertTrue(all(value is None for value in horizon["savings"].values()))
        horizon = order(rows + [award("least", points=30000, cash=1000)], NOW)["current"]
        self.assertEqual(labels(horizon, "lowest_total"), ["least"])

    def test_currencies_and_programs_never_take_one_anothers_picks(self):
        sterling = row("sterling", total_minor=500000)
        euro = row("euro", currency="EUR", total_minor=1,
                   payments=[dict(ticket="e", payment="cash", currency="EUR", program=None)],
                   cash_totals=[dict(unit="EUR", total=1, complete=True, known_subtotal=1, tickets=["e"])])
        rows = [sterling, euro, award("program-a"), award("program-b", program="other_miles")]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(labels(horizon, "lowest_total")), {item["id"] for item in rows})
        self.assertEqual(horizon["suppressed"], {})

    def test_multicurrency_cash_conflicts_have_no_scalar_total_or_cheapest(self):
        def multi(identity, gbp, eur):
            return row(identity, total_minor=None, currency="", payments=[
                dict(ticket="one", payment="cash", currency="GBP", program=None),
                dict(ticket="two", payment="cash", currency="EUR", program=None)],
                cash_totals=[dict(unit=unit, total=amount, complete=True,
                                 known_subtotal=amount, tickets=[ticket])
                             for unit, amount, ticket in [("GBP", gbp, "one"), ("EUR", eur, "two")]])
        rows = [multi("sterling-less", 100, 200), multi("euro-less", 200, 100)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {item["id"] for item in rows})
        self.assertEqual(labels(horizon, "lowest_total"), [])
        self.assertEqual(horizon["best_totals"], {})

    def test_incomplete_award_cash_or_program_totals_are_not_prices(self):
        rows = [award("complete"), award("missing-tax"), award("missing-points"),
                award("wrong-unit"), award("missing-currency")]
        rows[1]["cash_totals"][0].update(complete=False, total=None)
        rows[2]["points_totals"] = []
        rows[3]["points_totals"][0]["unit"] = "other_program"
        rows[4]["cash_totals"] = []
        for horizon in order(rows, NOW).values():
            self.assertEqual(horizon["frontier"], ["complete"])
            self.assertEqual(set(horizon["excluded"]), {item["id"] for item in rows[1:]})

    def test_cash_shift_savings_require_equivalent_payment_protection_fit_and_stay(self):
        rows = [row("anchor", total_minor=120000),
                row("shift", total_minor=90000, offset=1,
                    dates=["2027-06-02", "2027-06-09"]),
                row("independent-shift", total_minor=1000, offset=1,
                    boundaries={"outbound": ["same_day_independent"], "return": ["protected"]}),
                row("shorter-stay", total_minor=1000, offset=1, nights=6),
                award("award-shift", offset=1)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["savings"]["shift"], 30000)
        for identity in ("independent-shift", "shorter-stay", "award-shift"):
            self.assertIsNone(horizon["savings"][identity])
        self.assertIn("shift", labels(horizon, "class_lowest"))

    def test_solo_keeps_premium_comfort_without_family_lead(self):
        rows = [row("business", family=False),
                row("first", family=False, cabins=["international_first"] * 2,
                    fit="layout-capable", adult_access="unknown")]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(labels(horizon, "family_comfort"), [])
        self.assertEqual(set(labels(horizon, "comfort")), {"business", "first"})

    def test_unknown_duration_is_not_a_fastest_claim(self):
        horizon = order([row("untimed", elapsed_minutes=None)], NOW)["current"]
        self.assertEqual(labels(horizon, "fastest"), [])
        self.assertEqual(labels(horizon, "family_comfort"), ["untimed"])

    def test_all_picks_precede_other_frontier_rows_in_stable_order(self):
        rows = [row("slow-comfort", product=0, elapsed_minutes=2000, total_minor=300000),
                row("fast", product=1, elapsed_minutes=1000, total_minor=200000),
                row("cheap", product=2, elapsed_minutes=1500, total_minor=100000),
                row("tradeoff", product=1, elapsed_minutes=1700, total_minor=250000,
                    buffer_minutes=90)]
        horizon = order(rows, NOW)["current"]
        picks = [pick["id"] for pick in horizon["picks"]]
        self.assertEqual(horizon["frontier"][:len(picks)], picks)
        self.assertEqual(len(picks), len(set(picks)))
        self.assertEqual(order(rows, NOW), order(list(reversed(rows)), NOW))


if __name__ == "__main__":
    unittest.main()
