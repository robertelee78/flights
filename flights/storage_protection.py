"""macOS volume checks and OS-encrypted migration recovery.

No encryption primitive is implemented here. Disk images use hdiutil AES-256;
random image passwords live in a dedicated login-Keychain generic-password item.
"""
from __future__ import annotations

import os
from pathlib import Path
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile


class StorageError(RuntimeError):
    """Safe diagnostic: never includes stored values or subprocess output."""


class MacOSProtection:
    def _run(self, args, *, input=None, missing_ok=False):
        try:
            result = subprocess.run(args, input=input, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise StorageError("OS protection facility unavailable") from None
        if result.returncode and not (missing_ok and result.returncode == 44):
            raise StorageError("OS protection unavailable or locked")
        return result

    def verify(self, directory: Path):
        if sys.platform != "darwin":
            raise StorageError("persistent storage requires a verified encrypted macOS volume")
        path = directory
        while not path.exists():
            path = path.parent
        # diskutil takes a device or mount point, not an arbitrary application
        # directory. df resolves APFS firmlinks and mounted encrypted images.
        filesystem = self._run(["/bin/df", "-P", str(path)]).stdout.splitlines()
        if len(filesystem) < 2:
            raise StorageError("volume device could not be resolved")
        device = filesystem[-1].split()[0]
        if not device.startswith(b"/dev/disk"):
            raise StorageError("persistent storage requires a local encrypted volume")
        result = self._run(["/usr/sbin/diskutil", "info", "-plist", os.fsdecode(device)])
        try:
            info = plistlib.loads(result.stdout)
        except (ValueError, plistlib.InvalidFileException):
            raise StorageError("volume protection could not be verified") from None
        # APFS diskutil reports encryption as FileVault; reject unknown values,
        # unmounted/locked volumes and mere encryption-in-progress indicators.
        encrypted = info.get("FileVault") is True or info.get("Encrypted") is True
        if not encrypted or info.get("Locked") is True or not info.get("MountPoint"):
            raise StorageError("persistent storage requires a verified unlocked encrypted volume")

    def _password(self, service):
        result = self._run(["/usr/bin/security", "find-generic-password", "-s", service,
                            "-a", "migration", "-w"])
        password = result.stdout.strip()
        if not password:
            raise StorageError("recovery key unavailable")
        return password

    def forget(self, service):
        self._run(["/usr/bin/security", "delete-generic-password", "-s", service,
                   "-a", "migration"], missing_ok=True)

    def seal(self, source: Path, image: Path, service: str):
        password = secrets.token_hex(32)
        # security's interactive command channel keeps the password out of argv,
        # shell history and the environment. Service is a locally generated hash.
        command = f'add-generic-password -a migration -s {service} -w {password}\n'
        self._run(["/usr/bin/security", "-i"], input=command.encode())
        # Check interactive-command success rather than relying on shell status.
        if self._password(service) != password.encode():
            raise StorageError("recovery key could not be retained")
        self._run(["/usr/bin/hdiutil", "create", "-quiet", "-format", "UDRW",
                   "-encryption", "AES-256", "-stdinpass", "-volname", "FlightsRecovery",
                   "-srcfolder", str(source), str(image)], input=password.encode() + b"\n")
        os.chmod(image, 0o600)

    def unseal(self, image: Path, destination: Path, service: str):
        password = self._password(service)
        with tempfile.TemporaryDirectory(prefix=".mount-", dir=image.parent) as name:
            mount = Path(name)
            self._run(["/usr/bin/hdiutil", "attach", "-quiet", "-readonly", "-nobrowse",
                       "-mountpoint", str(mount), "-stdinpass", str(image)], input=password + b"\n")
            try:
                for filename in ("database.sqlite3", "private.sqlite3"):
                    source = mount / filename
                    if source.is_symlink() or not source.is_file():
                        raise StorageError("recovery image is incomplete")
                    shutil.copyfile(source, destination / filename)
                    os.chmod(destination / filename, 0o600)
            finally:
                self._run(["/usr/bin/hdiutil", "detach", "-quiet", str(mount)])
