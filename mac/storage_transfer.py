"""Move a verified, idle Codex work tree to the library disk on macOS.

Copy into an unpublished directory. Compare contents and metadata, revalidate
the two trees, publish the copy, then atomically exchange the local folder
with a link. Never unlink from an input or a browser-supplied path.
"""

import ctypes
import hashlib
import json
import os
from pathlib import Path
import plistlib
import secrets
import shutil
import sqlite3
import stat
import subprocess
import time
from collections import Counter
from dataclasses import dataclass

import scan_library
import storage_inventory as inventory
import storage_metadata


class Problem(ValueError):
    """A message safe to display without disclosing any path."""


def _require(test, message):
    if not test:
        raise Problem(message)


def required_space(size):
    # Independent working copy, before and after backups, plus a free-space margin.
    return 3 * size + 1_000_000_000


def write_record(path, record):
    tmp = path.with_name("." + secrets.token_hex(12) + ".new")
    with open(tmp, "x", encoding="utf8") as out:
        os.fchmod(out.fileno(), 0o600)
        json.dump(record, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def identity(path):
    info = path.lstat()
    return info.st_dev, info.st_ino


def work_root():
    return Path.home().resolve(strict=True) / "Documents" / "Codex"


def external_root(storage):
    storage.check()
    folder = storage.root
    _require(storage.standard and folder.parts[:2] == ("/", "Volumes") and len(folder.parts) > 2,
             "Open the library on its external drive to move folders.")
    volume = Path(*folder.parts[:3])
    device = inventory._physical(volume).st_dev
    _require(device != Path.home().stat().st_dev and os.path.ismount(volume)
             and inventory._physical(storage.database).st_dev == device and folder.resolve() == folder,
             "The library must be on a separate mounted volume.")
    pin = scan_library.workspace_code(folder, storage.database)
    return volume / "Command Center Storage" / "Codex Workspaces" / pin


def check_drive(root):
    volume = root.parents[2]
    try:
        record = plistlib.loads(subprocess.check_output(
            ["/usr/sbin/diskutil", "info", "-plist", str(volume)], timeout=10, stderr=subprocess.DEVNULL))
    except (OSError, ValueError, subprocess.SubprocessError, plistlib.InvalidFileException):
        raise Problem("Couldn’t verify the external volume.")
    _require(record.get("Internal") is False and record.get("FilesystemType") == "apfs"
             and record.get("WritableVolume") is True, "Choose a writable external APFS volume.")


def _private_dir(parent, relative):
    dev = inventory._physical(parent).st_dev
    for name in relative.parts:
        parent = parent / name
        parent.mkdir(mode=0o700, exist_ok=True)
        st = parent.lstat()
        _require(stat.S_ISDIR(st.st_mode) and st.st_dev == dev and st.st_uid == os.getuid()
                 and not st.st_mode & 0o077, "The transfer folder must be private and on the verified drive.")


def _idle(*paths):
    """lsof includes mapped executables, working directories and open files."""
    result = subprocess.run(["/usr/sbin/lsof", "-nP", "-F0n"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    _require(result.returncode == 0 and not result.stderr, "Couldn’t check which files are open.")
    roots = tuple(os.fsencode(p).lower() for p in paths)
    for field in result.stdout.split(b"\0"):
        field = field.lstrip(b"\n")
        if field.startswith(b"n/"):
            path = field[1:].lower()
            if any(path == root or path.startswith(root + b"/") for root in roots):
                raise Problem("A folder is in use. Close its apps and terminals before moving it.")


def _unlinked(storage, path):
    with sqlite3.connect(storage.database.as_uri() + "?mode=ro", uri=True) as db:
        for (raw,) in db.execute("SELECT path FROM codex_folders UNION SELECT path FROM image_sources"):
            linked = Path(raw)
            for item in (linked, linked.resolve()):
                _require(not (item == path or path in item.parents or item in path.parents),
                         "This folder overlaps a linked project or an image source.")


def _rename(a, b, flag):
    fn = ctypes.CDLL(None, use_errno=True).renamex_np
    fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(os.fsencode(a), os.fsencode(b), flag):
        raise OSError(ctypes.get_errno(), "Atomic rename failed.")


def _hash(path, info):
    h = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())), "A file changed during verification.")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.digest()


@dataclass
class Snapshot:
    details: dict
    stamps: dict
    allocated: int
    logical: int
    files: int


