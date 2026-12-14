"""Prepare an authenticated update without replacing any installed file."""

from contextlib import closing
import errno
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile, ZIP_DEFLATED

import library_files
import share_package
from update_feed import Problem


_MANIFEST = "update-manifest.json"
_CHANGED = "App files have changed. Save your edits or use a clean copy before updating."
_PACKAGE = "This update is incompatible with this installation. Nothing was replaced."
_BACKUP = "Couldn’t verify a private backup. Check the library drive and available space."
_PROBE = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import command_center, image_library, store, update_feed
if update_feed.VERSION != sys.argv[2]:
    raise ValueError()
database = Path.cwd() / "workspace.sqlite3"
store.prepare(database)
with store.connection(database) as db:
    image_library.prepare(db, None)
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise ValueError()
"""


def _save(folder, name, data, mode):
    target = folder / name
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with library_files.directory(target.parent) as parent:
        fd = os.open(target.name, os.O_EXCL | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW,
                     0o600, dir_fd=parent)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
    return hashlib.sha256(data).hexdigest()


def _checked(hashes, manifest):
    if json.loads(manifest, object_pairs_hook=library_files._unique) != {
            name: value for name, value in hashes.items() if name != _MANIFEST}:
        raise ValueError()
    return hashes


def _installed(root, folder):
    hashes = {}
    for name in library_files.FILES:
        if name in library_files.EMPTY:
            continue
        path = Path(name)
        with library_files.directory(path.parent, root) as parent:
            data, stamp = library_files.read_regular(parent, path.name)
        hashes[name] = _save(folder, name, data, stamp[2] & 0o777)
        if name == _MANIFEST:
            manifest = data
    return _checked(hashes, manifest)


def _unpack(archive, folder):
    hashes = {}
    with ZipFile(BytesIO(archive)) as package:
        names = [share_package._ROOT + "/" + name for name in library_files.FILES]
        if (package.namelist() != names
                or sum(item.file_size for item in package.infolist()) > 128 * 1024**2):
            raise ValueError()
        # Iterate the installed allowlist. Never use a ZIP path as a destination.
        for name, item in zip(library_files.FILES, package.infolist()):
            mode = 0o700 if name in share_package._EXECUTABLE else 0o600
            if (item.orig_filename != item.filename or item.create_system != 3
                    or item.external_attr >> 16 != (stat.S_IFREG | mode)
                    or item.compress_type != ZIP_DEFLATED or item.flag_bits & 1):
                raise ValueError()
            data = package.read(item)
            if name in library_files.EMPTY:
                if json.loads(data, object_pairs_hook=library_files._unique) != library_files.EMPTY[name]:
                    raise ValueError()
                # store imports these at startup. Only use the blank seeds for the probe.
                _save(folder, name, data, mode)
                continue
            hashes[name] = _save(folder, name, data, mode)
            if name == _MANIFEST:
                manifest = data
    return _checked(hashes, manifest)


def _backup(database, snapshot):
    with library_files.directory(database.parent) as parent:
        original = os.stat(database.name, dir_fd=parent, follow_symlinks=False)
        if (not stat.S_ISREG(original.st_mode) or original.st_uid != os.getuid()
                or original.st_nlink != 1 or original.st_mode & 0o077):
            raise Problem(_BACKUP)
    deadline = time.monotonic() + 120

    def progress(*args):
        if time.monotonic() > deadline:
            raise Problem(_BACKUP)

    # SQLite's backup API also includes committed pages still in the WAL.
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source:
        size = source.execute("PRAGMA page_size").fetchone()[0] * source.execute("PRAGMA page_count").fetchone()[0]
        if shutil.disk_usage(snapshot.parent).free < 2 * size + 32 * 1024**2:
            raise Problem(_BACKUP)
        os.close(os.open(snapshot, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=rw", uri=True)) as destination:
            source.backup(destination, pages=1024, progress=progress)
            # A recovery copy must stand alone, even if its source uses a WAL.
            if (destination.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",)
                    or destination.execute("PRAGMA quick_check").fetchall() != [("ok",)]):
                raise Problem(_BACKUP)
    if not os.path.samestat(original, database.lstat()):
        raise Problem(_BACKUP)


def _probe(folder, snapshot, version):
    with tempfile.TemporaryDirectory(dir=snapshot.parent) as scratch:
        shutil.copy(snapshot, Path(scratch) / snapshot.name)
        subprocess.run(
            [sys.executable, "-I", "-B", "-S", "-c", _PROBE, str(folder), version],
            check=True, timeout=120, cwd=scratch, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"HOME": scratch, "TMPDIR": scratch, "CC_NO_UPDATE_CHECK": "1"})
    for seed in library_files.EMPTY:
        (folder / seed).unlink()


def stage(root: Path, database: Path, version: str, archive: bytes):
    """Called under the installation lock, only after update_feed has verified the ZIP."""
    if database != root / "data" / "workspace.sqlite3":
        raise Problem(_BACKUP)
    created = None
    message = _BACKUP
    try:
        with library_files.directory(root) as app:
            base = root / ".cc-updates"
            base.mkdir(mode=0o700, exist_ok=True)
            with library_files.directory(base.name, app) as private:
                info = os.fstat(private)
                if (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700
                        or info.st_dev != os.fstat(app).st_dev):
                    raise Problem(_BACKUP)
                transaction = Path(tempfile.mkdtemp(prefix="release-", dir=base))
                created = transaction.lstat()
                message = _CHANGED
                previous = _installed(app, transaction / "previous")
                message = _PACKAGE
                expected = _unpack(archive, transaction / "new")
                message = _BACKUP
                snapshot = transaction / "workspace.sqlite3"
                with tempfile.TemporaryDirectory(dir=transaction) as scratch:
                    # Some SQLite builds leave auxiliary files after a clean close.
                    offline = Path(scratch) / snapshot.name
                    _backup(database, offline)
                    offline.rename(snapshot)
                message = "The new version failed a test on a copy of your library. Nothing was replaced."
                _probe(transaction / "new", snapshot, version)
                with library_files.directory(base) as check:
                    if not os.path.samestat(info, os.fstat(check)):
                        raise Problem(_BACKUP)
                return transaction, previous, expected
    except Exception as error:
        if created is not None:
            try:
                with library_files.directory(transaction) as check:
                    if os.path.samestat(created, os.fstat(check)):
                        shutil.rmtree(transaction, ignore_errors=True)
            except OSError:
                pass
        if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
            message = _BACKUP
        raise Problem(message) from None
