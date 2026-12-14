"""Crash recovery before application imports. Callers hold the update lock."""

from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat


class Problem(ValueError):
    """Stop without overwriting unrecognized files."""


_UPDATES = ".cc-updates"
_PENDING = "pending.json"
# SHA-256 of NUL-joined sorted application paths. No importing a half-installed
# manifest at startup. Changing this set requires a fresh installation.
_PATHS = "25ecb4c1ba2972e872b7306fe4afed9d712eb6c404ec7b6e45f92b01b338f3ec"


def _check(ok):
    if not ok:
        raise Problem("The update files changed or are unsafe. Check the installation before continuing.")


def _validate(transaction, previous, expected):
    _check(isinstance(transaction, str) and re.fullmatch(r"release-[a-zA-Z0-9_-]+", transaction))
    _check(isinstance(previous, dict) and isinstance(expected, dict) and previous.keys() == expected.keys())
    _check(all(isinstance(key, str) and "\0" not in key for key in previous))
    _check(sha256("\0".join(sorted(previous)).encode()).hexdigest() == _PATHS)
    _check(all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
               for table in (previous, expected) for v in table.values()))
    _check(previous["update_boot.py"] == expected["update_boot.py"])


@contextmanager
def _directory(path, parent=None):
    path = Path(path)
    _check(path.is_absolute() == (parent is None) and ".." not in path.parts)
    with ExitStack() as stack:
        for part in path.parts:
            parent = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
            if not path.is_absolute() and (part == _UPDATES or part.startswith("release-")):
                info = os.fstat(parent)
                _check(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
        yield parent


def _stamp(folder, name):
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None
    _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o7000)
    if name == _PENDING:
        _check(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600)
    return info.st_dev, info.st_ino, stat.S_IMODE(info.st_mode), info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read(folder, name):
    stamp = _stamp(folder, name)
    _check(stamp and stamp[3] <= (65536 if name == _PENDING else 64 * 1024 * 1024))
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _check((info.st_dev, info.st_ino) == stamp[:2])
        data = stream.read(stamp[3] + 1)
    _check(len(data) == stamp[3] and stamp == _stamp(folder, name))
    return data, stamp


def _replace(folder, name, data, mode, before):
    temp = "." + secrets.token_hex(16) + ".tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
        _check(os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)))
        _check(_stamp(folder, name) == before)
        os.replace(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
        os.fsync(folder)
    finally:
        try:
            if os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)):
                os.unlink(temp, dir_fd=folder)
        except FileNotFoundError:
            pass


def _verify(tree, hashes, alternate=None):
    stamps = {}
    for path, digest in hashes.items():
        with _directory(Path(path).parent, tree) as folder:
            data, stamps[path] = _read(folder, Path(path).name)
        actual = sha256(data).hexdigest()
        _check(actual == digest or (alternate and actual == alternate[path]))
    return stamps


def _copy(app, source, before, after, stamps):
    for path in sorted(after, key=lambda name: (name == "update-manifest.json", name)):
        if before[path] == after[path]:
            continue
        parent, name = Path(path).parent, Path(path).name
        with _directory(parent, app) as dest, _directory(parent, source) as src:
            current, stamp = _read(dest, name)
            _check(stamp == stamps[path])
            digest = sha256(current).hexdigest()
            if digest == after[path]:
                continue  # Already restored during a previous interrupted rollback.
            _check(digest == before[path])
            data, original = _read(src, name)
            _check(sha256(data).hexdigest() == after[path])
            _replace(dest, name, data, original[2], stamp)
    _verify(app, after)


def apply(root: Path, transaction: Path, previous: dict[str, str], expected: dict[str, str]):
    """Leave a durable journal until a successful restart confirms the install."""
    _check(transaction.parent == root / _UPDATES)
    _validate(transaction.name, previous, expected)
    with _directory(root) as app, _directory(_UPDATES, app) as updates, \
            _directory(transaction.name, updates) as stage, _directory("new", stage) as new, \
            _directory("previous", stage) as old:
        _check(_stamp(updates, _PENDING) is None)
        stamps = _verify(app, previous)
        _verify(old, previous)
        _verify(new, expected)
        journal = json.dumps([transaction.name, previous, expected]).encode()
        _replace(updates, _PENDING, journal, 0o600, None)
        try:
            _copy(app, new, previous, expected, stamps)
        except Exception:
            recover(root)
            raise


def _finish(root, rollback):
    with _directory(root) as app:
        try:
            os.stat(_UPDATES, dir_fd=app, follow_symlinks=False)
        except FileNotFoundError:
            return False
        with _directory(_UPDATES, app) as updates:
            if _stamp(updates, _PENDING) is None:
                return False
            data, stamp = _read(updates, _PENDING)
            record = json.loads(data)
            _check(isinstance(record, list) and len(record) == 3)
            transaction, previous, expected = record
            _validate(transaction, previous, expected)
            if rollback:
                with _directory(transaction, updates) as stage, _directory("previous", stage) as old:
                    _verify(old, previous)
                    stamps = _verify(app, previous, expected)
                    _copy(app, old, expected, previous, stamps)
            else:
                _verify(app, expected)
            _check(stamp == _stamp(updates, _PENDING))
            os.unlink(_PENDING, dir_fd=updates)
            os.fsync(updates)
            return True


def recover(root: Path) -> bool:
    return _finish(root, True)


def confirm(root: Path):
    _finish(root, False)
