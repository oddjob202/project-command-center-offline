"""Create or open an independent Mac library at a location chosen in Finder."""

import os
from pathlib import Path
from secrets import token_urlsafe
import sqlite3
import stat
import subprocess
from threading import Lock
from unicodedata import category

import codex_folders
from codex_folders import FolderError
import image_library
from library_files import blank_files
import store


def display_path(path):
    home = Path.home()
    return str(Path("~") / path.relative_to(home)) if path.is_relative_to(home) else str(path)


def reveal(path):
    try:
        subprocess.run(["/usr/bin/open", "-R", str(path)], check=True, timeout=8,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as error:
        raise FolderError(503, "Finder could not show this file. Open the folder manually.") from error


def create_library(parent, name):
    if (not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 80
            or name.startswith(".") or any(c in "/:\\" or category(c) in ("Cc", "Cf", "Cs") for c in name)
            or len(os.fsencode(name)) > 255):
        raise FolderError(400, "Choose a simple folder name without slashes, colons or a leading dot.")
    try:
        files = blank_files(store.APP)
    except (OSError, ValueError, RuntimeError) as error:
        raise FolderError(409, "This installation needs the complete blank Mac app to create a library.") from error
    root = parent / name
    try:
        root.mkdir(mode=0o700)
    except FileExistsError as error:
        raise FolderError(409, "That name already exists. Choose another name or folder.") from error
    except OSError as error:
        raise FolderError(400, "Choose a writable folder on your Mac.") from error
    try:
        if root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid():
            raise FolderError(400, "Choose a disk that supports private Mac folders.")
        # Write only the approved application files. Publish the launcher last.
        launcher = files.pop("Launch.command")
        for relative, content in files.items():
            dest = root / relative
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            with dest.open("xb") as output:
                output.write(content)
        db = root / "data" / "workspace.sqlite3"
        store.prepare(db)
        with store.connection(db) as connection:
            store.rename_workspace(connection, name)
        launch = root / "Launch.command"
        with launch.open("xb") as output:
            output.write(launcher)
        launch.chmod(0o700)
        return launch
    except (OSError, sqlite3.Error, ValueError) as error:
        raise FolderError(500, "Creation stopped. Check the incomplete new folder and available disk space.") from error


def file_identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino


def existing_library(folder):
    """Recognize an existing Mac library without running its launcher or creating a database."""
    try:
        root = Path(folder).resolve(strict=True)
        database = root / "data" / "workspace.sqlite3"
        for item in (root / "Launch.command", root / "SCAN-WITH-CODEX.md", database):
            if not item.is_file() or item.resolve(strict=True) != item:
                raise FolderError(400, "Select the library folder that contains both Launch.command and the data folder.")
        info = database.stat()
        if info.st_mode & 0o077 or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise FolderError(409, "Choose a private library on a drive that supports Mac file permissions.")
        selected = Storage(database, root)
        with store.connection(database.as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != store.APP_ID:
                raise FolderError(400, "That folder contains a different kind of database.")
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"conversations", "local_projects", "workspace_settings", "codex_folders", "notes"} <= tables:
                raise FolderError(409, "This library is incomplete. Choose a complete Mac library folder.")
        return selected
    except (OSError, RuntimeError, sqlite3.Error) as error:
        raise FolderError(409, "Couldn’t read that library. Check the drive and select the folder containing Launch.command.") from error


class Libraries:
    """A browser tab names one Finder-approved library for this launch only."""

    def __init__(self, database):
        self.opened = {"": Storage(database)}
        self.lock = Lock()

    def pick(self):
        folder = codex_folders.choose_folder(existing=True)
        if not folder:
            return {"cancelled": True}
        return {"library": self.register(existing_library(folder))}

    def register(self, selected):
        with self.lock:
            for key, library in self.opened.items():
                if library.database == selected.database and library.identity == selected.identity:
                    return key
            key = token_urlsafe(18)
            self.opened[key] = selected
            return key

    def create(self, current, choice, name, *, review=False):
        launcher = current.create(choice, name)
        key = self.register(existing_library(launcher.parent))
        shown = False
        if not review:
            try:
                reveal(launcher)
                shown = True
            except FolderError:
                pass
        return {"launcher": display_path(launcher), "shown": shown, "library": key}

    def get(self, key):
        with self.lock:
            library = self.opened.get(key)
        if library is None:
            raise FolderError(409, "This library link has expired. Open the library again from Storage.")
        library.check()
        return library


class Storage:
    """One library and its pending Finder selection for creating another library."""

    def __init__(self, database, root=None):
        self.database = database
        self.selected_root = root
        self.identity = file_identity(database)
        self.images_ready = False
        self.pending = None
        self.discovery_choices = {}
        self.lock = Lock()

    @property
    def root(self):
        return self.selected_root or store.APP

    @property
    def standard(self):
        return self.database == self.root / "data" / "workspace.sqlite3"

    def check(self):
        try:
            if file_identity(self.database) == self.identity and not self.database.is_symlink():
                return
        except OSError:
            pass
        raise FolderError(409, "The library is unavailable or has changed. Reconnect the drive and open the library again.")

    def connection(self):
        self.check()
        # A disconnected external disk must never turn into a new empty library.
        return store.connection(self.database.as_uri() + "?mode=rw", uri=True)

    def prepare_images(self):
        with self.lock:
            if not self.images_ready:
                with self.connection() as db:
                    image_library.prepare(db, None)
                self.images_ready = True

    def choose(self):
        selected = codex_folders.choose_folder(library=True)
        if not selected:
            return {"cancelled": True}
        try:
            parent = Path(selected).resolve(strict=True)
            info = parent.stat()
        except (OSError, RuntimeError) as error:
            raise FolderError(400, "Select an available folder.") from error
        if (not stat.S_ISDIR(info.st_mode) or parent.is_relative_to(store.APP)
                or parent.is_relative_to(self.database.parent)
                or any((p / "SCAN-WITH-CODEX.md").is_file() for p in [parent, *parent.parents])):
            raise FolderError(400, "Choose a folder outside an existing Command Center library.")
        ticket = token_urlsafe(24)
        with self.lock:
            self.pending = (ticket, parent, info.st_dev, info.st_ino)
        return {"choice": ticket, "parent": display_path(parent)}

    def create(self, choice, name):
        with self.lock:
            if not self.pending or choice != self.pending[0]:
                raise FolderError(409, "Choose the destination in Finder again.")
            _, parent, device, inode = self.pending
            try:
                info = parent.lstat()
                if (not stat.S_ISDIR(info.st_mode) or parent.resolve(strict=True) != parent
                        or (info.st_dev, info.st_ino) != (device, inode)):
                    raise FolderError(409, "The selected folder changed. Choose it again.")
            except (OSError, RuntimeError) as error:
                raise FolderError(409, "The selected folder is unavailable. Choose it again.") from error
            launcher = create_library(parent, name)
            self.pending = None
        return launcher
