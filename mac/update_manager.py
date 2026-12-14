"""Schedule public release checks separately from library data and installation."""

import json
import os
from pathlib import Path
import secrets
from threading import Condition, Thread
from time import time

import library_files
import update_feed


class Problem(ValueError):
    """A message safe to show in the local app."""


_FILE = "update-settings.json"
_FORMAT = "command-center-updates-1"
_DAY = 24 * 60 * 60
_RETRY = 60 * 60
_SETTINGS_ERROR = "Couldn’t verify the private update settings. Check the library drive and reopen Command Center."
_BUSY = "An update operation is already in progress."
_INVALID = "Invalid update request."


def _read(folder):
    try:
        info = os.stat(_FILE, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    if info.st_size > 2048:
        raise Problem(_SETTINGS_ERROR)
    raw, stamp = library_files.read_regular(folder, _FILE, private_size=info.st_size)
    data = json.loads(raw, object_pairs_hook=library_files._unique)
    if (not isinstance(data, dict) or set(data) != {"format", "automatic", "checked", "latest"}
            or data["format"] != _FORMAT or type(data["automatic"]) is not bool
            or (data["checked"] is not None and
                (type(data["checked"]) is not int or not 0 <= data["checked"] < 2 ** 53))):
        raise Problem(_SETTINGS_ERROR)
    # An offer from a previous build can already be installed. Never trust
    # cached URLs, files or release metadata. download() verifies the live tag.
    if data["latest"] is not None and not update_feed._newer(data["latest"]):
        data["latest"] = None
    return data, stamp


class Manager:
    def __init__(self, database: Path, install=None):
        self._folder = Path(database).parent
        self._install = install
        self._lock = Condition()
        self._closed = self._started = self._working = False
        self._retry = 0
        self._directory = self._stamp = None
        self._status = dict(version=update_feed.VERSION, state="idle", automatic=True,
                            checked=None, latest=None, error=None)
        try:
            with library_files.directory(self._folder) as folder:
                saved, self._stamp = _read(folder)
                self._directory = os.fstat(folder)
            if saved:
                self._status.update(automatic=saved["automatic"], latest=saved["latest"],
                                    checked=saved["checked"], state="available" if saved["latest"] else "idle")
        except (OSError, ValueError, RecursionError):
            # An unavailable or foreign file could hide an opt-out. Fail closed.
            self._status.update(state="error", automatic=False, error=_SETTINGS_ERROR)

    def _save(self, status):
        data = json.dumps(dict(format=_FORMAT, automatic=status["automatic"],
                               checked=status["checked"], latest=status["latest"])).encode()
        try:
            with library_files.directory(self._folder) as folder:
                if self._directory is None or not os.path.samestat(self._directory, os.fstat(folder)):
                    raise Problem(_SETTINGS_ERROR)
                temp = "." + secrets.token_hex(16) + ".tmp"
                flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY
                fd = os.open(temp, flags, 0o600, dir_fd=folder)
                created = os.fstat(fd)
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    info = os.stat(temp, dir_fd=folder, follow_symlinks=False)
                    if not os.path.samestat(created, info) or info.st_nlink != 1 or _read(folder)[1] != self._stamp:
                        raise Problem(_SETTINGS_ERROR)
                    if self._stamp is None:
                        os.link(temp, _FILE, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
                        os.unlink(temp, dir_fd=folder)
                    else:
                        os.replace(temp, _FILE, src_dir_fd=folder, dst_dir_fd=folder)
                    self._stamp = _read(folder)[1]
                finally:
                    try:
                        if os.path.samestat(created, os.stat(temp, dir_fd=folder, follow_symlinks=False)):
                            os.unlink(temp, dir_fd=folder)
                    except FileNotFoundError:
                        pass
        except (OSError, ValueError, RecursionError):
            raise Problem(_SETTINGS_ERROR) from None

    def status(self):
        with self._lock:
            return self._status.copy()

    def start(self):
        with self._lock:
            if self._started or self._closed or os.environ.get("CC_NO_UPDATE_CHECK") == "1":
                return
            self._started = True
            Thread(target=self._schedule, daemon=True, name="update-scheduler").start()

    def close(self):
        with self._lock:
            self._closed = True
            self._lock.notify_all()

    def _schedule(self):
        with self._lock:
            while not self._closed:
                if not self._status["automatic"] or self._working or self._status["state"] == "restarting":
                    self._lock.wait()
                    continue
                now = time()
                last = self._status["checked"]
                due = self._retry or (last + _DAY if last is not None and last <= now else 0)
                if due > now:
                    self._lock.wait(min(due - now, _DAY))
                else:
                    self._queue()

    def post(self, action, payload):
        with self._lock:
            if self._closed:
                raise Problem("Command Center is shutting down.")
            if type(payload) is not dict:
                raise Problem(_INVALID)
            if self._status["state"] == "restarting":
                raise Problem(_BUSY)
            if action == "settings" and set(payload) == {"automatic"} and type(payload["automatic"]) is bool:
                if self._status["state"] == "installing":
                    raise Problem(_BUSY)
                updated = dict(self._status, automatic=payload["automatic"])
                self._save(updated)
                self._status = updated
                self._lock.notify_all()
            elif self._working:
                raise Problem(_BUSY)
            elif action == "check" and not payload:
                self._queue()
            elif action == "install" and set(payload) == {"version"}:
                if self._install is None:
                    raise Problem("Use the standard Command Center launcher to install updates.")
                version = payload["version"]
                if not isinstance(version, str) or version != self._status["latest"]:
                    raise Problem("Check for updates and select the available version.")
                self._queue(version)
            else:
                raise Problem(_INVALID)
            return self._status.copy()

    def _queue(self, version=None):
        self._working = True
        self._status.update(state="installing" if version else "checking", error=None)
        Thread(target=self._run, args=(version,), daemon=True, name="update-worker").start()

    def _run(self, version):
        error = None
        try:
            if version is None:
                latest = update_feed.latest()
                if latest is not None and not update_feed._newer(latest):
                    latest = None
            else:
                archive = update_feed.download(version)
                with self._lock:
                    proceed = not self._closed and self._status["state"] == "installing"
                if proceed:
                    self._install(version, archive)
        except update_feed.Problem as exc:
            error = str(exc)
        except Exception:
            error = "Couldn’t install the update." if version else "Couldn’t check for updates."

        with self._lock:
            self._working = False
            self._lock.notify_all()
            # The restart coordinator may already have reported a rollback.
            if self._closed or self._status["state"] == "error":
                return
            if error is not None:
                self.failed(error)
            elif version is not None:
                self._status.update(state="restarting")
            else:
                updated = dict(self._status, state="available" if latest else "idle",
                               checked=int(time()), latest=latest)
                try:
                    self._save(updated)
                except Problem as exc:
                    self.failed(str(exc))
                else:
                    self._status = updated
                    self._retry = 0

    def failed(self, message):
        """Report a safe error from the installer, including a failed restart."""
        with self._lock:
            self._status.update(state="error", error=message)
            self._retry = time() + _RETRY
            self._lock.notify_all()
