"""The Mac package and New library use the same list of clean app files."""

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import stat

import appearance

FILES = (
    "update_boot.py", "update_feed.py", "update_manager.py", "update_install.py",
    "update-key.pem", "update-manifest.json", "static/updates.js", "static/updates.css",
    "START HERE.txt", "SETUP.md", "SETUP-PROMPT.txt", "Visual Setup Guide.html", "share_package.py", "static/share.css",
    "mac/main.swift", "mac/LibraryService.swift", "mac/build.sh", "mac/icon-build.sh", "mac/icon/render.swift",
    "storage_inventory.py", "storage_transfer.py", "storage_metadata.py", "storage_manager.py",
    "storage_git.py", "storage_recovery.py", "storage_recovery_api.py", "static/recovery.js",
    "static/storage-manager.js", "static/storage-manager.css",
    "resume.py", "static/resume.js",
    "CHATGPT-PROJECTS.md", "project_sync.py", "scan/projects.js", "static/project-sync.js",
    "Launch.command", "README.md", "SCAN-WITH-CODEX.md",
    "library_files.py", "library_storage.py", "static/guide.html",
    "appearance.py", "appearance-themes.json", "catalog.json", "codex-snapshot.json",
    "codex_folders.py", "codex_desktop.py", "scan/codex-folders.js", "command_center.py",
    "desktop-folders.json", "discovery.py", "image_library.py",
    "image_zip.py", "imports.py", "scan_library.py", "store.py",
    "scan/collect-chatgpt.js", "scan/receive.py", "static/app.js", "static/index.html", "static/share.js", "static/discovery.js",
    "static/theme.css", "static/appearance.css", "static/appearance.js",
    *(f"static/{name}" for name in appearance.ARTWORK_FILES.values()),
    "guide/start.jpg", "guide/scan.jpg", "guide/inbox.jpg",
)
EMPTY = {
    "catalog.json": {"collections": [["workspace", "Workspace"]], "projects": [], "featured": []},
    "desktop-folders.json": [],
    "codex-snapshot.json": {"as_of": None, "threads": []},
}


@contextmanager
def directory(path, parent=None):
    """Walk real directories from the filesystem root or a pinned directory."""
    path = Path(path)
    if ".." in path.parts or path.is_absolute() != (parent is None):
        raise ValueError("Unexpected installation path.")
    with ExitStack() as stack:
        fd = parent
        for component in path.parts:
            fd = os.open(component, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def _stamp(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected an unlinked regular file.")
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_regular(parent, name, *, private_size=None):
    """Read one regular file, rejecting substitutions before and during the read."""
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("Expected a file name.")
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    stamp = _stamp(info)
    if private_size is not None and (info.st_size != private_size or info.st_uid != os.getuid()
                                     or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("Expected a private ZIP.")
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent), "rb") as source:
        if _stamp(os.fstat(source.fileno())) != stamp:
            raise ValueError("File changed before reading.")
        data = source.read(info.st_size + 1)
        if len(data) != info.st_size or _stamp(os.fstat(source.fileno())) != stamp:
            raise ValueError("File changed during reading.")
    if _stamp(os.stat(name, dir_fd=parent, follow_symlinks=False)) != stamp:
        raise ValueError("File replaced during reading.")
    return data, stamp


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field in a blank workspace.")
    return obj


@contextmanager
def clean_source(app):
    """Keep the installation pinned and recheck all members after packaging."""
    files, stamps = {}, {}
    with directory(app) as root:
        for name in FILES:
            path = Path(name)
            with directory(path.parent, root) as parent:
                data, stamps[name] = read_regular(parent, path.name)
            if name in EMPTY and json.loads(data, object_pairs_hook=_unique) != EMPTY[name]:
                raise ValueError("Expected an empty workspace.")
            if any(b"/" + part + b"/" in data for part in (b"Users", b"Volumes", b"private/var")):
                raise ValueError("Unexpected local path in an app file.")
            files[name] = data
        yield files
        with directory(app) as check:
            if not os.path.samestat(os.fstat(root), os.fstat(check)):
                raise ValueError("Installation changed during packaging.")
            for name, stamp in stamps.items():
                path = Path(name)
                with directory(path.parent, check) as parent:
                    if _stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) != stamp:
                        raise ValueError("App files changed during packaging.")


def blank_files(app):
    with clean_source(app) as files:
        return files
