"""Offline rehearsal and backup tests against a synthetic app and tiny library."""

from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import library_files
import share_package
import update_install


def manifest(files):
    return json.dumps({
        name: hashlib.sha256(data).hexdigest() for name, data in files.items()
        if name not in library_files.EMPTY and name != "update-manifest.json"
    }).encode()


class StagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Private copy"
        self.database = self.root / "data" / "workspace.sqlite3"
        self.database.parent.mkdir(parents=True)
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.database.chmod(0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE items(name)")
        self.db.execute("INSERT INTO items VALUES ('kept')")
        self.db.commit()
        self.files = {
            "Launch.command": b"launch",
            "static/app.js": b"before",
            "command_center.py": b"from pathlib import Path\nPath(__file__).with_name('catalog.json').read_text()",
            "update_feed.py": b'VERSION = "1.3.0"',
            "store.py": (b"from sqlite3 import connect as connection\n"
                         b"def prepare(path):\n"
                         b"    with connection(path) as db:\n"
                         b"        assert db.execute('SELECT * FROM items').fetchall() == [('kept',)]\n"
                         b"        db.execute('DELETE FROM items')"),
            "image_library.py": b"def prepare(db, root): pass",
            **{name: json.dumps(seed).encode() for name, seed in library_files.EMPTY.items()},
        }
        self.files["update-manifest.json"] = manifest(self.files)
        patcher = patch.object(library_files, "FILES", tuple(self.files))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, data in self.files.items():
            target = self.root / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"private detail" if name in library_files.EMPTY else data)
        (self.root / "Launch.command").chmod(0o755)
        self.files.update({"static/app.js": b"after", "update_feed.py": b'VERSION = "1.4.0"'})
        self.files["update-manifest.json"] = manifest(self.files)
        self.archive = share_package._archive(self.files)

    def stage(self):
        return update_install.stage(self.root, self.database, "1.4.0", self.archive)

    def reject(self):
        with self.assertRaises(update_install.Problem) as raised:
            self.stage()
        self.assertNotIn(str(self.root), str(raised.exception))
        self.assertNotIn("private detail", str(raised.exception))
        self.assertEqual(self.db.execute("SELECT * FROM items").fetchall(), [("kept",)])

    def test_probe_mutates_only_disposable_copy_and_preserves_private_seeds(self):
        before = self.database.stat()
        tx, previous, expected = self.stage()
        self.assertEqual(tx.parent, self.root / ".cc-updates")
        self.assertTrue(tx.name.startswith("release-"))
        self.assertEqual(set(previous), set(self.files) - set(library_files.EMPTY))
        self.assertEqual(set(expected), set(previous))
        self.assertEqual({entry.name for entry in tx.iterdir()}, {"previous", "new", "workspace.sqlite3"})
        for folder, hashes in ((tx / "previous", previous), (tx / "new", expected)):
            for name, digest in hashes.items():
                self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), digest)
            self.assertTrue(all(not (folder / seed).exists() for seed in library_files.EMPTY))
        self.assertEqual((tx / "new/static/app.js").read_bytes(), b"after")
        self.assertEqual((tx / "previous/static/app.js").read_bytes(), b"before")
        self.assertEqual((self.root / "static/app.js").read_bytes(), b"before")
        self.assertEqual((self.root / "catalog.json").read_bytes(), b"private detail")
        self.assertEqual(stat.S_IMODE((tx / "previous/Launch.command").stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((tx / "new/Launch.command").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(tx.parent.stat().st_mode), 0o700)
        snapshot = tx / "workspace.sqlite3"
        self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o600)
        with closing(sqlite3.connect(snapshot)) as db:
            self.assertEqual(db.execute("SELECT * FROM items").fetchall(), [("kept",)])
        self.assertEqual(self.db.execute("SELECT * FROM items").fetchall(), [("kept",)])
        self.assertEqual(self.database.stat().st_ino, before.st_ino)

    def test_refuses_user_edits_and_symlinks(self):
        path = self.root / "static/app.js"
        path.write_bytes(b"private detail")
        self.reject()
        self.assertEqual(path.read_bytes(), b"private detail")
        path.rename(self.root / "saved")
        path.symlink_to(self.root / "saved")
        self.reject()
        self.assertTrue(path.is_symlink())

    def test_refuses_linked_or_public_backup_directory(self):
        base = self.root / ".cc-updates"
        outside = self.root.parent / "elsewhere"
        outside.mkdir(mode=0o700)
        base.symlink_to(outside, target_is_directory=True)
        self.reject()
        self.assertFalse(list(outside.iterdir()))
        base.unlink()
        base.mkdir()
        base.chmod(0o755)
        self.reject()
        self.assertFalse(list(base.iterdir()))

    def test_refuses_unmanaged_content_and_changed_manifest(self):
        output = BytesIO(self.archive)
        with ZipFile(output, "a") as archive:
            archive.writestr("Command Center for Mac/../data/workspace.sqlite3", b"foreign")
        self.archive = output.getvalue()
        self.reject()
        self.archive = share_package._archive(dict(self.files, **{"catalog.json": b'["private detail"]'}))
        self.reject()
        self.archive = share_package._archive(dict(self.files, **{"static/app.js": b"changed"}))
        self.reject()

    def test_failed_probe_and_version_mismatch(self):
        for name, change in (("command_center.py", b"raise RuntimeError('private detail')"),
                             ("update_feed.py", b'VERSION = "1.3.0"')):
            files = dict(self.files, **{name: change})
            files["update-manifest.json"] = manifest(files)
            self.archive = share_package._archive(files)
            self.reject()
            self.assertFalse(list((self.root / ".cc-updates").iterdir()))
