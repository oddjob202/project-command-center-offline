"""Recovery tests using disposable app trees, never a real library."""

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import library_files
import update_boot as boot


class Updates(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.app = Path(scratch.name).resolve()
        updates = self.app / ".cc-updates"
        updates.mkdir(mode=0o700)
        self.pending = updates / "pending.json"
        self.stage = Path(tempfile.mkdtemp(prefix="release-", dir=updates))
        self.old, self.new = self.stage / "previous", self.stage / "new"
        self.previous, self.expected = {}, {}
        paths = set(library_files.FILES) - set(library_files.EMPTY)
        for name in paths:
            old = name.encode()
            new = old + b"!" if name in ("Launch.command", "static/app.js", "update-manifest.json") else old
            for root, data in ((self.app, old), (self.old, old), (self.new, new)):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(0o700 if name == "Launch.command" else 0o600)
            self.previous[name] = sha256(old).hexdigest()
            self.expected[name] = sha256(new).hexdigest()
        self.launcher = self.app / "Launch.command"
        self.js = self.app / "static/app.js"

    def apply(self):
        boot.apply(self.app, self.stage, self.previous, self.expected)

    def test_confirm_only_changed_files_keep_backup(self):
        stable = self.app / "command_center.py"
        identity = stable.stat().st_ino
        self.assertFalse(boot.recover(self.app))
        self.apply()
        self.assertEqual(self.js.read_bytes(), b"static/app.js!")
        self.assertEqual(stable.stat().st_ino, identity)
        self.assertEqual(self.launcher.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.pending.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(boot.Problem):
            self.apply()
        boot.confirm(self.app)
        self.assertFalse(boot.recover(self.app))
        self.assertEqual(self.js.read_bytes(), b"static/app.js!")
        self.assertEqual((self.old / "static/app.js").read_bytes(), b"static/app.js")

    def test_interrupt_after_first_file_then_recover(self):
        write = boot._replace

        def interrupt(folder, name, *args):
            if name == "app.js":
                raise KeyboardInterrupt
            write(folder, name, *args)

        with patch.object(boot, "_replace", interrupt), self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.launcher.read_bytes(), b"Launch.command!")
        self.assertEqual(self.js.read_bytes(), b"static/app.js")
        self.assertTrue(boot.recover(self.app))
        self.assertEqual(self.launcher.read_bytes(), b"Launch.command")
        self.assertFalse(boot.recover(self.app))

    def test_io_failure_rolls_back_automatically(self):
        replace = os.replace

        def fail(source, name, **options):
            if name == "app.js":
                raise OSError("write failed")
            replace(source, name, **options)

        with patch.object(os, "replace", fail), self.assertRaises(OSError):
            self.apply()
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.launcher.read_bytes(), b"Launch.command")

    def test_rejects_boot_changes_traversal_and_live_edits(self):
        for path in ("../outside", "data/workspace.sqlite3", "/tmp/invalid", "catalog.json"):
            changed = dict(self.previous)
            changed[path] = changed.pop("static/app.js")
            with self.assertRaises(boot.Problem):
                boot.apply(self.app, self.stage, changed, changed)
        altered = self.expected.copy()
        altered["update_boot.py"] = "0" * 64
        with self.assertRaises(boot.Problem):
            boot.apply(self.app, self.stage, self.previous, altered)
        self.js.write_text("local edit")
        with self.assertRaises(boot.Problem):
            self.apply()
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.launcher.read_bytes(), b"Launch.command")

    def test_refuses_unrecognized_changes_and_preserves_journal(self):
        self.apply()
        self.js.write_text("keep this")
        for action in (boot.recover, boot.confirm):
            with self.assertRaises(boot.Problem):
                action(self.app)
            self.assertTrue(self.pending.is_file())
            self.assertEqual(self.js.read_text(), "keep this")
            self.assertEqual(self.launcher.read_bytes(), b"Launch.command!")

    def test_recovery_rechecks_after_preflight(self):
        self.apply()
        write = boot._replace

        def edit(folder, name, *args):
            write(folder, name, *args)
            if name == "Launch.command":
                self.js.write_text("local edit")

        with patch.object(boot, "_replace", edit), self.assertRaises(boot.Problem):
            boot.recover(self.app)
        self.assertEqual(self.js.read_text(), "local edit")
        self.assertTrue(self.pending.exists())

    def test_refuses_redirected_or_damaged_backup(self):
        self.apply()
        original = self.old / "static"
        original.rename(self.old / "hidden")
        original.symlink_to(self.old / "hidden", target_is_directory=True)
        with self.assertRaises((OSError, boot.Problem)):
            boot.recover(self.app)
        original.unlink()
        (self.old / "hidden").rename(original)
        (original / "app.js").write_bytes(b"corrupted")
        with self.assertRaises(boot.Problem):
            boot.recover(self.app)
        self.assertEqual(self.launcher.read_bytes(), b"Launch.command!")
        transaction = json.loads(self.pending.read_text())
        transaction[0] = "../outside"
        self.pending.write_text(json.dumps(transaction))
        with self.assertRaises(boot.Problem):
            boot.recover(self.app)
