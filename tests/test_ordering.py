"""Synthetic, deterministic coverage of the two recommendation pipelines."""

import copy
import unittest
from datetime import date, timedelta

from flights.ordering import order


NOW = 100000


def row(identity, **changes):
    value = {
        "id": identity, "revision": 1, "state": "eligible", "reasons": [],
        "observed_at": NOW - 100, "current_until": NOW + 800,
        "compare_until": NOW + 86300, "total_minor": 100000,
        "currency": "GBP", "dates": ["2027-06-01", "2027-06-08"],
        "offset": 0, "nights": 7, "party": ["adult", "child"],
        "restrictions": "fare-flex", "ticket_shape": "round_trip",
        "overnight": [False, False], "cabins": ["business", "business"],
        "stops": [1, 1], "fit": "fit-verified", "product": 0,
        "processes": 2, "buffer_minutes": 45, "elapsed_minutes": 1600,
        "preferred_region": False, "fallback": [False, False],
        "primary_closed": [True, True], "path": [], "segments": [],
        "tickets": [], "transfers": [],
    }
    value.update(changes)
    return value


def labelled(horizon, label):
    return [pick["id"] for pick in horizon["picks"] if label in pick["labels"]]


class OrderingTests(unittest.TestCase):
    def test_empty_results_have_no_winners(self):
        result = order([], NOW)
        for horizon in result.values():
            self.assertEqual(horizon["picks"], [])
            self.assertEqual(horizon["frontier"], [])
            self.assertEqual(horizon["all_ids"], [])

    def test_mixed_ledger_is_retained_without_mutation_or_unresolved_winners(self):
        rows = [row("valid"), row("lead", state="lead", total_minor=None),
                row("conditional", state="conditional", reasons=["terminal_unknown"]),
                row("rejected", state="rejected"), row("expired", state="expired"),
                row("approval", fit="needs-acceptance"),
                row("unknown-price", total_minor=None)]
        original = copy.deepcopy(rows)
        result = order(rows, NOW)
        self.assertEqual(rows, original)
        for horizon in result.values():
            self.assertEqual(horizon["frontier"], ["valid"])
            self.assertEqual(horizon["all_ids"], sorted(r["id"] for r in rows))
            self.assertEqual(set(horizon["excluded"]),
                             {"lead", "conditional", "rejected", "expired",
                              "approval", "unknown-price"})
            self.assertEqual(horizon["savings"]["unknown-price"], None)

    def test_current_and_observed_apply_stop_dominance_independently(self):
        rows = [row("old-nonstop", observed_at=NOW - 1200,
                    current_until=NOW - 300, stops=[0, 0], total_minor=50000),
                row("fresh-connection", total_minor=80000)]
        result = order(rows, NOW)
        self.assertEqual(result["current"]["frontier"], ["fresh-connection"])
        self.assertEqual(result["current"]["unrefreshed"], ["old-nonstop"])
        self.assertEqual(result["current"]["lowest_total_scope"],
                         "current_quotes_only")
        self.assertEqual(result["as_observed"]["frontier"], ["old-nonstop"])
        self.assertEqual(result["as_observed"]["suppressed"],
                         {"fresh-connection": "stop_dominated"})

    def test_horizon_caps_and_seller_deadlines_are_exclusive(self):
        for age, current, observed in [(899, True, True), (900, False, True),
                                        (86399, False, True),
                                        (86400, False, False)]:
            with self.subTest(age=age):
                result = order([row("quote", observed_at=NOW - age,
                                    current_until=NOW + 999999,
                                    compare_until=NOW + 999999)], NOW)
                self.assertEqual(bool(result["current"]["picks"]), current)
                self.assertEqual(bool(result["as_observed"]["picks"]), observed)
        result = order([row("seller-ended", current_until=NOW,
                            compare_until=NOW)], NOW)
        self.assertEqual(result["current"]["excluded"]["seller-ended"],
                         "quote_expired")
        self.assertEqual(result["as_observed"]["excluded"]["seller-ended"],
                         "quote_expired")

    def test_future_evidence_and_explicit_invalidation_end_both_clocks(self):
        rows = [row("future", observed_at=NOW + 1),
                row("failed-refresh", state="expired", reasons=["refresh_failed"])]
        for horizon in order(rows, NOW).values():
            self.assertEqual(horizon["picks"], [])
            self.assertEqual(horizon["excluded"],
                             {"failed-refresh": "expired", "future": "not_yet_observed"})

    def test_long_21_seed_search_preserves_dated_observed_prices(self):
        rows = []
        for shift in range(-10, 11):
            age = (10 - shift) * 120
            outbound = date(2027, 6, 1) + timedelta(days=shift)
            inbound = date(2027, 6, 8) + timedelta(days=shift)
            rows.append(row("shift-%+03d" % shift, offset=shift,
                            dates=[outbound.isoformat(), inbound.isoformat()],
                            observed_at=NOW - age, current_until=NOW - age + 900,
                            compare_until=NOW - age + 86400,
                            total_minor=100000 + shift * 1000))
        result = order(rows, NOW)
        current = result["current"]
        observed = result["as_observed"]
        self.assertEqual(labelled(observed, "lowest_total"), ["shift--10"])
        self.assertEqual(labelled(current, "lowest_total"), ["shift-+03"])
        self.assertEqual(observed["savings"]["shift--10"], 10000)
        self.assertIsNone(current["savings"]["shift-+03"])
        self.assertEqual(observed["ages_seconds"]["shift--10"], 2400)
        self.assertEqual(len(observed["all_ids"]), 21)

    def test_stop_vectors_dominate_per_direction_before_price(self):
        rows = [row("nonstop", stops=[0, 0], total_minor=300000,
                    elapsed_minutes=2000),
                row("outbound-stop", stops=[1, 0], total_minor=10000),
                row("return-stop", stops=[0, 1], total_minor=10000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["frontier"], ["nonstop"])
        self.assertEqual(horizon["suppressed"],
                         {"outbound-stop": "stop_dominated",
                          "return-stop": "stop_dominated"})
        self.assertEqual(horizon["suppressed_count"], 2)
        self.assertEqual(horizon["suppressed_best_totals"],
                         {"GBP": [{"party": ["adult", "child"],
                                   "total_minor": 10000}]})

    def test_incomparable_stop_vectors_survive_even_when_price_differs(self):
        rows = [row("outbound-direct", stops=[0, 1], total_minor=10000,
                    elapsed_minutes=1200),
                row("return-direct", stops=[1, 0], total_minor=20000,
                    elapsed_minutes=1800),
                row("both-stops", stops=[1, 1], total_minor=5000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]),
                         {"outbound-direct", "return-direct"})
        self.assertEqual(horizon["suppressed"], {"both-stops": "stop_dominated"})

    def test_asymmetric_first_classes_have_no_unapproved_direction_preference(self):
        rows = [row("first-outbound", cabins=["international_first", "business"],
                    product=1),
                row("first-return", cabins=["business", "international_first"],
                    product=0)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {"first-outbound", "first-return"})
        self.assertEqual(labelled(horizon, "comfort"), ["first-return"])

    def test_stop_dominance_cannot_cross_dates_cabin_shape_or_overnight(self):
        rows = [row("business-nonstop", stops=[0, 0]),
                row("first-stop", cabins=["international_first"] * 2),
                row("different-date", dates=["2027-06-02", "2027-06-09"]),
                row("overnight", overnight=[True, False]),
                row("directional", ticket_shape="directional"),
                row("short-stay", nights=6)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {r["id"] for r in rows})
        self.assertEqual(labelled(horizon, "comfort"), ["first-stop"])

    def test_last_resort_is_held_before_stop_or_price_dominance(self):
        rows = [row("primary", stops=[1, 1], total_minor=200000),
                row("fallback", fallback=[True, False], stops=[0, 0],
                    total_minor=10000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["frontier"], ["primary"])
        self.assertEqual(horizon["suppressed"], {"fallback": "fallback_held"})
        self.assertEqual(horizon["suppressed_by"]["fallback"], ["primary"])

    def test_only_matching_direction_and_class_can_hold_last_resort(self):
        rows = [row("fallback-return-a", fallback=[False, True]),
                row("fallback-return-b", fallback=[False, True], total_minor=90000,
                    elapsed_minutes=1700),
                row("first-primary", cabins=["international_first"] * 2)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {r["id"] for r in rows})
        self.assertEqual(horizon["suppressed"], {})

    def test_fallback_waits_for_each_relevant_direction_coverage(self):
        rows = [row("outbound-open", fallback=[True, False],
                    primary_closed=[False, True]),
                row("return-closed", fallback=[False, True],
                    primary_closed=[False, True],
                    cabins=["international_first"] * 2)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["provisional"], ["outbound-open"])
        self.assertEqual(horizon["provisional_reasons"],
                         {"outbound-open": "primary_coverage_open"})
        self.assertEqual(horizon["frontier"], ["return-closed"])

    def test_conditional_primary_cannot_firmly_release_or_hold_fallback(self):
        rows = [row("primary", state="conditional", reasons=["terminal_inferred"]),
                row("fallback", fallback=[True, False],
                    primary_closed=[False, True])]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["picks"], [])
        self.assertEqual(horizon["provisional"], ["fallback"])
        self.assertEqual(horizon["suppressed"], {})

    def test_stale_primary_holds_only_as_observed_fallback(self):
        rows = [row("primary", observed_at=NOW - 1000, current_until=NOW - 100),
                row("fallback", fallback=[True, False])]
        result = order(rows, NOW)
        self.assertEqual(result["current"]["frontier"], [])
        self.assertEqual(result["current"]["provisional"], ["fallback"])
        self.assertEqual(result["as_observed"]["suppressed"],
                         {"fallback": "fallback_held"})

    def test_layout_capable_row_cannot_suppress_verified_stop_or_pareto(self):
        rows = [row("verified", total_minor=200000, product=1,
                    elapsed_minutes=2000),
                row("unverified", fit="layout-capable", stops=[0, 0],
                    total_minor=10000, elapsed_minutes=1000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {"verified", "unverified"})
        self.assertEqual(labelled(horizon, "comfort"), ["verified"])
        self.assertEqual(horizon["seating_risk"], ["unverified"])

    def test_layout_capable_primary_cannot_hold_verified_fallback(self):
        rows = [row("layout-primary", fit="layout-capable", product=1),
                row("verified-fallback", fallback=[True, False])]
        horizon = order(rows, NOW)["current"]
        self.assertIn("verified-fallback", horizon["frontier"])
        self.assertNotIn("verified-fallback", horizon["suppressed"])

    def test_pareto_retains_real_tradeoffs_and_suppresses_only_strictly_worse(self):
        rows = [row("comfort", total_minor=150000),
                row("value", total_minor=90000, product=1),
                row("speed", total_minor=160000, elapsed_minutes=1400),
                row("burden", total_minor=160000, processes=1),
                row("buffer", total_minor=160000, buffer_minutes=90),
                row("inferior", total_minor=170000, product=2, processes=3,
                    buffer_minutes=20, elapsed_minutes=2000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]),
                         {"comfort", "value", "speed", "burden", "buffer"})
        self.assertEqual(horizon["suppressed"], {"inferior": "pareto_dominated"})
        self.assertEqual(labelled(horizon, "comfort"), ["burden"])
        self.assertEqual(labelled(horizon, "lowest_total"), ["value"])
        self.assertEqual(labelled(horizon, "fastest"), ["speed"])

    def test_missing_preferences_rank_last_and_unknown_duration_is_not_fastest(self):
        rows = [row("known", product=2, total_minor=150000),
                row("missing", product=None, processes=None, buffer_minutes=None,
                    elapsed_minutes=None, total_minor=90000)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(labelled(horizon, "comfort"), ["known"])
        self.assertEqual(labelled(horizon, "fastest"), ["known"])
        self.assertEqual(labelled(order([rows[1]], NOW)["current"], "fastest"), [])

    def test_picks_are_deduplicated_and_include_flexible_class_minima(self):
        rows = [row("business", offset=1, total_minor=90000),
                row("first", cabins=["international_first"] * 2,
                    total_minor=190000, elapsed_minutes=1800)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["picks"], [
            {"id": "first", "labels": ["comfort", "class_lowest"]},
            {"id": "business", "labels": ["lowest_total", "fastest", "class_lowest"]},
        ])
        single = order([row("only", offset=1)], NOW)["current"]
        self.assertEqual(single["picks"], [{"id": "only", "labels": [
            "comfort", "lowest_total", "fastest", "class_lowest"]}])

    def test_shift_savings_use_cheapest_equivalent_anchor_only(self):
        rows = [row("anchor-expensive", total_minor=150000),
                row("anchor-cheapest", total_minor=120000),
                row("shift", offset=1, total_minor=90000,
                    dates=["2027-06-02", "2027-06-09"]),
                row("wrong-terms", total_minor=10000, restrictions="basic"),
                row("wrong-fit", total_minor=10000, fit="layout-capable"),
                row("wrong-class", total_minor=10000, overnight=[True, False]),
                row("wrong-party", total_minor=10000, party=["adult"]),
                row("wrong-currency", total_minor=10000, currency="EUR"),
                row("no-anchor", offset=2, total_minor=80000,
                    restrictions="refundable", dates=["2027-06-03", "2027-06-10"])]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(horizon["savings"]["shift"], 30000)
        self.assertIsNone(horizon["savings"]["no-anchor"])
        self.assertIn("no-anchor", horizon["no_anchor_baseline"])

    def test_native_currencies_and_parties_are_independent_winner_universes(self):
        rows = [row("gbp", total_minor=200000),
                row("eur", currency="EUR", total_minor=1),
                row("solo", party=["adult"], total_minor=1)]
        horizon = order(rows, NOW)["current"]
        self.assertEqual(set(horizon["frontier"]), {"gbp", "eur", "solo"})
        self.assertEqual(set(labelled(horizon, "lowest_total")),
                         {"gbp", "eur", "solo"})

    def test_preferred_region_then_stable_id_break_only_remaining_ties(self):
        rows = [row("a"), row("z", preferred_region=True),
                row("b", preferred_region=True)]
        result = order(rows, NOW)
        self.assertEqual(labelled(result["current"], "comfort"), ["b"])
        self.assertEqual(result, order(reversed(rows), NOW))
        self.assertEqual(set(result["current"]["frontier"]), {"a", "b", "z"})


if __name__ == "__main__":
    unittest.main()
