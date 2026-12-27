from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flights.ledger import Ledger, LedgerError
from flights.storage import RETENTION_SECONDS, Storage
from test_storage import IsolatedProtection


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="flights-ledger-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "state"
        self.protection = IsolatedProtection()
        self.now = 2_000_000_000
        self.sequence = 0
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.addCleanup(lambda: self.store.close())
        self.ledger = Ledger(self.store, clock=lambda: self.now)

    def execute(self, operation, payload=None, run_id="run", revision=1, request_id=None):
        self.sequence += 1
        return self.ledger.execute(operation, request_id or "request-" + str(self.sequence), run_id, revision, payload if payload is not None else {})

    @staticmethod
    def identity(variant="base", **changes):
        value = dict(source="manual-fixture", market="AA-BB", date_pair=["2027-04-10", "2027-04-20"], journey_shape="round_trip", party=["traveler-ref"], cabin="business", query_variant=variant)
        value.update(changes)
        return value

    def plan_payload(self, tasks=None, **changes):
        value = dict(request={"origin": "AA", "destination": "BB"}, policy_revision="policy-1", tasks=tasks if tasks is not None else [self.identity()])
        value.update(changes)
        return value

    def plan(self, tasks=None, **kwargs):
        return self.execute("plan", self.plan_payload(tasks), **kwargs)

    @staticmethod
    def offer(key="fare-a", amount=10000, **changes):
        value = dict(offer_key=key, seller="Synthetic Air", currency="USD", total_minor=amount)
        value.update(changes)
        return value

    def observation_payload(self, task, offers=None, children=None, outcome="ok"):
        payload = dict(task_id=task["task_id"], lease_id=task["lease_id"], observation_revision=1, observation=dict(outcome=outcome, offers=offers if offers is not None else [self.offer()]))
        if children is not None:
            payload["children"] = children
        return payload

    def observe(self, task, offers=None, children=None, outcome="ok", **kwargs):
        return self.execute("observe", self.observation_payload(task, offers, children, outcome), **kwargs)

    def ready(self, offers=None):
        self.plan()
        task = self.execute("next")["tasks"][0]
        self.observe(task, offers)
        return self.execute("compare")

    @staticmethod
    def selection(snapshot, row=0):
        offer = snapshot["rows"][row]
        return dict(snapshot_id=snapshot["snapshot_id"], offer_id=offer["offer_id"], offer_revision=offer["offer_revision"])

    def restart(self):
        self.store.close()
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.ledger = Ledger(self.store, clock=lambda: self.now)

    def test_plan_and_request_replay_keep_stable_task_ids(self):
        tasks = [self.identity("b"), self.identity("a"), self.identity("a")]
        payload = self.plan_payload(tasks)
        initial = self.execute("plan", payload, request_id="same-plan")
        self.assertEqual(initial["task_count"], 2)
        self.assertEqual(initial, self.execute("plan", payload, request_id="same-plan"))
        self.assertEqual(initial, self.execute("plan", payload))
        self.restart()
        self.assertEqual(initial, self.execute("plan", payload, request_id="same-plan"))
        leased = self.execute("next", {"limit": 2})["tasks"]
        self.assertEqual([task["task_id"] for task in leased], initial["task_ids"])
        self.assertEqual([task["identity"]["query_variant"] for task in leased], ["a", "b"])

    def test_task_identity_retains_every_adr_dimension(self):
        base = self.identity()
        variants = [base]
        for changes in [dict(source="other-fixture"), dict(market="AA-CC"), dict(date_pair=["2027-04-11", "2027-04-20"]), dict(journey_shape="interrupted"), dict(party=["other-ref"]), dict(cabin="first"), dict(query_variant="other")]:
            variants.append(self.identity(**changes))
        planned = self.plan(variants)
        self.assertEqual(planned["task_count"], 8)
        new = self.plan(variants, revision=2)
        self.assertTrue(set(planned["task_ids"]).isdisjoint(new["task_ids"]))

    def test_party_order_is_not_a_distinct_search(self):
        planned = self.plan([self.identity(party=["ref-b", "ref-a"]), self.identity(party=["ref-a", "ref-b"])])
        self.assertEqual(planned["task_count"], 1)

    def test_reclaimed_lease_preserves_task_but_rejects_interrupted_reader(self):
        self.plan()
        first = self.execute("next", {"lease_seconds": 5}, request_id="lease-read")
        self.assertEqual(self.execute("next")["tasks"], [])
        self.now += 5
        self.restart()
        second = self.execute("next")["tasks"][0]
        self.assertEqual(first["tasks"][0]["task_id"], second["task_id"])
        self.assertNotEqual(first["tasks"][0]["lease_id"], second["lease_id"])
        with self.assertRaisesRegex(LedgerError, "lease is stale"):
            self.observe(first["tasks"][0])
        self.observe(second)
        self.assertEqual(self.execute("compare")["coverage"]["completed"], 1)
        self.assertEqual(self.execute("next", {"lease_seconds": 5}, request_id="lease-read"), first)

    def test_completion_is_atomic_and_repeated_completions_are_harmless(self):
        original = self.plan()
        task = self.execute("next")["tasks"][0]
        payload = self.observation_payload(task, children=[self.identity("child"), self.identity("child")])
        result = self.execute("observe", payload, request_id="completed-read")
        self.assertEqual(result, self.execute("observe", payload, request_id="completed-read"))
        self.assertEqual(result, self.execute("observe", payload))
        self.restart()
        self.assertEqual(result, self.execute("observe", payload))
        snapshot = self.execute("compare")
        self.assertEqual(snapshot["coverage"], dict(total=2, completed=1, pending=1, unresolved=1, conditional=0, suppressed=0))
        self.assertEqual(snapshot["total"], 1)
        self.assertEqual(self.execute("next")["tasks"][0]["task_id"], result["child_task_ids"][0])
        self.assertEqual(original, self.plan())

    def test_failure_after_enqueuing_rolls_back_observation_and_children(self):
        self.plan()
        task = self.execute("next")["tasks"][0]
        original = self.ledger._enqueue

        def interrupted(*args):
            original(*args)
            raise LedgerError("synthetic interrupted transaction")

        with patch.object(self.ledger, "_enqueue", side_effect=interrupted):
            with self.assertRaises(LedgerError):
                self.observe(task, children=[self.identity("child")], request_id="retryable")
        snapshot = self.execute("compare")
        self.assertEqual(snapshot["total"], 0)
        self.assertEqual(snapshot["coverage"]["total"], 1)
        self.assertEqual(snapshot["coverage"]["completed"], 0)
        self.observe(task, children=[self.identity("child")], request_id="retryable")
        self.assertEqual(self.execute("compare")["coverage"]["total"], 2)

    def test_changed_observation_or_request_id_is_refused_without_overwrite(self):
        self.plan()
        task = self.execute("next")["tasks"][0]
        self.observe(task, request_id="one-observation")
        changed = self.observation_payload(task, [self.offer(amount=1)])
        with self.assertRaisesRegex(LedgerError, "identifier already used"):
            self.execute("observe", changed, request_id="one-observation")
        with self.assertRaisesRegex(LedgerError, "revision is immutable"):
            self.execute("observe", changed)
        self.assertEqual(self.execute("compare")["rows"][0]["total_minor"], 10000)

    def test_new_plan_refuses_old_leases_and_snapshot_selections(self):
        snapshot = self.ready()
        selected = self.execute("select", self.selection(snapshot), request_id="choice")
        self.assertTrue(selected["research_only"])
        self.assertEqual(selected["authority"], "none")
        self.plan(revision=2)
        for operation, payload, revision, request_id in [("select", self.selection(snapshot), 1, "choice"), ("next", {}, 1, None), ("select", self.selection(snapshot), 2, None)]:
            with self.subTest(operation=operation, revision=revision):
                with self.assertRaises(LedgerError):
                    self.execute(operation, payload, revision=revision, request_id=request_id)
        with self.assertRaisesRegex(LedgerError, "immutable"):
            self.execute("plan", self.plan_payload(request={"origin": "CC"}), revision=2)

    def test_different_completion_order_and_restart_preserve_sorted_comparison(self):
        self.plan([self.identity("a"), self.identity("b"), self.identity("c")])
        tasks = self.execute("next", {"limit": 3})["tasks"]
        for index in (2, 0, 1):
            self.observe(tasks[index], [self.offer("fare-" + str(index), [300, 100, 200][index])])
        first = self.execute("compare")
        self.assertEqual([row["total_minor"] for row in first["rows"]], [100, 200, 300])
        self.now += 30
        self.restart()
        self.assertEqual(first, self.execute("compare"))
        self.assertEqual(first["snapshot_id"], self.execute("compare", {"snapshot_id": first["snapshot_id"]})["snapshot_id"])

    def test_snapshot_pagination_is_stable_and_bound_to_its_snapshot(self):
        snapshot = self.ready([self.offer("fare-" + str(i), i) for i in range(5)])
        first = self.execute("compare", {"limit": 2})
        second = self.execute("compare", {"snapshot_id": first["snapshot_id"], "cursor": first["next_cursor"], "limit": 2})
        third = self.execute("compare", {"cursor": second["next_cursor"], "limit": 2})
        all_rows = first["rows"] + second["rows"] + third["rows"]
        self.assertEqual(all_rows, snapshot["rows"])
        self.assertIsNone(third["next_cursor"])
        with self.assertRaisesRegex(LedgerError, "cursor"):
            self.execute("compare", {"snapshot_id": "unrelated-snapshot", "cursor": first["next_cursor"]})
        self.plan(run_id="other-run")
        with self.assertRaisesRegex(LedgerError, "cursor"):
            self.execute("compare", {"cursor": first["next_cursor"]}, run_id="other-run")

    def test_material_evidence_invalidates_selection_and_old_continuation(self):
        self.plan([self.identity("a"), self.identity("b")])
        tasks = self.execute("next", {"limit": 2})["tasks"]
        self.observe(tasks[0], [self.offer("a", 100), self.offer("b", 200)])
        snapshot = self.execute("compare", {"limit": 1})
        choice = self.selection(snapshot)
        self.execute("select", choice, request_id="choice")
        self.observe(tasks[1], [self.offer("new", 50)])
        for operation, payload, request_id in [("select", choice, "choice"), ("compare", {"cursor": snapshot["next_cursor"]}, None)]:
            with self.assertRaisesRegex(LedgerError, "snapshot is stale"):
                self.execute(operation, payload, request_id=request_id)
        refreshed = self.execute("compare")
        self.assertEqual(refreshed["rows"][0]["offer_key"], "new")
        self.assertNotEqual(snapshot["snapshot_id"], refreshed["snapshot_id"])

    def test_expired_offer_requires_refresh_and_cannot_be_selected(self):
        snapshot = self.ready([self.offer(expires_at=self.now + 10)])
        choice = self.selection(snapshot)
        self.execute("select", choice, request_id="choice")
        self.now += 10
        with self.assertRaisesRegex(LedgerError, "snapshot is stale"):
            self.execute("select", choice, request_id="choice")
        refreshed = self.execute("compare")
        self.assertTrue(refreshed["rows"][0]["expired"])
        with self.assertRaisesRegex(LedgerError, "not selectable"):
            self.execute("select", self.selection(refreshed))

    def test_suppressed_rows_are_counted_but_not_paged_or_selectable(self):
        snapshot = self.ready([self.offer("hidden", 1, suppressed=True), self.offer("conditional", 2, conditional=True), self.offer("visible", 3)])
        self.assertEqual(snapshot["hidden_count"], 1)
        self.assertEqual(snapshot["total"], 2)
        self.assertEqual(snapshot["coverage"]["conditional"], 1)
        self.assertEqual(snapshot["coverage"]["suppressed"], 1)
        self.assertEqual([row["offer_key"] for row in snapshot["rows"]], ["visible", "conditional"])

    def test_unlike_currencies_stay_separate_and_no_fare_is_synthesized(self):
        snapshot = self.ready([self.offer("dollar", 10), self.offer("euro", 20, currency="EUR")])
        self.assertEqual([(row["currency"], row["total_minor"]) for row in snapshot["rows"]], [("EUR", 20), ("USD", 10)])
        self.assertNotIn("total_minor", snapshot)

    def test_zero_offer_result_and_missing_source_are_distinguished(self):
        self.plan([self.identity("a"), self.identity("b")])
        tasks = self.execute("next", {"limit": 2})["tasks"]
        self.observe(tasks[0], [], outcome="ok")
        self.observe(tasks[1], [], outcome="blocked")
        snapshot = self.execute("compare")
        self.assertEqual(snapshot["rows"], [])
        self.assertEqual(snapshot["coverage"]["completed"], 2)
        self.assertEqual(snapshot["coverage"]["unresolved"], 1)
        self.assertIsNone(snapshot["next_cursor"])

    def test_cancel_is_idempotent_and_revokes_outstanding_read_leases(self):
        self.plan()
        task = self.execute("next")["tasks"][0]
        result = self.execute("cancel", request_id="cancel")
        self.assertEqual(result, self.execute("cancel", request_id="cancel"))
        self.assertEqual(result, self.execute("cancel"))
        with self.assertRaisesRegex(LedgerError, "cancelled"):
            self.observe(task)
        with self.assertRaisesRegex(LedgerError, "cancelled"):
            self.execute("next")

    def test_run_expiry_refuses_even_replayed_work(self):
        self.execute("plan", self.plan_payload(expires_in=2), request_id="expiring")
        lease = self.execute("next", {"lease_seconds": 300})["tasks"][0]
        self.assertEqual(lease["lease_expires_at"], self.now + 2)
        self.now += 2
        with self.assertRaisesRegex(LedgerError, "expired"):
            self.execute("plan", self.plan_payload(expires_in=2), request_id="expiring")
        with self.assertRaisesRegex(LedgerError, "expired"):
            self.observe(lease)
        self.assertEqual(self.execute("cancel")["status"], "cancelled")

    def test_storage_deletion_and_retention_cascade_all_ledger_artifacts(self):
        snapshot = self.ready([self.offer("a", 1), self.offer("b", 2)])
        self.execute("compare", {"limit": 1})
        self.execute("select", self.selection(snapshot))
        self.store.purge_run("run")
        tables = [row[0] for row in self.store.connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'ledger_%' AND name!='ledger_meta'")]
        for table in tables:
            self.assertEqual(self.store.connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0, table)
        self.plan()
        self.now += RETENTION_SECONDS
        self.restart()
        with self.assertRaisesRegex(LedgerError, "unknown run"):
            self.execute("compare")

    def test_invalid_payloads_are_safe_and_do_not_consume_request_ids(self):
        invalid = [self.plan_payload(policy_revision=""), self.plan_payload(tasks=[self.identity(date_pair=["2027-02-30"])]), self.plan_payload(tasks=[self.identity(party=["same", "same"])]), self.plan_payload(tasks=[dict(self.identity(), action="purchase")]), self.plan_payload(request={"secret": float("nan")}), self.plan_payload(tasks=[self.identity(date_pair=["2027-04-20", "2027-04-10"])])]
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(LedgerError) as refusal:
                    self.execute("plan", payload, request_id="not-consumed")
                self.assertNotIn("secret", str(refusal.exception))
                self.assertNotIn("purchase", str(refusal.exception))
        self.plan(request_id="not-consumed")
        for operation in ("prepare", "watch", "approve", ["next"]):
            with self.assertRaises(LedgerError):
                self.ledger.execute(operation, "unknown", "run", 1, {})
        for revision in (0, True, "1", 2**80):
            with self.assertRaises(LedgerError):
                self.ledger.execute("next", "invalid-revision", "run", revision, {})

    def test_unknown_units_duplicate_offers_and_claimed_authority_are_refused(self):
        self.plan()
        task = self.execute("next")["tasks"][0]
        invalid_offers = [[self.offer(currency="usd")], [self.offer(total_minor=1.5)], [self.offer(), self.offer()], [dict(self.offer(), approved=True)]]
        for offers in invalid_offers:
            with self.assertRaises(LedgerError):
                self.observe(task, offers)
        valid = self.observation_payload(task)
        valid["approved"] = True
        with self.assertRaises(LedgerError):
            self.execute("observe", valid)
        self.observe(task)

    def test_locked_storage_and_newer_ledger_schemas_fail_closed(self):
        self.plan()
        self.protection.locked = True
        with self.assertRaisesRegex(LedgerError, "safely"):
            self.execute("next")
        self.protection.locked = False
        with self.store.transaction() as db:
            db.execute("UPDATE ledger_meta SET version=2")
        with self.assertRaisesRegex(LedgerError, "unsupported ledger schema"):
            Ledger(self.store, clock=lambda: self.now)


if __name__ == "__main__":
    unittest.main()
