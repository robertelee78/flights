"""Private local persistence. Run ``python3 -m flights.storage --help``.

Trusted local Python consumers may use ``Storage.connection`` and transaction();
agent-facing exports deliberately contain metadata only, never arbitrary payloads
or traveler fields. A protection backend is injectable for isolated tests only.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import time

from flights.storage_protection import MacOSProtection, StorageError

SCHEMA_VERSION = 2
RETENTION_SECONDS = 30 * 24 * 60 * 60
RETAINED_DATA = "Logical deletion only; browser data, OS snapshots and external backups are not erased."


def _migration_1(db):
    db.execute("CREATE TABLE storage_runs (id TEXT PRIMARY KEY, created_at INTEGER NOT NULL, pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0,1)), watch_id TEXT, watch_expires_at INTEGER)")
    db.execute("CREATE TABLE storage_policies (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE private.profiles (id TEXT PRIMARY KEY, fields TEXT NOT NULL)")


def _migration_2(db):
    db.execute("CREATE TABLE storage_records (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, kind TEXT NOT NULL, payload TEXT NOT NULL)")
    db.execute("CREATE TABLE storage_jobs (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES storage_runs(id) ON DELETE CASCADE, kind TEXT NOT NULL, payload TEXT NOT NULL)")


MIGRATIONS = {1: _migration_1, 2: _migration_2}


def _private_file(path):
    if path.is_symlink():
        raise StorageError("symlinked storage is not permitted")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise StorageError("storage files must be owner-only regular files")


def _create_file(path):
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        _private_file(path)
    else:
        os.close(fd)


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Storage:
    """One exclusive local writer; open expires evidence before returning.

    Paths are outside Git/cloud folders on verified encrypted macOS storage.
    SQL consumers must use ON DELETE CASCADE references to storage_runs(id) for
    all run-owned data. Never pass connection/get_profile results to an agent.
    """

    def __init__(self, root=None, *, protection=None, clock=None):
        self.root = Path(root or Path.home() / "Library/Application Support/flights").absolute()
        self.protection = protection if protection is not None else MacOSProtection()
        self.clock = clock if clock is not None else time.time
        self.connection = None
        self._lock = None
        self._purged = False
        self._service = "flights.recovery." + hashlib.sha256(os.fsencode(self.root)).hexdigest()
        try:
            self._open()
        except (StorageError, sqlite3.Error, OSError) as exc:
            self.close()
            if isinstance(exc, StorageError):
                raise
            raise StorageError("private storage could not be opened safely") from None
        except BaseException:
            self.close()
            raise

    def _open(self):
        if self.root.resolve() != self.root:
            raise StorageError("symlinked storage paths are not permitted")
        for ancestor in (self.root, *self.root.parents):
            if (ancestor / ".git").exists() or ancestor.name.lower() in {"cloudstorage", "mobile documents", "dropbox", "onedrive", "icloud drive"} or ancestor.name.lower().startswith(("onedrive-", "dropbox (")):
                raise StorageError("storage must be outside Git and cloud-sync directories")
        self.protection.verify(self.root)
        # Never create an unprotected directory before verifying its volume.
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise StorageError("storage directory must be owner-only")
        lock = self.root / "storage.lock"
        _create_file(lock)
        self._lock = os.open(lock, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StorageError("private storage is locked by another operator") from None
        for name in ("database.sqlite3", "private.sqlite3", "recovery.dmg", "recovery.pending.dmg", "recovery.key"):
            path = self.root / name
            if path.exists() or path.is_symlink():
                _private_file(path)
        for database in ("database.sqlite3", "private.sqlite3"):
            path = self.root / database
            if path.exists():
                # Inspect the SQLite header before recovery. An older engine
                # must not restore an old copy over a newer committed schema.
                with path.open("rb") as stream:
                    header = stream.read(64)
                if header.startswith(b"SQLite format 3\x00") and len(header) == 64 and int.from_bytes(header[60:64], "big") > SCHEMA_VERSION:
                    raise StorageError("database schema is newer than this engine")
            for suffix in ("-wal", "-shm", "-journal"):
                path = self.root / (database + suffix)
                if path.exists() or path.is_symlink():
                    _private_file(path)
        for path in self._superjournals():
            _private_file(path)
        for database in ("database.sqlite3", "private.sqlite3"):
            wal = self.root / (database + "-wal")
            if wal.exists() and wal.stat().st_size:
                # A committed WAL can contain a newer page-one schema version
                # than the database header. A read-only SQLite probe sees it.
                probe = sqlite3.connect((self.root / database).as_uri() + "?mode=ro", uri=True, timeout=0)
                try:
                    if probe.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                        raise StorageError("database schema is newer than this engine")
                finally:
                    probe.close()
        self._recover()
        for name in ("database.sqlite3", "private.sqlite3"):
            _create_file(self.root / name)
        self.connection = sqlite3.connect(self.root / "database.sqlite3", isolation_level=None, timeout=0)
        db = self.connection
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise StorageError("database schema is newer than this engine")
        db.execute("ATTACH DATABASE ? AS private", (str(self.root / "private.sqlite3"),))
        private_version = db.execute("PRAGMA private.user_version").fetchone()[0]
        if private_version != version:
            raise StorageError("private and normalized schemas disagree")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        for schema in ("main", "private"):
            db.execute(f"PRAGMA {schema}.wal_checkpoint(TRUNCATE)")
            # DELETE journal permits atomic transactions across attached databases;
            # WAL does not. Both journals remain on the verified encrypted volume.
            db.execute(f"PRAGMA {schema}.journal_mode=DELETE")
            db.execute(f"PRAGMA {schema}.secure_delete=ON")
            db.execute(f"PRAGMA {schema}.synchronous=FULL")
        self._migrate(version)
        self.expire()

    def _superjournals(self):
        for database in ("database.sqlite3", "private.sqlite3"):
            yield from self.root.glob(database + "-mj*")

    def _cleanup_scratch(self):
        for path in self.root.iterdir():
            if path.name.startswith((".snapshot-", ".restore-", ".mount-")):
                if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid() or os.path.ismount(path):
                    raise StorageError("recovery scratch requires local operator inspection")
                shutil.rmtree(path)

    def _forget_recovery(self):
        for name in ("recovery.dmg", "recovery.pending.dmg"):
            (self.root / name).unlink(missing_ok=True)
        _sync_directory(self.root)
        if (self.root / "recovery.key").exists():
            self.protection.forget(self._service)
            (self.root / "recovery.key").unlink()
        self._cleanup_scratch()
        _sync_directory(self.root)

    def _recover(self):
        image = self.root / "recovery.dmg"
        if image.exists():
            if not (self.root / "recovery.key").exists():
                raise StorageError("recovery key marker is missing")
            with tempfile.TemporaryDirectory(prefix=".restore-", dir=self.root) as name:
                stage = Path(name)
                self.protection.unseal(image, stage, self._service)
                for filename in ("database.sqlite3", "private.sqlite3"):
                    path = stage / filename
                    _private_file(path)
                    check = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                    try:
                        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise StorageError("recovery copy failed integrity verification")
                        if check.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                            raise StorageError("recovery schema is newer than this engine")
                    finally:
                        check.close()
                # Keep the recovery image until both replacements are durable:
                # an interruption repeats restoration rather than mixing schemas.
                for filename in ("database.sqlite3", "private.sqlite3"):
                    for suffix in ("-wal", "-shm", "-journal"):
                        (self.root / (filename + suffix)).unlink(missing_ok=True)
                    path = stage / filename
                    with path.open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.replace(path, self.root / filename)
                for path in self._superjournals():
                    path.unlink()
                _sync_directory(self.root)
        if image.exists() or (self.root / "recovery.key").exists() or (self.root / "recovery.pending.dmg").exists():
            self._forget_recovery()
        else:
            self._cleanup_scratch()

    def _migrate(self, version):
        if version == SCHEMA_VERSION:
            return
        db = self.connection
        has_data = version != 0 or any(
            db.execute(f"SELECT 1 FROM {schema}.sqlite_master LIMIT 1").fetchone()
            for schema in ("main", "private")
        )
        if has_data:
            try:
                with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=self.root) as name:
                    stage = Path(name)
                    for schema, filename in (("main", "database.sqlite3"), ("private", "private.sqlite3")):
                        _create_file(stage / filename)
                        backup = sqlite3.connect(stage / filename)
                        try:
                            db.backup(backup, name=schema)
                        finally:
                            backup.close()
                    _create_file(self.root / "recovery.key")
                    _sync_directory(self.root)
                    self.protection.seal(stage, self.root / "recovery.pending.dmg", self._service)
                    with (self.root / "recovery.pending.dmg").open("rb") as stream:
                        os.fsync(stream.fileno())
                    os.replace(self.root / "recovery.pending.dmg", self.root / "recovery.dmg")
                    _sync_directory(self.root)
            except BaseException:
                # No migration began: original data is authoritative. Keep any
                # recovery image/key if cleanup itself is unavailable.
                self._forget_recovery()
                raise
        try:
            with self.transaction():
                for number in range(version + 1, SCHEMA_VERSION + 1):
                    MIGRATIONS[number](db)
                    db.execute(f"PRAGMA main.user_version={number}")
                    db.execute(f"PRAGMA private.user_version={number}")
        except BaseException:
            if has_data:
                db.close()
                self.connection = None
                self._recover()
            raise StorageError("migration failed; previous schema retained") from None
        if has_data:
            self._forget_recovery()

    @contextmanager
    def transaction(self):
        if self.connection is None or self._purged:
            raise StorageError("storage is closed")
        self.protection.verify(self.root)
        db = self.connection
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def create_run(self, run_id, *, pinned=False, watch_id=None, watch_expires_at=None):
        if not isinstance(run_id, str) or not run_id or type(pinned) is not bool:
            raise StorageError("invalid run metadata")
        with self.transaction() as db:
            db.execute("INSERT INTO storage_runs VALUES (?,?,?,?,?)", (run_id, int(self.clock()), int(pinned), watch_id, watch_expires_at))

    def put_record(self, record_id, run_id, kind, payload):
        with self.transaction() as db:
            db.execute("INSERT INTO storage_records VALUES (?,?,?,?)", (record_id, run_id, kind, json.dumps(payload, allow_nan=False)))

    def put_policy(self, policy_id, payload):
        # Policy revisions are immutable; removal must be explicit.
        with self.transaction() as db:
            db.execute("INSERT INTO storage_policies VALUES (?,?)", (policy_id, json.dumps(payload, allow_nan=False)))

    def get_policy(self, policy_id):
        row = self.connection.execute("SELECT payload FROM storage_policies WHERE id=?", (policy_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def remove_policy(self, policy_id):
        with self.transaction() as db:
            db.execute("DELETE FROM storage_policies WHERE id=?", (policy_id,))

    def put_profile(self, profile_id, fields):
        """Trusted local surface only. Replaces the consented private fields."""
        with self.transaction() as db:
            db.execute("INSERT INTO private.profiles VALUES (?,?) ON CONFLICT(id) DO UPDATE SET fields=excluded.fields", (profile_id, json.dumps(fields, allow_nan=False)))

    def get_profile(self, profile_id):
        """Trusted local UI only; never expose this result to an agent."""
        row = self.connection.execute("SELECT fields FROM private.profiles WHERE id=?", (profile_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def forget_profile(self, profile_id):
        with self.transaction() as db:
            db.execute("DELETE FROM private.profiles WHERE id=?", (profile_id,))
        self._truncate()

    def _truncate(self):
        for schema in ("main", "private"):
            self.connection.execute(f"PRAGMA {schema}.wal_checkpoint(TRUNCATE)")

    def expire(self):
        cutoff = int(self.clock()) - RETENTION_SECONDS
        with self.transaction() as db:
            count = db.execute("DELETE FROM storage_runs WHERE (watch_id IS NULL AND pinned=0 AND created_at<=?) OR (watch_id IS NOT NULL AND watch_expires_at IS NOT NULL AND watch_expires_at<=?)", (cutoff, cutoff)).rowcount
        self._truncate()
        return count

    def delete_watch(self, watch_id):
        with self.transaction() as db:
            count = db.execute("DELETE FROM storage_runs WHERE watch_id=?", (watch_id,)).rowcount
        self._truncate()
        return count

    def purge_run(self, run_id):
        with self.transaction() as db:
            count = db.execute("DELETE FROM storage_runs WHERE id=?", (run_id,)).rowcount
        self._truncate()
        self._forget_recovery()
        return count

    def purge(self):
        """Remove all managed persisted data; keep the lock inode for safety."""
        with self.transaction() as db:
            db.execute("DELETE FROM storage_runs")
            db.execute("DELETE FROM storage_policies")
            db.execute("DELETE FROM private.profiles")
        self._truncate()
        self._forget_recovery()
        self.connection.close()
        self.connection = None
        for database in ("database.sqlite3", "private.sqlite3"):
            for suffix in ("", "-wal", "-shm", "-journal"):
                (self.root / (database + suffix)).unlink(missing_ok=True)
        for path in self._superjournals():
            path.unlink()
        _sync_directory(self.root)
        self._purged = True

    def export(self):
        """Agent-safe inventory; excludes IDs and all user-supplied payloads."""
        return {"schema_version": SCHEMA_VERSION,
                "runs": self.connection.execute("SELECT count(*) FROM storage_runs").fetchone()[0],
                "records": self.connection.execute("SELECT count(*) FROM storage_records").fetchone()[0],
                "policies": self.connection.execute("SELECT count(*) FROM storage_policies").fetchone()[0],
                "profiles": self.connection.execute("SELECT count(*) FROM private.profiles").fetchone()[0]}

    def export_local(self, destination):
        """Explicit operator export to a new owner-only encrypted-volume file.

        This includes private fields; returns no contents. The operator owns the
        exported copy, which subsequent storage purge cannot recall.
        """
        destination = Path(destination).absolute()
        if destination.resolve() != destination or not destination.parent.is_dir():
            raise StorageError("export requires an existing nonsymlinked directory")
        for ancestor in (destination.parent, *destination.parent.parents):
            if (ancestor / ".git").exists() or ancestor.name.lower() in {"cloudstorage", "mobile documents", "dropbox", "onedrive", "icloud drive"} or ancestor.name.lower().startswith(("onedrive-", "dropbox (")):
                raise StorageError("export must be outside Git and cloud-sync directories")
        self.protection.verify(destination.parent)
        payload = {"schema_version": SCHEMA_VERSION, "tables": {}}
        # All first-party tables are included, including downstream ledger tables.
        for schema in ("main", "private"):
            tables = self.connection.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
            for (table,) in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                cursor = self.connection.execute(f"SELECT * FROM {schema}.{quoted}")
                columns = [column[0] for column in cursor.description]
                payload["tables"][f"{schema}.{table}"] = [dict(zip(columns, row)) for row in cursor]
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(payload, stream, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            _sync_directory(destination.parent)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local operator storage management. Private values enter on stdin only; stdout is metadata-only.")
    parser.add_argument("--root", type=Path, help="private encrypted storage directory")
    parser.add_argument("operation", choices=("status", "profile", "export", "purge", "expire"))
    parser.add_argument("--output", type=Path, help="new encrypted-volume local export file (contains private data)")
    parser.add_argument("--all", action="store_true", help="explicitly purge all managed data")
    args = parser.parse_args(argv)
    try:
        with Storage(args.root) as store:
            result = {"status": "ok"}
            if args.operation == "status":
                result.update(store.export())
            elif args.operation == "expire":
                result["expired_runs"] = store.expire()
            elif args.operation == "export":
                if args.output is None:
                    raise StorageError("local export requires --output")
                store.export_local(args.output)
                result["warning"] = "Export contains private fields; it is operator-owned and excluded from future purge."
            elif args.operation == "profile":
                request = json.load(sys.stdin)
                action = request.get("action")
                profile_id = request.get("profile_id")
                if not isinstance(profile_id, str) or not profile_id:
                    raise StorageError("profile_id is required on stdin")
                if action == "correct" and isinstance(request.get("fields"), dict):
                    store.put_profile(profile_id, request["fields"])
                elif action in ("forget", "revoke"):
                    store.forget_profile(profile_id)
                elif action == "view":
                    result["exists"] = store.get_profile(profile_id) is not None
                else:
                    raise StorageError("invalid local profile action")
            elif args.operation == "purge":
                if args.all:
                    store.purge()
                else:
                    request = json.load(sys.stdin)
                    run_id = request.get("run_id")
                    if not isinstance(run_id, str) or not run_id:
                        raise StorageError("run_id is required on stdin, or use --all")
                    result["purged_runs"] = store.purge_run(run_id)
                result["warning"] = RETAINED_DATA
        print(json.dumps(result))
        return 0
    except StorageError as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}))
        return 1
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
        # No raw SQLite, filesystem or subprocess exception text crosses this UI.
        print(json.dumps({"status": "blocked", "reason": "private storage operation refused; input or local storage is unavailable"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
