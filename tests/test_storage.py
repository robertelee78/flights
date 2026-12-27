import contextlib
import io
import json
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from flights.storage import MIGRATIONS, RETENTION_SECONDS, SCHEMA_VERSION, Storage, StorageError, main
from flights.storage_protection import MacOSProtection


class IsolatedProtection:
    """Test-only facility: no OS commands, Keychain access or real secrets."""
    def __init__(self):
        self.locked = False
        self.keys = set()
        self.snapshots = {}
        self.fail_seal = False
        self.fail_unseal = False
        self.seal_calls = 0

    def verify(self, root):
        if self.locked:
            raise StorageError("synthetic volume locked")

    def seal(self, source, image, service):
        self.seal_calls += 1
        self.keys.add(service)
        if self.fail_seal:
            raise StorageError("synthetic disk full")
        self.snapshots[service] = {name: (source / name).read_bytes() for name in ("database.sqlite3", "private.sqlite3")}
        image.write_bytes(b"synthetic opaque recovery image")
        image.chmod(0o600)

    def unseal(self, image, destination, service):
        if self.fail_unseal:
            raise StorageError("synthetic recovery locked")
        for name, content in self.snapshots[service].items():
            (destination / name).write_bytes(content)
            (destination / name).chmod(0o600)

    def forget(self, service):
        self.keys.discard(service)
        self.snapshots.pop(service, None)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flights-storage-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "state"
        self.protection = IsolatedProtection()
        self.now = 2_000_000_000

    def store(self):
        return Storage(self.root, protection=self.protection, clock=lambda: self.now)

    def old_database(self):
        self.root.mkdir(mode=0o700)
        for filename in ("database.sqlite3", "private.sqlite3"):
            path = self.root / filename
            path.touch(mode=0o600)
        db = sqlite3.connect(self.root / "database.sqlite3", isolation_level=None)
        db.execute("ATTACH DATABASE ? AS private", (str(self.root / "private.sqlite3"),))
        db.execute("BEGIN")
        MIGRATIONS[1](db)
        db.execute("PRAGMA main.user_version=1")
        db.execute("PRAGMA private.user_version=1")
        db.execute("INSERT INTO storage_runs VALUES ('old-run', ?, 1, NULL, NULL)", (self.now,))
        db.execute("INSERT INTO private.profiles VALUES ('person', ?)", (json.dumps({"name": "Synthetic Secret"}),))
        db.execute("COMMIT")
        db.close()

    def test_restart_separates_private_fields_and_exports_only_counts(self):
        with self.store() as store:
            store.create_run("run")
            store.put_record("quote", "run", "quote", {"amount": 100, "identity": "Synthetic Secret"})
            store.put_profile("person", {"name": "Synthetic Secret", "birth_date": "2000-01-01"})
            store.put_policy("policy-1", {"minimum_cabin": "business"})
            self.assertNotIn("profiles", [row[0] for row in store.connection.execute("SELECT name FROM main.sqlite_master")])
            self.assertNotIn("Synthetic Secret", json.dumps(store.export()))
        with self.store() as store:
            self.assertEqual(store.get_profile("person")["name"], "Synthetic Secret")
            self.assertEqual(store.get_policy("policy-1"), {"minimum_cabin": "business"})
            self.assertEqual(store.export()["records"], 1)
        self.assertEqual(self.protection.seal_calls, 0)
        for name in ("database.sqlite3", "private.sqlite3", "storage.lock"):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600)

    def test_volume_refusal_never_creates_state_and_rechecks_mutations(self):
        self.protection.locked = True
        with self.assertRaises(StorageError):
            self.store()
        self.assertFalse(self.root.exists())
        self.protection.locked = False
        with self.store() as store:
            self.protection.locked = True
            with self.assertRaises(StorageError):
                store.put_profile("person", {"name": "not retained"})
            self.protection.locked = False
            self.assertIsNone(store.get_profile("person"))

    def test_exclusive_lock_prevents_second_writer_and_releases_on_close(self):
        with self.store():
            with self.assertRaisesRegex(StorageError, "locked"):
                self.store()
        with self.store() as store:
            self.assertEqual(store.export()["runs"], 0)

    def test_newer_schema_is_unchanged(self):
        with self.store() as store:
            store.put_profile("person", {"name": "Synthetic Secret"})
            store.connection.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
        before = {name: (self.root / name).read_bytes() for name in ("database.sqlite3", "private.sqlite3")}
        with self.assertRaisesRegex(StorageError, "newer"):
            self.store()
        self.assertEqual(before, {name: (self.root / name).read_bytes() for name in before})
        self.assertEqual(self.protection.seal_calls, 0)

    def test_newer_schema_cannot_be_downgraded_by_pending_recovery(self):
        self.old_database()
        self.protection.fail_unseal = True
        with patch.dict(MIGRATIONS, {2: lambda db: db.execute("SELECT missing_column")}):
            with self.assertRaises(StorageError):
                self.store()
        db = sqlite3.connect(self.root / "database.sqlite3")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
        db.close()
        self.protection.fail_unseal = False
        with self.assertRaisesRegex(StorageError, "newer"):
            self.store()
        self.assertTrue((self.root / "recovery.dmg").exists())
        db = sqlite3.connect(self.root / "database.sqlite3")
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION + 1)
        db.close()

    def test_migration_preserves_private_and_public_state_and_removes_recovery(self):
        self.old_database()
        with self.store() as store:
            self.assertEqual(store.get_profile("person"), {"name": "Synthetic Secret"})
            store.put_record("new-record", "old-run", "quote", {"amount": 1})
            self.assertEqual(store.connection.execute("PRAGMA user_version").fetchone()[0], 2)
        self.assertEqual(self.protection.seal_calls, 1)
        self.assertFalse(self.protection.keys)
        self.assertFalse((self.root / "recovery.dmg").exists())
        self.assertFalse((self.root / "recovery.key").exists())

    def test_failed_migration_restores_both_databases_and_retries_on_restart(self):
        self.old_database()
        def fail(db):
            db.execute("DELETE FROM private.profiles")
            db.execute("DELETE FROM storage_runs")
            raise sqlite3.OperationalError("synthetic disk full")
        with patch.dict(MIGRATIONS, {2: fail}):
            with self.assertRaisesRegex(StorageError, "previous schema retained"):
                self.store()
        db = sqlite3.connect(self.root / "database.sqlite3")
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT id FROM storage_runs").fetchall(), [("old-run",)])
        db.close()
        with self.store() as store:
            self.assertEqual(store.get_profile("person")["name"], "Synthetic Secret")
            self.assertEqual(store.export()["runs"], 1)

    def test_restart_restores_committed_partial_state_from_retained_recovery(self):
        self.old_database()
        # Simulate interruption after SQLite commit but before migration recovery
        # cleanup: the retained image remains authoritative for this open.
        import hashlib
        service = "flights.recovery." + hashlib.sha256(bytes(self.root)).hexdigest()
        with tempfile.TemporaryDirectory(dir=self.base) as directory:
            snapshot = Path(directory)
            for name in ("database.sqlite3", "private.sqlite3"):
                (snapshot / name).write_bytes((self.root / name).read_bytes())
            self.protection.seal(snapshot, self.root / "recovery.dmg", service)
        (self.root / "recovery.key").touch(mode=0o600)
        for name, statement in (("database.sqlite3", "DELETE FROM storage_runs"), ("private.sqlite3", "DELETE FROM profiles")):
            db = sqlite3.connect(self.root / name)
            db.execute(statement)
            db.commit()
            db.close()
        with self.store() as store:
            self.assertEqual(store.get_profile("person"), {"name": "Synthetic Secret"})
            self.assertEqual(store.export()["runs"], 1)
        self.assertFalse((self.root / "recovery.dmg").exists())

    def test_newer_schema_in_wal_is_not_recovered_or_downgraded(self):
        with self.store():
            pass
        # Keep an independent SQLite connection open to retain its committed WAL.
        db = sqlite3.connect(self.root / "database.sqlite3")
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
            db.commit()
            with self.assertRaisesRegex(StorageError, "newer"):
                self.store()
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION + 1)
        finally:
            db.close()

    def test_recovery_creation_failure_does_not_begin_migration(self):
        self.old_database()
        self.protection.fail_seal = True
        with self.assertRaises(StorageError):
            self.store()
        db = sqlite3.connect(self.root / "database.sqlite3")
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT id FROM storage_runs").fetchone(), ("old-run",))
        db.close()
        self.assertFalse(self.protection.keys)
        self.protection.fail_seal = False
        with self.store() as store:
            self.assertEqual(store.export()["profiles"], 1)

    def test_unavailable_recovery_retains_copy_until_restart_can_restore(self):
        self.old_database()
        self.protection.fail_unseal = True
        def fail(db):
            raise sqlite3.OperationalError("synthetic failure")
        with patch.dict(MIGRATIONS, {2: fail}):
            with self.assertRaises(StorageError):
                self.store()
        self.assertTrue((self.root / "recovery.dmg").exists())
        self.assertTrue(self.protection.keys)
        self.protection.fail_unseal = False
        with self.store() as store:
            self.assertEqual(store.get_profile("person")["name"], "Synthetic Secret")
        self.assertFalse(self.protection.keys)

    def test_open_expires_unpinned_searches_and_old_watches_with_cascades(self):
        with self.store() as store:
            store.create_run("search")
            store.create_run("pinned", pinned=True)
            store.create_run("watch", watch_id="watch-1", watch_expires_at=self.now)
            store.create_run("active-watch", watch_id="watch-2")
            store.put_policy("approved", {"minimum": "business"})
            for run in ("search", "pinned", "watch", "active-watch"):
                store.put_record(run + "-record", run, "observation", {"amount": 1})
                with store.transaction() as db:
                    db.execute("INSERT INTO storage_jobs VALUES (?,?,?,?)", (run + "-job", run, "notification", "{}"))
        self.now += RETENTION_SECONDS
        with self.store() as store:
            self.assertEqual(store.connection.execute("SELECT id FROM storage_runs ORDER BY id").fetchall(), [("active-watch",), ("pinned",)])
            self.assertEqual(store.connection.execute("SELECT run_id FROM storage_jobs ORDER BY run_id").fetchall(), [("active-watch",), ("pinned",)])
            self.assertEqual(store.export()["records"], 2)
            self.assertIsNotNone(store.get_policy("approved"))
            store.delete_watch("watch-2")
            self.assertEqual(store.export()["runs"], 1)

    def test_purge_run_removes_dependent_ledger_data_but_keeps_shared_policy(self):
        with self.store() as store:
            with store.transaction() as db:
                db.execute("CREATE TABLE derived (id TEXT PRIMARY KEY, run_id TEXT REFERENCES storage_runs(id) ON DELETE CASCADE, payload TEXT)")
            for run in ("remove", "keep"):
                store.create_run(run)
                store.put_record(run, run, "quote", {"private_test_marker": run})
                with store.transaction() as db:
                    db.execute("INSERT INTO derived VALUES (?,?,?)", (run, run, "SyntheticPrivateMarker" if run == "remove" else "retained"))
                    db.execute("INSERT INTO storage_jobs VALUES (?,?,?,?)", (run, run, "notification", "{}"))
            store.put_policy("shared", {"minimum": "business"})
            self.assertEqual(store.purge_run("remove"), 1)
            self.assertEqual(store.connection.execute("SELECT id FROM derived").fetchall(), [("keep",)])
            self.assertEqual(store.connection.execute("SELECT id FROM storage_jobs").fetchall(), [("keep",)])
            self.assertIsNotNone(store.get_policy("shared"))
        self.assertNotIn(b"SyntheticPrivateMarker", (self.root / "database.sqlite3").read_bytes())
        with self.store() as store:
            self.assertEqual(store.export()["records"], 1)

    def test_full_purge_and_profile_forget_remove_persisted_private_data(self):
        with self.store() as store:
            store.put_profile("person", {"name": "SyntheticPrivateMarker"})
            store.forget_profile("person")
            self.assertIsNone(store.get_profile("person"))
            self.assertNotIn(b"SyntheticPrivateMarker", (self.root / "private.sqlite3").read_bytes())
            store.put_profile("person", {"name": "new synthetic"})
            store.create_run("run")
            store.put_policy("policy", {})
            store.purge()
            self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["storage.lock"])
        with self.store() as store:
            self.assertEqual(store.export(), {"schema_version": 2, "runs": 0, "records": 0, "policies": 0, "profiles": 0})

    def test_export_is_private_local_copy_never_overwrites_and_is_not_recalled(self):
        output = self.base / "operator-export.json"
        with self.store() as store:
            store.put_profile("person", {"name": "Synthetic Secret"})
            store.export_local(output)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            data = json.loads(output.read_text())
            self.assertEqual(json.loads(data["tables"]["private.profiles"][0]["fields"])["name"], "Synthetic Secret")
            with self.assertRaises(FileExistsError):
                store.export_local(output)
            store.purge()
        self.assertTrue(output.exists())

    def test_insecure_and_cloud_or_git_paths_and_symlinks_are_refused(self):
        self.root.mkdir(mode=0o755)
        with self.assertRaises(StorageError):
            self.store()
        self.root.chmod(0o700)
        (self.root / "database.sqlite3").symlink_to(self.base / "outside")
        with self.assertRaises(StorageError):
            self.store()
        for dirname in ("Dropbox", "checkout"):
            parent = self.base / dirname
            parent.mkdir()
            if dirname == "checkout":
                (parent / ".git").touch()
            with self.assertRaises(StorageError):
                Storage(parent / "state", protection=self.protection)
            self.assertFalse((parent / "state").exists())

    def test_cli_profile_diagnostics_and_export_do_not_echo_identity(self):
        real_storage = Storage
        def isolated_storage(root):
            return real_storage(root, protection=self.protection, clock=lambda: self.now)
        stdout = io.StringIO()
        with patch("flights.storage.Storage", side_effect=isolated_storage), patch("sys.stdin", io.StringIO(json.dumps({"action": "correct", "profile_id": "person", "fields": {"name": "Synthetic Secret"}}))), contextlib.redirect_stdout(stdout):
            self.assertEqual(main(["--root", str(self.root), "profile"]), 0)
        self.assertNotIn("Synthetic Secret", stdout.getvalue())
        with self.store() as store:
            self.assertEqual(store.get_profile("person"), {"name": "Synthetic Secret"})
        stdout = io.StringIO()
        with patch("flights.storage.Storage", side_effect=isolated_storage), patch("sys.stdin", io.StringIO('{"action":"unknown","profile_id":"Synthetic Secret"}')), contextlib.redirect_stdout(stdout):
            self.assertEqual(main(["--root", str(self.root), "profile"]), 1)
        self.assertNotIn("Synthetic Secret", stdout.getvalue())
        self.assertEqual(json.loads(stdout.getvalue())["status"], "blocked")


