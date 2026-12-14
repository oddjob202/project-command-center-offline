"""Local, reproducible blank Mac packages. Never copy a library directory."""

import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import secrets
import stat
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import library_files


class Problem(ValueError):
    """Only these messages may be shown to a local client."""


_ROOT = "Command Center for Mac"
_EXECUTABLE = {"Launch.command", "mac/build.sh", "mac/icon-build.sh"}
_GUARD = Lock()
_INVALID = "Choose a verified blank ZIP from this installation."
_CONFLICT = "The saved ZIP is unavailable or different. Check the Share folder and create a fresh copy."


def _archive(files):
    names = library_files.FILES
    if len(files) != len(names) or set(files) != set(names):
        raise Problem("The blank app file list is incomplete.")
    output = BytesIO()
    with ZipFile(output, "w") as package:
        for name in names:
            # Fresh metadata keeps local dates, permissions, xattrs and owner
            # information out of the distribution.
            member = ZipInfo(_ROOT + "/" + name)
            member.create_system = 3
            mode = 0o700 if name in _EXECUTABLE else 0o600
            member.external_attr = (stat.S_IFREG | mode) << 16
            package.writestr(member, files[name], compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(output, "r") as package:
        if package.namelist() != [_ROOT + "/" + n for n in names] or any(
                package.read(_ROOT + "/" + n) != files[n] for n in names):
            raise Problem("The blank ZIP failed verification.")
    return output.getvalue()


def _publish(folder, name, data):
    """Publish only a complete file and never replace a conflicting entry."""
    temp = "." + secrets.token_hex(16) + ".tmp"
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if not os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)):
            raise Problem(_CONFLICT)
        os.link(temp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    finally:
        if os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)):
            os.unlink(temp, dir_fd=folder)


def _private(folder, root):
    info = os.fstat(folder)
    if (info.st_uid != os.getuid() or info.st_dev != os.fstat(root).st_dev
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise Problem("The Share folder must be private and on the library drive.")
    return info


def _verified(app, digest, *, create=False):
    if not create and not (isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)):
        raise Problem(_INVALID)
    try:
        with _GUARD, library_files.directory(app) as root:
            # Rebuild in memory even for downloads. A supplied checksum by
            # itself cannot authorize reading a different file from disk.
            with library_files.clean_source(app) as files:
                prompt = files["SETUP-PROMPT.txt"].decode("utf-8").strip()
                if not prompt:
                    raise Problem("The setup prompt is missing.")
                expected = _archive(files)
            actual = hashlib.sha256(expected).hexdigest()
            if not create and actual != digest:
                raise Problem(_INVALID)
            name = "Command-Center-Blank-Mac-" + actual[:16] + ".zip"
            if create:
                try:
                    os.mkdir("Share", 0o700, dir_fd=root)
                except FileExistsError:
                    pass
            with library_files.directory("Share", root) as folder:
                original = _private(folder, root)
                try:
                    os.stat(name, dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
                    if not create:
                        raise Problem(_CONFLICT) from None
                    _publish(folder, name, expected)
                saved, _ = library_files.read_regular(folder, name, private_size=len(expected))
                if saved != expected:
                    raise Problem(_CONFLICT)
                with library_files.directory(Path(app) / "Share") as check:
                    if not os.path.samestat(original, _private(check, root)):
                        raise Problem(_CONFLICT)
            return dict(name=name, bytes=len(saved), digest=actual, prompt=prompt), saved
    except Problem:
        raise
    except Exception:
        raise Problem("Couldn’t verify the blank ZIP. Check the app files and the private Share folder.") from None


def create(app):
    return _verified(app, None, create=True)[0]


def locate(app, digest):
    metadata, _ = _verified(app, digest)
    return Path(app) / "Share" / metadata["name"]


def download(app, digest):
    return _verified(app, digest)[1]