def _snapshot(root, full=False):
    """No following links. Check file types, modes, hardlink sets and metadata."""
    device = inventory._physical(root).st_dev
    details, stamps, first, links, expected = {}, {}, {}, Counter(), {}
    allocated = logical = files = 0
    stack = [(str(root), "")]
    while stack:
        path, key = stack.pop()
        s = os.lstat(path)
        _require(s.st_dev == device and s.st_uid == os.getuid(), "A nested volume or different owner needs review.")
        flags = getattr(s, "st_flags", 0)
        _require(not flags & 0x60006, "Locked or append-only files need separate review.")
        kind = stat.S_IFMT(s.st_mode)
        mtime, size, target, content = s.st_mtime_ns, 0, None, None
        if kind == stat.S_IFDIR:
            _require(bool(s.st_mode & stat.S_IWUSR), "A read-only directory needs separate review.")
            with os.scandir(path) as entries:
                for entry in sorted(entries, key=lambda it: it.name):
                    stack.append((entry.path, key + "/" + entry.name))
        elif kind == stat.S_IFREG:
            size = s.st_size
            files += 1
            if s.st_nlink > 1:
                links[s.st_ino] += 1
                expected[s.st_ino] = s.st_nlink
                target = first.setdefault(s.st_ino, key)
            if target in (None, key):
                allocated += s.st_blocks * 512
                logical += size
                if full:
                    content = _hash(path, s)
        elif kind == stat.S_IFLNK:
            target = os.readlink(path)
            if not os.path.isabs(target):
                join = os.path.normpath(os.path.join(os.path.dirname(path), target))
                _require(join.startswith(str(root) + "/") or join == str(root),
                         "A relative link leaves this folder and would change after the move.")
            mtime = None  # ditto does not copy symbolic link timestamps
        else:
            raise Problem("This folder contains special files that cannot safely be moved.")
        if full:
            details[key] = (s.st_mode, s.st_uid, s.st_gid, flags, size, target, mtime,
                            content, storage_metadata.fingerprint(path, split_provenance=True))
        stamps[key] = (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns,
                       s.st_ctime_ns if key else None, s.st_nlink, flags)
    _require(links == expected, "Some files have hard links outside this folder.")
    return Snapshot(details, stamps, allocated, logical, files)


def _same(a, b):
    _require(a.stamps == b.stamps, "A folder changed during verification. The originals were retained.")


def _changes(a, b):
    # macOS may add its own provenance to a newly copied file. Keep it. Every
    # original attribute including pre-existing provenance must still match.
    def equal(left, right):
        return left[:-1] == right[:-1] and left[-1][0] == right[-1][0] and (
            left[-1][1] is None or left[-1][1] == right[-1][1])
    _require(a.details and a.details.keys() == b.details.keys(),
             "The copied folder has different entries. The originals were retained.")
    return {k for k, value in a.details.items() if not equal(value, b.details[k])}


def _matches(a, b, retained=frozenset()):
    _require(_changes(a, b) == retained,
             "File contents, links or metadata didn’t match. The originals were retained.")