class MacOSProtectionTests(unittest.TestCase):
    def test_volume_verification_resolves_device_and_rejects_unencrypted_or_locked(self):
        protection = MacOSProtection()
        with tempfile.TemporaryDirectory() as name, patch("flights.storage_protection.sys.platform", "darwin"):
            for info, accepted in (({"FileVault": True, "MountPoint": "/"}, True), ({"FileVault": False, "MountPoint": "/"}, False), ({"Encrypted": True, "Locked": True, "MountPoint": "/"}, False), ({"MountPoint": "/"}, False)):
                calls = [subprocess.CompletedProcess([], 0, b"Filesystem 512-blocks Used Available Capacity Mounted on\n/dev/disk9s1 1 0 1 0% /\n"), subprocess.CompletedProcess([], 0, plistlib.dumps(info))]
                with patch.object(protection, "_run", side_effect=calls) as run:
                    if accepted:
                        protection.verify(Path(name))
                        self.assertEqual(run.call_args.args[0][-1], "/dev/disk9s1")
                    else:
                        with self.assertRaises(StorageError):
                            protection.verify(Path(name))

    def test_os_failure_is_sanitized_and_password_is_not_in_argv(self):
        protection = MacOSProtection()
        with patch("flights.storage_protection.subprocess.run", return_value=subprocess.CompletedProcess([], 1, b"Synthetic Secret", b"Synthetic Secret")):
            with self.assertRaises(StorageError) as caught:
                protection._run(["/usr/bin/security"])
            self.assertNotIn("Synthetic Secret", str(caught.exception))
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "snapshot"
            source.mkdir()
            image = Path(directory) / "recovery.dmg"
            def facility(args, *, input=None, missing_ok=False):
                if args[0] == "/usr/bin/hdiutil":
                    image.touch(mode=0o600)
                return subprocess.CompletedProcess(args, 0, b"")
            with patch.object(protection, "_run", side_effect=facility) as run, patch.object(protection, "_password", return_value=b"synthetic-password"), patch("flights.storage_protection.secrets.token_hex", return_value="synthetic-password"):
                protection.seal(source, image, "flights.recovery.synthetic")
                for call in run.call_args_list:
                    self.assertNotIn("synthetic-password", " ".join(call.args[0]))
                self.assertTrue(any(b"synthetic-password" in call.kwargs.get("input", b"") for call in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
