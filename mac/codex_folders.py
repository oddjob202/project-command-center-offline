"""Local Codex folder registry, explicit native handoffs, and GitHub links."""

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
from threading import Lock
from unicodedata import normalize
from uuid import uuid4


DEFAULT_ROOT = Path.home() / "Documents/Project Command Center Projects"
CODEX_CLI = next(
    (root / name / "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
     for root in (Path("/Applications"), Path.home() / "Applications")
     for name in ("ChatGPT.app", "Codex.app")
     if (root / name / "Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex").is_file()),
    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
)
DESKTOP_FOLDERS = json.loads(Path(__file__).with_name("desktop-folders.json").read_text(encoding="utf-8"))
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
GITHUB_REPOSITORY = re.compile(
    r"https://github\.com/([a-z0-9][a-z0-9-]{0,38})/([a-z0-9_.-]{1,100})/?", re.I | re.ASCII
)
FOLDER_PICKER = """try
    activate
    set selectedFolder to choose folder with prompt "Choose a folder to add to Command Center."
    return POSIX path of selectedFolder
on error number -128
    return ""
end try"""
PICKER_LOCK = Lock()


class FolderError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def prepare(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS codex_folders (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            github TEXT,
            device INTEGER,
            inode INTEGER,
            hidden INTEGER NOT NULL DEFAULT 0
        )
    """)
    db.executemany(
        "INSERT OR IGNORE INTO codex_folders(id,name,path,github) VALUES (:id,:name,:path,:github)",
        DESKTOP_FOLDERS,
    )


def get(db, folder_id):
    if not isinstance(folder_id, str) or len(folder_id) > 60:
        raise FolderError(404, "Codex folder unavailable.")
    folder = db.execute("SELECT * FROM codex_folders WHERE id=? AND hidden=0", (folder_id,)).fetchone()
    if folder is None:
        raise FolderError(404, "Codex folder unavailable.")
    return folder


def disk_state(folder):
    try:
        descriptor = os.open(folder["path"], DIRECTORY_FLAGS)
    except OSError:
        return "unavailable"
    try:
        info = os.fstat(descriptor)
        if folder["inode"] is not None and (info.st_dev, info.st_ino) != (folder["device"], folder["inode"]):
            return "unavailable"
        with os.scandir(descriptor) as entries:
            return "empty" if next(entries, None) is None else "populated"
    except OSError:
        return "unavailable"
    finally:
        os.close(descriptor)


def summary(folder, root):
    managed = folder["inode"] is not None
    state = disk_state(folder)
    return {
        **{field: folder[field] for field in ("id", "name", "path", "github")},
        "state": state,
        "managed": managed,
        "removable": state == "empty" and (not managed or Path(folder["path"]).parent == root),
    }


def listing(db, root):
    return [
        summary(row, root)
        for row in db.execute("SELECT * FROM codex_folders WHERE hidden=0 ORDER BY name COLLATE NOCASE, id")
    ]


def choose_folder(*, library=False, existing=False):
    if not PICKER_LOCK.acquire(blocking=False):
        raise FolderError(409, "A folder picker is already open on this Mac.")
    script = FOLDER_PICKER
    if existing:
        script = script.replace("Choose a folder to add to Command Center.",
                                "Open a Command Center library. Select the folder containing Launch.command and data.")
    elif library:
        script = script.replace("Choose a folder to add to Command Center.",
                                "Choose where to create your new library folder.")
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            check=True, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8",
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise FolderError(503, "The macOS folder picker could not finish. Please try again.") from error
    finally:
        PICKER_LOCK.release()
    return result.stdout.rstrip("\r\n")


def attach(db, value):
    if not isinstance(value, str) or not value or len(value) > 4096 or "\x00" in value:
        raise FolderError(400, "Enter an absolute path to an existing folder.")
    try:
        requested = Path(value).expanduser()
        if not requested.is_absolute():
            raise FolderError(400, "Enter an absolute path to an existing folder.")
        path = requested.resolve(strict=True)
        info = path.stat()
    except (OSError, RuntimeError, ValueError) as error:
        raise FolderError(404, "The selected folder is unavailable.") from error
    if not stat.S_ISDIR(info.st_mode):
        raise FolderError(400, "Choose a folder.")

    identity = (info.st_dev, info.st_ino)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    for row in db.execute("SELECT * FROM codex_folders"):
        if row["path"] != str(path):
            try:
                registered = os.stat(row["path"])
            except OSError:
                continue
            if (registered.st_dev, registered.st_ino) != identity:
                continue
        if row["inode"] is not None and (row["device"], row["inode"]) != identity:
            raise FolderError(409, "Command Center already has a listing for a different directory at this location.")
        if row["hidden"]:
            db.execute("UPDATE codex_folders SET hidden=0 WHERE id=?", (row["id"],))
        return {"id": row["id"], "already_listed": not row["hidden"]}

    folder_id = str(uuid4())
    db.execute("INSERT INTO codex_folders(id,name,path) VALUES (?,?,?)", (folder_id, path.name or str(path), str(path)))
    return {"id": folder_id, "already_listed": False}


def folder_name(value):
    name = normalize("NFC", value).strip() if isinstance(value, str) else ""
    if (
        not name or len(name) > 80 or name.startswith(".")
        or len(name.encode("utf-8", errors="replace")) > 240
        or not re.fullmatch(r"[\w .()&'\-]+", name)
    ):
        raise FolderError(400, "Use 1–80 letters, numbers, spaces, or simple punctuation for the folder name.")
    return name


@contextmanager
def root_directory(root, *, create=False):
    try:
        if create:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(root, DIRECTORY_FLAGS)
    except OSError as error:
        raise FolderError(409, "The Command Center projects folder is unavailable.") from error
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def create(db, root, value):
    name = folder_name(value)
    folder_id = str(uuid4())
    path = root / name
    db.execute("BEGIN IMMEDIATE")
    with root_directory(root, create=True) as descriptor:
        try:
            os.mkdir(name, mode=0o700, dir_fd=descriptor)
        except FileExistsError as error:
            raise FolderError(409, "A folder with that name already exists.") from error
        info = None
        try:
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode):
                raise FolderError(409, "The new folder was replaced during creation.")
            db.execute(
                "INSERT INTO codex_folders(id,name,path,device,inode) VALUES (?,?,?,?,?)",
                (folder_id, name, str(path), info.st_dev, info.st_ino),
            )
            db.commit()
        except (OSError, sqlite3.Error):
            try:
                current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if info is not None and (current.st_dev, current.st_ino) == (info.st_dev, info.st_ino):
                    os.rmdir(name, dir_fd=descriptor)
            except OSError:
                # Leave the directory in place if another process already started using it.
                pass
            raise
    return {"id": folder_id}


def remove(db, root, folder_id):
    db.execute("BEGIN IMMEDIATE")
    folder = get(db, folder_id)
    state = disk_state(folder)
    if state == "populated":
        raise FolderError(409, "This folder contains files or subfolders. Only empty folders can be removed.")
    if state != "empty":
        raise FolderError(409, "This folder is unavailable or has been replaced.")

    if folder["inode"] is None:
        db.execute("UPDATE codex_folders SET hidden=1 WHERE id=?", (folder_id,))
        return

    path = Path(folder["path"])
    if path.parent != root:
        raise FolderError(409, "This folder is outside the current Command Center projects folder.")

    with root_directory(root) as descriptor:
        try:
            info = os.stat(path.name, dir_fd=descriptor, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (folder["device"], folder["inode"]):
                raise FolderError(409, "This folder has been replaced since it was created.")
            db.execute("DELETE FROM codex_folders WHERE id=?", (folder_id,))
            os.rmdir(path.name, dir_fd=descriptor)
        except OSError as error:
            if error.errno in (errno.ENOTEMPTY, errno.EEXIST):
                raise FolderError(409, "This folder now contains files or subfolders.") from error
            raise FolderError(409, "The empty folder could not be removed.") from error


def link_repository(db, folder_id, value):
    folder = get(db, folder_id)
    if not isinstance(value, str) or len(value) > 200:
        raise FolderError(400, "Enter a GitHub repository URL.")
    url = value.strip()
    if url:
        match = GITHUB_REPOSITORY.fullmatch(url)
        if not match:
            raise FolderError(400, "Use a repository URL such as https://github.com/owner/repository.")
        owner, repo = match.groups()
        repo = repo.removesuffix(".git")
        if repo in ("", ".", ".."):
            raise FolderError(400, "Enter a GitHub repository URL.")
        url = f"https://github.com/{owner}/{repo}"
    changed = db.execute(
        "UPDATE codex_folders SET github=? WHERE id=? AND hidden=0", (url or None, folder["id"])
    ).rowcount
    if not changed:
        raise FolderError(404, "Codex folder unavailable.")


def open_folder(db, folder_id, application):
    folder = get(db, folder_id)
    if application not in ("finder", "codex"):
        raise FolderError(400, "Choose Finder or Codex.")
    if disk_state(folder) == "unavailable":
        raise FolderError(404, "The project folder is unavailable.")
    if application == "codex":
        if not CODEX_CLI.is_file() or not os.access(CODEX_CLI, os.X_OK):
            raise FolderError(503, "The installed Codex CLI is unavailable.")
        command = [str(CODEX_CLI), "app", folder["path"]]
    else:
        command = ["/usr/bin/open", "-a", "Finder", folder["path"]]
    try:
        subprocess.run(command, check=True, timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as error:
        name = "Codex" if application == "codex" else "Finder"
        raise FolderError(503, f"{name} could not open this folder.") from error
