"""Reviewed recovery operations for one verified Command Center library."""

from contextlib import ExitStack
from dataclasses import dataclass
import re
import secrets
import subprocess
from threading import Thread
import time
from weakref import WeakKeyDictionary

from scan.receive import library_lock
import scan_library
import storage_manager as manager


Problem = manager.Problem
_TTL = 300
_PHASES = {"before": "before the move", "after": "after the move",
           "current": "current external files", "backup": "current external files"}
_EXPIRED = "This recovery review is unavailable or expired. Refresh and review it again."
_CHANGED = "The recovery source or library changed. Refresh and review it again."
_BUSY = "Another storage operation is running. Wait for it to finish."
_reviews = WeakKeyDictionary()


def _engine():
    import storage_recovery
    return storage_recovery


@dataclass(frozen=True)
class Review:
    token: str
    expires: float
    pin: str
    key: str
    phase: str
    snapshot: dict


def invalidate(storage):
    """Called under the shared manager guard on a refresh or new move review."""
    _reviews.pop(storage, None)


def _require(condition, message=_CHANGED):
    if not condition:
        raise Problem(message)


def listing(storage):
    try:
        storage.check()
        _require(storage.standard, "Open the original library to review recovery options.")
        scan_library.validate_database(storage.database)
        entries = _engine().entries(storage)
        storage.check()
        with manager._guard:
            job = manager._jobs.get(storage)
            return dict(entries=entries, busy=manager._active is not None, job=job.copy() if job else None)
    except Problem:
        raise
    except Exception:
        raise Problem("Couldn’t read recovery options. Check the library drive and refresh.") from None


def _snapshot(storage, pin, key, phase):
    value = _engine().review(storage, pin, key, phase)
    _require(value["phase"] == phase and isinstance(value["stamp"], str) and value["stamp"])
    for field in ("bytes", "files", "repos"):
        if field != "repos" or value[field] is not None:
            _require(type(value[field]) is int and value[field] >= 0)
    for field in ("name", "drive"):
        _require(isinstance(value[field], str) and value[field] and value[field].isprintable())
    parts = value["name"].split("/")
    _require(1 <= len(parts) <= 3 and manager.usage._date_name(parts[0])
             and all(part and part not in (".", "..") for part in parts) and "/" not in value["drive"])
    return {field: value[field] for field in ("name", "drive", "bytes", "files", "repos", "phase", "stamp")}


def _plan(storage, pin, key, phase):
    _require(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{24}", key)
             and isinstance(phase, str) and phase in _PHASES, "Choose an available recovery option.")
    # Refresh, a competing move, or another review invalidates even an in-flight plan.
    pending = object()
    with manager._guard:
        _require(manager._active is None, _BUSY)
        manager._plans.pop(storage, None)
        _reviews[storage] = pending
    snapshot = _snapshot(storage, pin, key, phase)
    manager._verify(storage, pin)
    review = Review(secrets.token_hex(32), time.monotonic() + _TTL, pin, key, phase, snapshot)
    with manager._guard:
        _require(manager._active is None and _reviews.get(storage) is pending, _EXPIRED)
        _reviews[storage] = review
    return dict(token=review.token, **{k: v for k, v in snapshot.items() if k != "stamp"})


def _confirm(review):
    # Pass the summary as data. No drive or folder name enters the script.
    script = """
    on run argv
        activate
        set choice to item 1 of argv
        set response to display dialog (item 2 of argv) with title "Command Center" buttons {"Cancel", choice} default button "Cancel" cancel button "Cancel" with icon caution giving up after 120
        if not (gave up of response) and (button returned of response is choice) then return "Confirmed"
    end run
    """
    data = review.snapshot
    files = "file" if data["files"] == 1 else "files"
    summary = f'{data["name"]}\n{data["files"]:,} {files} · {data["bytes"]:,} bytes'
    if review.phase == "backup":
        button = "Save Checkpoint"
        message = (f'Save a checkpoint on {data["drive"]}?\n\n{summary}\n\n'
                   "Command Center will save a copy of the current external files. "
                   "The working folder and its link will stay in place.")
    else:
        button = "Restore"
        message = (f'Restore to the original location on this Mac?\n\n{summary}\n'
                   f'Source on {data["drive"]} · {_PHASES[review.phase]}\n\n'
                   "A verified local folder will replace the link. The external files, "
                   "including any newer versions, will remain separate and unchanged.")
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", script, button, message],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=135)
    except (OSError, subprocess.SubprocessError):
        raise Problem("Mac confirmation was unavailable. Nothing was started.") from None
    _require(result.returncode == 0 and result.stdout.strip() == b"Confirmed",
             "Recovery cancelled or not confirmed. Nothing was started.")


