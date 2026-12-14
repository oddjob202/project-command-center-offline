"""One reviewed, short-lived storage move per library and one worker per app."""

from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
from threading import Lock, Thread
import time
from weakref import WeakKeyDictionary

import library_storage
import scan_library
from scan.receive import library_lock
import storage_inventory as usage
import storage_transfer as transfer


Problem = transfer.Problem
_PLAN_TTL = 300
_guard = Lock()
_plans = WeakKeyDictionary()
_jobs = WeakKeyDictionary()
_active = None
_BUSY = "A storage operation is already in progress. Wait for it to finish."
_EXPIRED = "This review is unavailable or expired. Refresh and review the folders again."
_CHANGED = "The library or selected folders changed. Refresh and review them again."


@dataclass(frozen=True)
class Review:
    token: str
    expires: float
    pin: str
    drive: str
    destination: Path
    folders: tuple
    size: int
    chats: int


def _require(condition, message=_CHANGED):
    if not condition:
        raise Problem(message)


def _verify(storage, pin):
    _require(isinstance(pin, str) and storage.standard)
    usage._check(storage, pin)
    scan_library.verify_destination(storage.root, storage.database, pin)


def _destination(storage):
    root = transfer.external_root(storage)
    transfer.check_drive(root)
    return root


def _invalidate(storage):
    import storage_recovery_api
    _plans.pop(storage, None)
    storage_recovery_api.invalidate(storage)


def inventory(storage, *, refresh=False):
    with _guard:
        if _active is not None:
            job = _jobs.get(storage) if _active is storage else None
            return dict(state="working", progress=0, updated=None, job=job.copy() if job else None,
                        can_move=False, reason=_BUSY)
        if refresh:
            _invalidate(storage)
        result = usage.report(storage, refresh=refresh)
        job = _jobs.get(storage)
        result.update(job=job.copy() if job else None, can_move=False, reason="")
    if result["state"] == "ready":
        try:
            _destination(storage)
            result["can_move"] = True
        except Problem as exc:
            result["reason"] = str(exc)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            result["reason"] = "Couldn’t verify the destination. Check the external drive."
    return result


def _eligible(row):
    return (row.get("state") == "local" and type(row.get("bytes")) is int and row["bytes"] > 0
            and type(row.get("chats")) is int and row["chats"] >= 0 and row.get("linked") == 0
            and row.get("busy") is False and row.get("shared") is False
            and not row.get("partial") and not row.get("moved_bytes"))


def _local(path):
    info = usage._physical(path)
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
             and info.st_dev == Path.home().stat().st_dev)
    return info.st_dev, info.st_ino


def _plan(storage, pin, names):
    _require(isinstance(names, list) and names and all(
        isinstance(name, str) and usage._date_name(name) for name in names)
        and len(set(names)) == len(names), "Select one or more distinct dated work folders.")
    with _guard:
        _require(_active is None, _BUSY)
        _invalidate(storage)
        report = usage.report(storage)
    _require(report["state"] == "ready", "Wait for an up-to-date storage check, then review again.")
    rows = {row["name"]: row for row in report["folders"]}
    _require(all(_eligible(rows.get(name, {})) for name in names),
             "Select only checked, idle, unlinked work folders that are entirely on this Mac.")
    destination = _destination(storage)
    source = transfer.work_root()
    folders = []
    size = references = 0
    chats, linked = usage._references(storage, Path.home().resolve(strict=True), source, destination, set())
    _require(chats is not None and linked is not None, "Refresh the chat and linked folder counts first.")
    for name in names:
        path = source / name
        identity = _local(path)
        _require(not os.path.lexists(destination / name) and linked[name] == 0)
        transfer._unlinked(storage, path)
        measured = usage._allocated(path, device=identity[0])
        _require(measured == rows[name]["bytes"] and chats[name] == rows[name]["chats"]
                 and identity == _local(path))
        folders.append((name, identity, measured, chats[name]))
        size += measured
        references += chats[name]
    transfer._idle(*(source / name for name in names))
    required = transfer.required_space(size)
    _require(shutil.disk_usage(storage.database.parent).free > required,
             "The external drive needs more free space for the move and both backups.")
    _verify(storage, pin)
    drive = report["volumes"]["library"]["name"]
    review = Review(secrets.token_hex(32), time.monotonic() + _PLAN_TTL, pin, drive, destination,
                    tuple(folders), size, references)
    with _guard:
        _require(_active is None, _BUSY)
        current = usage.report(storage)
        _require(current["state"] == "ready" and current["updated"] == report["updated"])
        _invalidate(storage)
        _plans[storage] = review
    return dict(token=review.token, bytes=size, count=len(names), chats=references, drive=drive,
                required_bytes=required)


