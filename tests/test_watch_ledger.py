from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import unittest

from flights.storage import RETENTION_SECONDS, Storage, StorageError
from flights.watch_ledger import DAY, MAX_DELIVERY_ATTEMPTS, WatchLedger, WatchLedgerError
from test_storage import IsolatedProtection


class WatchLedgerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="flights-watch-ledger-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "protected"
        self.now = 2_000_000_000
        self.protection = IsolatedProtection()
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.addCleanup(lambda: self.store.close())
        self.ledger = WatchLedger(self.store)
        self.reads = []
        self.notifications = []
        self.result = {"state": "observed", "reason": "", "observation": {"equipment": "synthetic-layout"}}
        self.delivery_succeeds = True

    def spec(self, **changes):
        value = dict(watch_id="opaque-watch", revision=1, baseline={"total_minor": 10000},
                     scope="unbooked", policy_revision="approved-policy", expires_at=self.now + 20 * DAY,
                     delivery="notification", events=["equipment"],
                     legs=[dict(id="leg-a", departure=self.now + 10 * DAY, arrival=self.now + 10 * DAY + 3600,
                                origin="AAA", destination="BBB", flight="SYN1", date="2033-05-28")],
                     sources=[dict(site="synthetic.invalid", action="equipment", leg="leg-a", access="public",
                                   generation=1, adapter="synthetic-v1")])
        value.update(changes)
        return value

    def read(self, spec, source):
        self.reads.append((deepcopy(spec), deepcopy(source)))
        return deepcopy(self.result)

    def notify(self, event_id):
        self.notifications.append(event_id)
        return self.delivery_succeeds

    def tick(self, **changes):
        return self.ledger.tick(self.read, self.notify, False, **changes)

    def status(self):
        return self.ledger.status("opaque-watch")

    def restart(self):
        self.store.close()
        self.store = Storage(self.root, protection=self.protection, clock=lambda: self.now)
        self.ledger = WatchLedger(self.store)

    def test_enrollment_is_private_durable_idempotent_and_uses_store_clock(self):
        spec = self.spec()
        initial = self.ledger.enroll(spec)
        self.assertEqual(initial, self.ledger.enroll(spec))
        self.assertEqual(initial["sources"][0]["next_at"], self.now)
        self.assertEqual(self.store.export()["runs"], 1)
        self.assertNotIn("baseline", self.store.export())
        self.restart()
        self.assertEqual(initial, self.status())
        self.assertEqual(self.ledger.status()["watches"], [initial])
        changed = deepcopy(spec)
        changed["baseline"]["total_minor"] = 12000
        with self.assertRaises(WatchLedgerError):
            self.ledger.enroll(changed)

    def test_sleep_coalesces_to_one_read_and_preserves_gap_history(self):
        self.ledger.enroll(self.spec())
        self.assertEqual(self.tick()["reads"], 1)
        previous_success = self.now
        self.now += 4 * DAY
        result = self.tick()
        source = result["watches"][0]["sources"][0]
        self.assertEqual(result["reads"], 1)
        self.assertEqual(source["last_success"], self.now)
        self.assertEqual(source["last_gap"], dict(since=previous_success + DAY, until=self.now, reason="missed_check"))
        self.assertIsNone(source["gap_since"])
        self.assertEqual([e["state"] for e in self.status()["events"]], ["active", "recovered"])
        self.assertEqual(self.tick()["reads"], 0)
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(self.status()["sources"][0]["next_at"], self.now + DAY)

    def test_final_72_hours_increase_equipment_not_fare_cadence(self):
        spec = self.spec(events=["equipment", "savings"])
        spec["legs"][0]["departure"] = self.now + 2 * DAY
        spec["legs"][0]["arrival"] = self.now + 2 * DAY + 3600
        fare_source = dict(spec["sources"][0], action="fares")
        spec["sources"].append(fare_source)
        self.ledger.enroll(spec)
        self.tick()
        sources = self.status()["sources"]
        self.assertEqual(sources[0]["next_at"], self.now + 6 * 3600)
        self.assertEqual(sources[1]["next_at"], self.now + DAY)

    def test_locked_idle_hour_does_not_manufacture_a_gap(self):
        self.ledger.enroll(self.spec())
        self.tick()
        self.now += 3600
        self.ledger.tick(self.read,self.notify,True)
        self.assertEqual(self.status()['events'],[])
        self.assertIsNone(self.status()['sources'][0]['gap_since'])
        self.assertEqual(len(self.reads),1)

    def test_locked_tick_marks_gap_without_read_or_notification_then_recovers(self):
        self.ledger.enroll(self.spec())
        self.ledger.tick(self.read, self.notify, True)
        self.assertEqual(self.reads, [])
        self.assertEqual(self.notifications, [])
        source = self.status()["sources"][0]
        self.assertEqual(source["reason"], "machine_locked")
        self.assertIsNone(source["last_success"])
        self.now += 60
        self.tick()
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(self.status()["sources"][0]["last_gap"]["reason"], "machine_locked")

    def test_locked_storage_refuses_before_callbacks(self):
        self.ledger.enroll(self.spec())
        self.protection.locked = True
        with self.assertRaises(StorageError):
            self.tick(force=True)
        self.assertEqual(self.reads, [])
        self.assertEqual(self.notifications, [])
        self.protection.locked = False
        self.assertEqual(self.tick()["reads"], 1)

    def test_nonpublic_sources_are_visible_but_never_dispatched(self):
        spec = self.spec()
        spec["sources"][0]["access"] = "attended"
        spec["sources"].append(dict(spec["sources"][0], action="seats", access="unavailable"))
        self.ledger.enroll(spec)
        self.tick(force=True)
        self.assertEqual(self.reads, [])
        self.assertEqual([s["reason"] for s in self.status()["sources"]], ["attended_only", "unavailable"])
        self.assertEqual([e["kind"] for e in self.status()["events"]], ["coverage", "coverage"])

    def test_pause_resume_force_and_departure_never_bypass_eligibility(self):
        spec = self.spec()
        self.ledger.enroll(spec)
        paused = self.ledger.pause("opaque-watch")
        self.assertEqual(paused["revision"], 2)
        self.assertFalse(paused["manual_recheck"])
        self.assertEqual(self.tick(force=True)["reads"], 0)
        self.assertEqual(self.ledger.resume("opaque-watch")["revision"], 3)
        self.assertEqual(self.tick()["reads"], 1)
        self.assertEqual(self.reads[0][0]["revision"], 3)
        self.assertEqual(self.tick()["reads"], 0)
        self.assertEqual(self.tick(force=True)["reads"], 1)
        self.now = spec["legs"][0]["departure"]
        self.assertEqual(self.tick(force=True)["reads"], 0)
        self.assertEqual(self.status()["state"], "departed")
        with self.assertRaises(WatchLedgerError):
            self.ledger.resume("opaque-watch")

    def test_earlier_expiry_and_last_arrival_both_stop_work(self):
        spec = self.spec(expires_at=self.now + 50)
        self.ledger.enroll(spec)
        self.now += 50
        self.assertEqual(self.tick(force=True)["reads"], 0)
        self.assertEqual(self.status()["state"], "expired")
        with self.assertRaises(WatchLedgerError):
            self.ledger.enroll(self.spec(watch_id="already-expired", expires_at=self.now))

    def test_departed_leg_does_not_block_future_leg(self):
        spec = self.spec()
        spec["legs"].append(dict(spec["legs"][0], id="leg-b", departure=self.now + DAY, arrival=self.now + DAY + 3600))
        spec["sources"].append(dict(spec["sources"][0], leg="leg-b"))
        self.ledger.enroll(spec)
        self.now += 2 * DAY
        self.tick(force=True)
        self.assertEqual([source["leg"] for _, source in self.reads], ["leg-a"])

    def test_blocked_reader_backoff_gap_last_success_and_manual_recheck(self):
        self.ledger.enroll(self.spec())
        self.tick()
        succeeded = self.now
        self.result = {"state": "blocked", "reason": "site_disabled", "observation": {}}
        self.now += DAY
        self.tick()
        source = self.status()["sources"][0]
        self.assertEqual(source["last_success"], succeeded)
        self.assertEqual(source["reason"], "site_disabled")
        self.assertEqual(source["next_at"], self.now + 300)
        self.assertEqual(self.tick()["reads"], 0)
        self.tick(force=True)
        self.assertEqual(self.status()["sources"][0]["next_at"], self.now + 600)
        for _ in range(10):
            self.tick(force=True)
        self.assertEqual(self.status()["sources"][0]["next_at"], self.now + 6 * 3600)
        self.assertEqual(self.status()["event_count"], 1)

    def test_reader_exception_is_generic_and_never_enters_event_details(self):
        self.ledger.enroll(self.spec())
        def fail(spec, source):
            raise RuntimeError("private external error payload")
        result = self.ledger.tick(fail, self.notify, False)
        self.assertEqual(result["watches"][0]["sources"][0]["reason"], "reader_failed")
        self.assertNotIn("private external error payload", str(self.status()))

    def test_default_does_not_claim_domain_events_from_observations(self):
        self.ledger.enroll(self.spec())
        self.result["observation"] = {"cancelled": True, "equipment_changed": True}
        self.tick()
        self.assertEqual(self.status()["events"], [])
        self.assertEqual(self.notifications, [])

    def test_detector_dedup_recovery_recurrence_and_opaque_delivery(self):
        self.ledger.enroll(self.spec())
        state = "active"
        def detector(spec, source, observation, now):
            self.assertEqual(now, self.now)
            return [dict(kind="equipment", state=state, detail={"layout": observation["equipment"]})]
        self.ledger.event_detector = detector
        self.tick()
        first = self.notifications[:]
        self.tick(force=True)
        self.assertEqual(self.notifications, first)
        state = "recovered"
        self.tick(force=True)
        state = "active"
        self.tick(force=True)
        events = self.status()["events"]
        self.assertEqual([(e["state"], e["transition"]) for e in events], [("active", 1), ("recovered", 2), ("active", 3)])
        self.assertEqual(self.notifications, [e["event_id"] for e in events])
        self.assertTrue(all(type(item) is str and len(item) == 32 for item in self.notifications))
        self.assertNotIn("synthetic-layout", str(self.notifications))
        self.restart()
        self.ledger.event_detector = detector
        self.tick(force=True)
        self.assertEqual(self.status()["event_count"], 3)

    def test_independent_sources_deduplicate_same_leg_domain_transition(self):
        spec = self.spec()
        spec["sources"].append(dict(spec["sources"][0], site="independent.synthetic.invalid"))
        self.ledger.enroll(spec)
        self.ledger.event_detector = lambda *args: [dict(kind="equipment", state="active", detail={"layout": "synthetic"})]
        self.tick()
        self.assertEqual(self.status()["event_count"], 1)
        self.assertEqual(len(self.notifications), 1)

    def test_failed_notifications_persist_retry_same_id_and_stop_boundedly(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        self.delivery_succeeds = False
        self.tick()
        event_id = self.notifications[0]
        self.restart()
        self.assertEqual(self.tick()["delivered"], 0)
        self.assertEqual(self.notifications, [event_id])
        for _ in range(MAX_DELIVERY_ATTEMPTS - 1):
            self.now = self.status()["outbox"][0]["next_at"]
            self.tick()
        self.assertEqual(self.notifications, [event_id] * MAX_DELIVERY_ATTEMPTS)
        self.assertEqual(self.status()["outbox"][0]["state"], "failed")
        self.now += DAY
        self.tick()
        self.assertEqual(len(self.notifications), MAX_DELIVERY_ATTEMPTS)
        self.delivery_succeeds = True
        self.assertEqual(self.tick(force=True)["delivered"], 1)
        self.assertEqual(self.notifications[-1], event_id)
        self.assertEqual(self.status()["outbox"][0]["state"], "delivered")

    def test_interrupted_notification_retries_same_identifier_after_restart(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        def interrupted(event_id):
            self.notifications.append(event_id)
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.ledger.tick(self.read, interrupted, False)
        event_id = self.notifications[0]
        self.restart()
        self.now = self.status()["outbox"][0]["next_at"]
        self.assertEqual(self.tick()["delivered"], 1)
        self.assertEqual(self.notifications, [event_id, event_id])
        self.assertEqual(self.status()["outbox"][0]["attempts"], 2)

    def test_notifier_exception_preserves_private_outbox(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        def fail(event_id):
            raise RuntimeError("synthetic OS delivery failure")
        result = self.ledger.tick(self.read, fail, False)
        self.assertEqual(result["delivered"], 0)
        self.assertEqual(self.status()["outbox"][0]["state"], "pending")
        self.now += 300
        self.assertEqual(self.tick()["delivered"], 1)

    def test_pause_revokes_pending_delivery_even_after_resume(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        self.delivery_succeeds = False
        self.tick()
        self.ledger.pause("opaque-watch")
        self.delivery_succeeds = True
        self.now += 300
        self.tick(force=True)
        self.ledger.resume("opaque-watch")
        self.tick()
        self.assertEqual(len(self.notifications), 1)
        self.assertEqual(self.status()["outbox"][0]["state"], "cancelled")

    def test_pause_or_delete_during_read_discards_observation_and_delivery(self):
        for action in ("pause", "delete"):
            with self.subTest(action=action):
                spec = self.spec(watch_id="watch-" + action)
                self.ledger.enroll(spec)
                def revoke(spec, source):
                    getattr(self.ledger, action)(spec["watch_id"])
                    return {"state": "blocked", "reason": "revoked_during_read", "observation": {}}
                result = self.ledger.tick(revoke, self.notify, False, watch_id=spec["watch_id"])
                self.assertEqual(result["delivered"], 0)
                if action == "pause":
                    self.assertEqual(result["watches"][0]["events"], [])
                else:
                    self.assertEqual(result["watches"], [])
        self.assertEqual(self.notifications, [])

    def test_pause_resume_during_read_invalidates_old_revision(self):
        self.ledger.enroll(self.spec())
        def revise(spec, source):
            self.ledger.pause(spec["watch_id"])
            self.ledger.resume(spec["watch_id"])
            return {"state": "blocked", "reason": "obsolete_revision", "observation": {}}
        self.ledger.tick(revise, self.notify, False)
        status = self.status()
        self.assertEqual(status["state"], "active")
        self.assertEqual(status["revision"], 3)
        self.assertEqual(status["events"], [])
        self.assertIsNone(status["sources"][0]["last_success"])
        self.assertEqual(self.notifications, [])

    def test_source_freshness_is_independent_of_other_source_failure(self):
        spec = self.spec()
        spec["sources"].append(dict(spec["sources"][0], site="blocked.synthetic.invalid"))
        self.ledger.enroll(spec)
        def independent(spec, source):
            if source["site"] == "blocked.synthetic.invalid":
                return {"state": "blocked", "reason": "permission_revoked", "observation": {}}
            return self.read(spec, source)
        self.ledger.tick(independent, self.notify, False)
        sources = self.status()["sources"]
        self.assertEqual(sources[0]["last_success"], self.now)
        self.assertIsNone(sources[0]["gap_since"])
        self.assertIsNone(sources[1]["last_success"])
        self.assertEqual(sources[1]["gap_since"], self.now)
        self.assertEqual(sources[1]["reason"], "permission_revoked")

    def test_outbox_rechecks_eligibility_before_every_notification(self):
        spec = self.spec()
        spec["sources"].append(dict(spec["sources"][0], action="schedule"))
        self.ledger.enroll(spec)
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        def pause_after_first(event_id):
            self.notifications.append(event_id)
            self.ledger.pause("opaque-watch")
            return True
        self.ledger.tick(self.read, pause_after_first, False)
        self.assertEqual(len(self.notifications), 1)
        self.assertEqual([o["state"] for o in self.status()["outbox"]], ["cancelled", "cancelled"])

    def test_transition_and_outbox_rollback_together_on_write_failure(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        with self.store.transaction() as db:
            db.execute("CREATE TEMP TRIGGER synthetic_outbox_failure BEFORE INSERT ON watch_outbox BEGIN SELECT RAISE(ABORT,'synthetic disk full'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.tick()
        status = self.status()
        self.assertEqual(status["events"], [])
        self.assertIsNone(status["sources"][0]["gap_since"])
        self.assertEqual(self.notifications, [])
        with self.store.transaction() as db:
            db.execute("DROP TRIGGER synthetic_outbox_failure")
        self.tick(force=True)
        self.assertEqual(self.status()["event_count"], 1)

    def test_delete_cascades_watch_evidence_jobs_events_and_pending_outbox(self):
        self.ledger.enroll(self.spec())
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        self.delivery_succeeds = False
        self.tick()
        self.store.create_run("linked-run", watch_id="opaque-watch")
        self.store.put_record("linked-observation", "linked-run", "evidence", {"safe": "synthetic"})
        self.store.put_record("watch-observation", self.store.connection.execute("SELECT run_id FROM watch_watches").fetchone()[0], "evidence", {})
        self.store.connection.execute("INSERT INTO storage_jobs VALUES ('pending-job','linked-run','watch','{}')")
        self.ledger.enroll(self.spec(watch_id="unrelated-watch"))
        self.ledger.delete("opaque-watch")
        self.assertEqual([w["watch_id"] for w in self.ledger.status()["watches"]], ["unrelated-watch"])
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM watch_events").fetchone()[0], 0)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM watch_outbox").fetchone()[0], 0)
        self.assertEqual(self.store.export()["records"], 0)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM storage_jobs").fetchone()[0], 0)
        with self.assertRaises(WatchLedgerError):
            self.tick(watch_id="opaque-watch", force=True)
        self.assertEqual(len(self.notifications), 1)

    def test_storage_retention_cascades_all_watch_tables(self):
        spec = self.spec(expires_at=self.now + 60)
        self.ledger.enroll(spec)
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        self.delivery_succeeds = False
        self.tick()
        self.now = spec["expires_at"] + RETENTION_SECONDS
        self.restart()
        self.assertEqual(self.ledger.status(), {"watches": []})
        for table in ("watch_watches", "watch_sources", "watch_states", "watch_events", "watch_outbox"):
            self.assertEqual(self.store.connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_local_delivery_keeps_details_in_status_without_notifier(self):
        self.ledger.enroll(self.spec(delivery="local"))
        self.result = {"state": "blocked", "reason": "challenge", "observation": {}}
        self.tick()
        self.assertEqual(self.notifications, [])
        self.assertEqual(self.status()["events"][0]["detail"]["reason"], "challenge")
        self.assertEqual(self.status()["outbox"], [])

    def test_invalid_detector_output_is_a_gap_not_a_domain_claim(self):
        self.ledger.enroll(self.spec())
        self.ledger.event_detector = lambda *args: [{"kind": "cancellation", "state": "active", "detail": {}}]
        self.tick()
        self.assertEqual([event["kind"] for event in self.status()["events"]], ["coverage"])
        self.assertIsNone(self.status()["sources"][0]["last_success"])

    def test_history_status_is_bounded_without_losing_transition_state(self):
        self.ledger.enroll(self.spec(delivery="local"))
        active = True
        self.ledger.event_detector = lambda *args: [dict(kind="equipment", state="active" if active else "recovered", detail={})]
        for _ in range(102):
            self.tick(force=True)
            active = not active
        status = self.status()
        self.assertEqual(status["event_count"], 102)
        self.assertEqual(status["events"][0]["transition"], 3)
        self.assertEqual(status["events"][-1]["transition"], 102)
        self.assertEqual(status["events"][-1]["state"], "recovered")


if __name__ == "__main__":
    unittest.main()