def _worker(storage, review, job, hold):
    def notify(phase):
        with manager._guard:
            job["phase"] = phase

    errors = []
    try:
        with hold:
            manager._verify(storage, review.pin)
            size = _engine().execute(storage, review.pin, review.key, review.phase,
                                     review.snapshot["stamp"], notify)
            with manager._guard:
                job.update(completed=1, bytes=size)
    except Problem as exc:
        errors.append(str(exc))
    except Exception:
        errors.append("Recovery stopped. Refresh and check the folder before trying again.")
    finally:
        with manager._guard:
            try:
                manager.usage.report(storage, refresh=True)
            except Exception:
                errors.append("Reconnect the library drive and refresh to verify the results.")
            job.update(state="finished" if job["completed"] else "failed", phase="", current="", errors=errors)
            manager._active = None


def _recover(storage, pin, token):
    with manager._guard:
        _require(manager._active is None, _BUSY)
        review = _reviews.get(storage)
        _require(isinstance(review, Review) and review.pin == pin and isinstance(token, str)
                 and token.isascii() and secrets.compare_digest(token, review.token), _EXPIRED)
        invalidate(storage)  # Never replay a cancelled, interrupted, or previously approved action.
        _require(time.monotonic() < review.expires, _EXPIRED)
        manager._plans.pop(storage, None)
        manager._jobs.pop(storage, None)
        manager._active = storage
    hold = ExitStack()
    try:
        try:
            hold.enter_context(library_lock(storage.database.parent / "library-scan"))
        except BlockingIOError:
            raise Problem("A sync or storage operation is running. Wait for it to finish, then review again.") from None
        _confirm(review)
        manager._verify(storage, pin)
        _require(time.monotonic() < review.expires, _EXPIRED)
        _require(_snapshot(storage, pin, review.key, review.phase) == review.snapshot)
        _require(time.monotonic() < review.expires, _EXPIRED)
        kind = "backup" if review.phase == "backup" else "restore"
        job = dict(kind=kind, state="running", phase="Verifying the selected files",
                   current=review.snapshot["name"], count=1, completed=0, bytes=0, errors=[])
        with manager._guard:
            manager._jobs[storage] = job
            Thread(target=_worker, args=(storage, review, job, hold),
                   name="Reviewed storage recovery", daemon=False).start()
            return job.copy()
    except BaseException:
        try:
            hold.close()
        finally:
            with manager._guard:
                manager._active = None
                manager._jobs.pop(storage, None)
        raise


def action(storage, action, payload):
    fields = {"recovery-reveal": {"workspace", "id"}, "recovery-plan": {"workspace", "id", "phase"}, "recover": {"workspace", "token"}}
    _require(isinstance(action, str) and action in fields and isinstance(payload, dict)
             and set(payload) == fields[action], "Use the storage controls to review a recovery option.")
    pin = payload["workspace"]
    try:
        manager._verify(storage, pin)
        if action == "recovery-reveal":
            return _engine().reveal(storage, pin, payload["id"])
        if action == "recovery-plan":
            return _plan(storage, pin, payload["id"], payload["phase"])
        return _recover(storage, pin, payload["token"])
    except Problem:
        raise
    except Exception:
        raise Problem("Couldn’t verify the recovery request. Check the library drive and refresh.") from None