def _sidecars(source, copy, initial):
    """ditto can consume AppleDouble sidecars. Preserve the original files too."""
    for key, stamp in initial.stamps.items():
        if not stat.S_ISREG(stamp[2]) or not key.rsplit("/", 1)[-1].startswith("._"):
            continue
        item = source / key[1:]
        target = copy / key[1:]
        if os.path.lexists(target):
            continue
        inventory._physical(target.parent)
        info = target.parent.stat()
        subprocess.run(["/bin/cp", "-npP", item, target], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.utime(target.parent, ns=(info.st_atime_ns, info.st_mtime_ns))


def _copy(src, dst):
    _require(not os.path.lexists(dst), "The destination already exists.")
    result = subprocess.run(["/usr/bin/ditto", "-X", "--rsrc", "--extattr", "--acl", "--qtn",
                             "--preserveHFSCompression", "--noclone", str(src), str(dst)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _require(not result.returncode, "The copy did not complete. The originals were retained.")


def _flush():
    ctypes.CDLL(None).sync()


def _release(root, verified, keep=None):
    """Remove only individually verified entries, never new files in the old tree."""
    for current, dirs, files, fd in os.fwalk(root, topdown=False, follow_symlinks=False):
        key = current[len(str(root)):]
        for name in files + dirs:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            stamp = verified.stamps.get(key + "/" + name)
            _require(stamp and (info.st_dev, info.st_ino, info.st_mode) == stamp[:3],
                     "New items in the internal copy were left in place.")
            if stat.S_ISDIR(info.st_mode):
                os.rmdir(name, dir_fd=fd)
            else:
                _require((info.st_size, info.st_mtime_ns) == stamp[3:5],
                         "Changed files in the internal copy were left in place.")
                retention = (keep or {}).get(key + "/" + name)
                if retention:
                    _rename(Path(current) / name, retention, 4)
                else:
                    os.unlink(name, dir_fd=fd)
    _require(identity(root) == verified.stamps[""][:2], "The original directory changed.")
    os.rmdir(root)


class Transfer:
    """One authorized, path-pinned work folder. Web plans can select only whole dates."""

    def __init__(self, storage, pin, relative, expected):
        self.storage, self.pin = storage, pin
        self.relative = Path(relative)
        parts = self.relative.parts
        _require(1 <= len(parts) <= 3 and inventory._date_name(parts[0])
                 and all(not x.startswith(".") and "/" not in x for x in parts),
                 "Choose an immediate dated work folder.")
        self.base = work_root()
        self.source = self.base / self.relative
        self.root = external_root(storage)
        self.destination = self.root / self.relative
        self.expected = expected
        self.key = secrets.token_hex(12)
        self.temp = self.destination.parent / (".copy-" + self.key)
        self.old = self.source.parent / (".verified-" + self.key)
        self.receipt = storage.database.parent / "storage-journal" / (self.key + ".json")
        self.record = dict(workspace=pin, folder=str(relative))
        self.before = self.copy = None
        self.keep = {}
        self._check()
        check_drive(self.root)
        self._source()
        _require(not os.path.lexists(self.destination), "A destination already exists. Nothing was overwritten.")

    def _check(self):
        inventory._check(self.storage, self.pin)
        _require(external_root(self.storage) == self.root, "The verified drive has changed.")

    def _source(self):
        info = inventory._physical(self.source)
        _require(identity(self.source) == self.expected and stat.S_ISDIR(info.st_mode)
                 and info.st_dev == Path.home().stat().st_dev and info.st_uid == os.getuid(),
                 "The original folder is missing, linked, or has changed.")
        _unlinked(self.storage, self.source)

    def _save(self, phase):
        self.record.update(phase=phase, updated=int(time.time()))
        write_record(self.receipt, self.record)

    def prepare(self, notify=lambda _: None, *, retry_key=None, retain_tag_changes=False):
        self._check()
        self._source()
        _idle(self.source)
        notify("Checking files")
        initial = _snapshot(self.source)
        need = required_space(max(initial.allocated, initial.logical))
        mount = self.root.parents[2]
        _require(shutil.disk_usage(mount).free > need, "The drive needs more free space.")
        _private_dir(mount, self.temp.parent.relative_to(mount))
        _private_dir(self.storage.database.parent, Path("storage-journal"))
        if retry_key is not None:
            _require(len(retry_key) == 24 and all(c in "0123456789abcdef" for c in retry_key),
                     "Invalid transfer reference.")
            receipt = self.receipt.with_name(retry_key + ".json")
            _require(stat.S_ISREG(inventory._physical(receipt).st_mode), "Missing transfer receipt.")
            previous = json.loads(receipt.read_text())
            _require(previous.get("workspace") == self.pin and previous.get("source") == list(self.expected)
                     and previous.get("folder") == str(self.relative) and previous.get("phase") == "copying",
                     "The interrupted transfer no longer matches.")
            self.receipt = receipt
            self.key = retry_key
            self.temp = self.temp.with_name(".copy-" + retry_key)
            self.old = self.old.with_name(".verified-" + retry_key)
            _require(stat.S_ISDIR(inventory._physical(self.temp).st_mode),
                     "The previous copy is unavailable.")
        self.record.update(bytes=initial.allocated, files=initial.files, logical=initial.logical,
                           source=list(self.expected))
        self._save("copying")
        notify("Copying to the external drive")
        self._source()
        if retry_key is None:
            _copy(self.source, self.temp)
        self._check()
        _sidecars(self.source, self.temp, initial)
        _flush()
        notify("Checking the original files")
        self.before = _snapshot(self.source, full=True)
        _same(initial, self.before)
        notify("Comparing every copy with SHA-256")
        self.copy = _snapshot(self.temp, full=True)
        if retain_tag_changes and retry_key is not None:
            # Explicit recovery for macOS-generated tags only. Preserve the
            # exact original on the Mac instead of discarding that metadata.
            for key in _changes(self.before, self.copy):
                entry = self.before.details[key]
                _require(entry[:-1] == self.copy.details[key][:-1] and stat.S_ISREG(entry[0])
                         and self.before.stamps[key][6] == 1 and storage_metadata.copy_tag_difference(
                             self.source / key[1:], self.temp / key[1:]),
                         "The difference is not limited to Mac copy tags.")
                self.keep[key] = self.base / ".retained-originals" / self.key / key[1:]
            for target in self.keep.values():
                _private_dir(self.base, target.parent.relative_to(self.base))
                _require(not os.path.lexists(target), "An original is already retained here.")
            self.record.update(retained=sorted(self.keep))
        _matches(self.before, self.copy, set(self.keep))
        import storage_recovery as recovery
        notify("Saving and verifying the before-move backup")
        self._source()
        self.backup = recovery.checkpoint(self.storage, self.key, self.record, "before",
                                          self.source, self.before)
        self.record.update(verified=list(identity(self.temp)))
        self._save("verified")
        return self.before

    def _linked(self):
        self._check()
        _require(os.readlink(self.source) == str(self.destination)
                 and identity(self.destination) == tuple(self.record["verified"])
                 and self.source.resolve(strict=True) == self.destination
                 and os.path.samefile(self.source, self.destination)
                 and identity(self.old) == self.expected, "The local link could not be verified.")

    def _undo_publication(self, link):
        """Put an interrupted transfer back without replacing any new work."""
        # If the exchange happened, swap back only the exact pair we made.
        if link and self.source.is_symlink() and identity(self.source) == link:
            _require(identity(self.old) == self.expected, "The original folder needs review.")
            _rename(self.source, self.old, 2)
        _require(identity(self.source) == self.expected, "The original folder needs review.")
        if link and self.old.is_symlink() and identity(self.old) == link:
            self.old.unlink()
        # Keep an unchanged copy private so that a fresh move can use its
        # destination. If a writer reached it, leave it visible for review.
        self._check()
        _idle(self.destination)
        _same(self.copy, _snapshot(self.destination))
        _rename(self.destination, self.temp, 4)
        self._save("interrupted")

    def commit(self, notify=lambda _: None):
        _require(self.before and self.copy and self.record.get("phase") == "verified",
                 "This transfer has not been verified.")
        self._check()
        self._source()
        check_drive(self.root)
        _matches(self.before, self.copy, set(self.keep))
        _same(self.before, _snapshot(self.source))
        _same(self.copy, _snapshot(self.temp))
        import storage_recovery as recovery
        recovery.check_saved(self.storage, self.key, self.record, "before", self.backup)
        notify("Checking for open files")
        _idle(self.source, self.temp)
        _rename(self.temp, self.destination, 4)  # RENAME_EXCL, never replace existing data
        link = None
        try:
            self._save("published")
            _flush()
            self._source()
            self._check()
            notify("Connecting the original path")
            os.symlink(str(self.destination), self.old)
            link = identity(self.old)
            _rename(self.source, self.old, 2)  # RENAME_SWAP, no gap in the original path
            self._linked()
            _idle(self.old, self.source, self.destination)
            _same(self.before, _snapshot(self.old))
            _same(self.copy, _snapshot(self.destination))
            notify("Saving and verifying the after-move backup")
            after = recovery.checkpoint(self.storage, self.key, self.record, "after",
                                        self.destination, self.copy)
            recovery.check_saved(self.storage, self.key, self.record, "before", self.backup)
            recovery.check_saved(self.storage, self.key, self.record, "after", after)
            self._linked()
            _idle(self.old, self.source, self.destination)
            _same(self.before, _snapshot(self.old))
            _same(self.copy, _snapshot(self.destination))
            self._save("linked")
        except BaseException:
            self._undo_publication(link)
            raise
        notify("Releasing verified internal copies")
        self._linked()
        _release(self.old, self.before, self.keep)
        self._save("complete")
        return self.before.allocated