def _confirm(review):
    # A request on localhost is not itself proof of a human decision.
    # Only pass the summary as plain data, never interpolate it into AppleScript.
    script = """
    on run argv
        activate
        set response to display dialog (item 1 of argv) with title "Command Center" buttons {"Cancel", "Move"} default button "Cancel" cancel button "Cancel" with icon caution giving up after 120
        if not (gave up of response) and (button returned of response is "Move") then return "Move"
    end run
    """
    dates = [item[0] for item in review.folders]
    selected = ", ".join(dates[:8]) + ("…" if len(dates) > 8 else "")
    folders = "work folder" if len(dates) == 1 else "work folders"
    chats = "chat reference" if review.chats == 1 else "chat references"
    message = (f"Move {len(dates)} {folders} to {review.drive}?\n\n"
               f"{selected}\n{review.size:,} bytes · {review.chats} {chats}\n\n"
               "Command Center saves verified local backups before and after each move. "
               "The original paths will become links. Keep the drive connected to use these files. "
               "You can restore a backup from Storage → Recovery.")
    result = subprocess.run(
        ["/usr/bin/osascript", "-e", script, message], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=135)
    _require(result.returncode == 0 and result.stdout.strip() == b"Move",
             "Move cancelled or not confirmed. Nothing was moved.")


def _recheck(storage, review):
    _require(time.monotonic() < review.expires, _EXPIRED)
    _verify(storage, review.pin)
    _require(transfer.external_root(storage) == review.destination)
    for name, expected, _, _ in review.folders:
        _require(_local(transfer.work_root() / name) == expected
                 and not os.path.lexists(review.destination / name))


def _verify_selection(storage, review):
    """Check the reviewed estimates again after the native dialog and before the first copy."""
    work = transfer.work_root()
    chats, linked = usage._references(storage, Path.home().resolve(strict=True), work, review.destination, set())
    _require(chats is not None and linked is not None)
    for name, expected, size, count in review.folders:
        _require(chats[name] == count and linked[name] == 0)
        _require(usage._allocated(work / name, device=expected[0]) == size)
    _require(shutil.disk_usage(storage.database.parent).free > transfer.required_space(review.size),
             "The external drive needs more free space for the move and both backups.")
    _recheck(storage, review)


def _worker(storage, review, job, hold):
    global _active

    def notify(phase):
        with _guard:
            job["phase"] = phase

    errors = []
    try:
        with hold:
            _verify_selection(storage, review)
            for name, expected, _, _ in review.folders:
                with _guard:
                    job.update(current=name, phase="Checking the work folder")
                task = transfer.Transfer(storage, review.pin, relative=name, expected=expected)
                task.prepare(notify)
                moved = task.commit(notify)
                with _guard:
                    job.update(completed=job["completed"] + 1, bytes=job["bytes"] + moved)
    except Problem as exc:
        errors.append(str(exc))
    except Exception:
        errors.append("The move stopped. Check the drive and refresh before reviewing any remaining folders.")
    finally:
        with _guard:
            try:
                _plans.pop(storage, None)
                usage.report(storage, refresh=True)
            except Exception:
                errors.append("Reconnect the library drive and refresh to verify the results.")
            job.update(state="failed" if errors else "finished", phase="", current="", errors=errors)
            _active = None


def _move(storage, pin, token):
    global _active
    with _guard:
        _require(_active is None, _BUSY)
        review = _plans.get(storage)
        _require(review and review.pin == pin and isinstance(token, str) and token.isascii()
                 and secrets.compare_digest(token, review.token), _EXPIRED)
        del _plans[storage]  # Single use, including cancelled or interrupted attempts.
        _active = storage
        _jobs.pop(storage, None)
    hold = ExitStack()
    try:
        _recheck(storage, review)
        try:
            hold.enter_context(library_lock(storage.database.parent / "library-scan"))
        except BlockingIOError:
            raise Problem("A sync or move is running. Wait for it to finish, then review again.") from None
        _confirm(review)
        _recheck(storage, review)
        job = dict(kind="move", state="running", phase="Rechecking sizes and chat references", completed=0,
                   count=len(review.folders), bytes=0, errors=[], current="")
        with _guard:
            _jobs[storage] = job
            Thread(target=_worker, args=(storage, review, job, hold),
                   name="Reviewed storage move", daemon=False).start()
            return job.copy()
    except BaseException:
        hold.close()
        with _guard:
            _active = None
            _jobs.pop(storage, None)
        raise


def _reveal(storage, name):
    _require(isinstance(name, str) and usage._date_name(name), "Choose a dated work folder.")
    path = transfer.work_root() / name
    usage._physical(path.parent)
    if path.is_symlink():
        target = transfer.external_root(storage) / name
        _require(os.readlink(path) == str(target))
        info = usage._physical(target)
        _require(stat.S_ISDIR(info.st_mode) and info.st_dev == storage.database.stat().st_dev)
        path = target
    else:
        _local(path)
    library_storage.reveal(path)
    return dict(ok=True)


def action(storage, action, payload):
    fields = {"inventory": "refresh", "plan": "names", "move": "token", "reveal": "name"}
    _require(action in fields and isinstance(payload, dict) and set(payload) == {"workspace", fields[action]},
             "Use the storage controls to select an action.")
    pin = payload["workspace"]
    try:
        _verify(storage, pin)
        if action == "inventory":
            _require(payload["refresh"] is True)
            return inventory(storage, refresh=True)
        if action == "plan":
            return _plan(storage, pin, payload["names"])
        if action == "move":
            return _move(storage, pin, payload["token"])
        return _reveal(storage, payload["name"])
    except Problem:
        raise
    except Exception:
        raise Problem("Couldn’t verify this action. Check the selected folders and drive, then refresh.") from None
