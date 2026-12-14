"""A private, in-memory storage report for the selected Command Center library.

Only immediate dated work folders get rows. Never open project files, read
message text, follow arbitrary links, or accept a path supplied by a client.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
from threading import Lock, Thread
import time
from weakref import WeakKeyDictionary

import scan_library
import store


_lock = Lock()
_jobs = WeakKeyDictionary()
_MAX_AGE = 300


def external_root(storage):
    from storage_transfer import external_root as destination
    return destination(storage)


def _date_name(name):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", name):
        return False
    try:
        date.fromisoformat(name)
    except ValueError:
        return False
    return True


def _physical(path):
    """Reject links before inspecting any of their targets, including ancestors."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError
    for item in reversed((path, *path.parents)):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError
    return info


def _allocated(path, *, device=None):
    before = _physical(path)
    if not stat.S_ISDIR(before.st_mode) or (device is not None and device != before.st_dev):
        raise ValueError
    # One absolute argument. No shell, no symlink traversal, no nested volumes.
    # Do not expose filenames (including errors) via logs or the API.
    result = subprocess.run(
        ["/usr/bin/du", "-skxP", str(path)], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, check=True)
    if not os.path.samestat(before, _physical(path)):
        raise ValueError
    return int(result.stdout.split(None, 1)[0]) * 1024


def _volume(path):
    usage = shutil.disk_usage(path)
    return dict(free=usage.free, total=usage.total)


def _read_only(path):
    if not stat.S_ISREG(_physical(path).st_mode):
        raise ValueError
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA query_only=ON")
    return closing(db)


def _references(storage, home, work, external, warnings):
    """Match known IDs only and compare path components without opening a cwd."""
    def matches(paths):
        counts = Counter()
        for raw in paths:
            if not isinstance(raw, str) or not raw.startswith("/") or ".." in Path(raw).parts:
                continue
            for base in (work, external):
                if base is None:
                    continue
                try:
                    parts = Path(raw).relative_to(base).parts
                except ValueError:
                    continue
                if parts:
                    counts[parts[0]] += 1
                break
        return counts

    with _read_only(storage.database) as db:
        ids = [row[0] for row in db.execute("SELECT external_id FROM conversations WHERE source='codex'")
               if store.UUID.fullmatch(row[0])]
        try:
            linked = matches(row[0] for row in db.execute("SELECT path FROM codex_folders WHERE hidden=0"))
        except sqlite3.Error:
            linked = None
            warnings.add("Linked folder counts are unavailable.")

    chats = Counter()
    if ids:
        try:
            found = {}
            with _read_only(home / ".codex" / "state_5.sqlite") as src:
                for offset in range(0, len(ids), 400):
                    batch = ids[offset:offset + 400]
                    placeholders = ",".join("?" for _ in batch)
                    found.update(src.execute(
                        f"SELECT id,cwd FROM threads WHERE id IN ({placeholders})", batch))
            chats = matches(found.values())
            if len(found) != len(ids) or not all(found.values()):
                warnings.add("Some saved Codex chats have no working folder in the current index.")
        except (OSError, ValueError, sqlite3.Error):
            chats = None
            warnings.add("Codex chat references are unavailable. Unknown counts do not mean zero.")
    return chats, linked


def _folder(path, external, home_device):
    """Count a moved folder only via its exact, manager-owned destination."""
    try:
        if stat.S_ISLNK(path.lstat().st_mode):
            if external is None or os.readlink(path) != str(external / path.name):
                return "unavailable", 0
            try:
                size = _allocated(external / path.name)
            except FileNotFoundError:
                return "offline", 0
            if os.readlink(path) != str(external / path.name):
                return "unavailable", 0
            return "moved", size
        return "local", _allocated(path, device=home_device)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unavailable", 0


def _partial(path, external):
    """Match only exact links at the two permitted levels of a split date."""
    if external is None:
        return False, 0
    target = external / path.name
    try:
        if not stat.S_ISDIR(_physical(target).st_mode):
            return False, 0
    except FileNotFoundError:
        return False, 0
    matched, allocated = False, 0
    pending = [(path, target)]
    while pending:
        source, destination = pending.pop()
        for remote in destination.iterdir():
            local = source / remote.name
            try:
                mode = local.lstat().st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(remote.lstat().st_mode):
                continue
            if stat.S_ISLNK(mode) and os.readlink(local) == str(remote):
                size = _allocated(remote)
                if os.readlink(local) != str(remote):
                    raise ValueError
                matched = True
                allocated += size
            elif destination == target and stat.S_ISDIR(mode):
                pending.append((local, remote))
    return matched, allocated


def _open_names():
    # One snapshot, scoped to this user's handles. Keep all raw output private.
    return subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-u", str(os.getuid()), "-F0n"], check=True, timeout=4,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def _busy_dates(work, external):
    prefixes = [b"n" + os.fsencode(root) + b"/" for root in (work, external) if root is not None]
    try:
        fields = _open_names().split(b"\0")
    except (OSError, subprocess.SubprocessError):
        return None
    found = set()
    for field in fields:
        field = field.lstrip(b"\n")
        for prefix in prefixes:
            if field.startswith(prefix):
                name = os.fsdecode(field[len(prefix):].partition(b"/")[0])
                if _date_name(name):
                    found.add(name)
                break
    return found


def _shared_dates(paths, device):
    """Find physical files shared across local dates, with a short time budget."""
    try:
        roots = []
        for path in paths:
            if _date_name(path.name):
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode) and info.st_dev == device:
                    roots.append(path)
        if len(roots) < 2:
            return set()
        start = time.monotonic()
        raw = subprocess.run(
            ["/usr/bin/find", "-P", "-x", *roots, "-type", "f", "-links", "+1", "-print0"],
            check=True, timeout=7, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL).stdout
        owners = {}
        shared = set()
        for file in raw.split(b"\0"):
            if not file:
                continue
            if time.monotonic() - start > 8:
                return None
            path = Path(os.fsdecode(file))
            current = path.relative_to(roots[0].parent).parts[0]
            info = _physical(path)
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                first = owners.setdefault((info.st_dev, info.st_ino), current)
                if current != first:
                    shared.update((current, first))
        return shared
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _check(storage, pin):
    storage.check()
    if (not storage.standard or storage.database.parent.is_symlink()
            or scan_library.workspace_code(storage.root, storage.database) != pin):
        raise ValueError


def _measure(storage, pin, progress):
    _check(storage, pin)
    scan_library.validate_database(storage.database)
    home = Path.home().resolve(strict=True)
    work = home / "Documents" / "Codex"
    data = storage.database.parent
    home_device = home.stat().st_dev
    same_device = data.stat().st_dev == home_device
    label = data.parts[2] if data.parts[:2] == ("/", "Volumes") else "Mac"
    warnings = set()
    try:
        external = external_root(storage)
    except (ValueError, OSError):
        external = None
    chats, linked = _references(storage, home, work, external, warnings)
    progress(4)

    try:
        directory = _physical(work)
        if not stat.S_ISDIR(directory.st_mode) or directory.st_dev != home_device:
            raise ValueError
        entries = list(work.iterdir())
    except FileNotFoundError:
        entries = []
    except (OSError, ValueError):
        warnings.add("The Codex working folder is unavailable or linked elsewhere.")
        entries = []
    with ThreadPoolExecutor(max_workers=1) as worker:
        shared_job = worker.submit(_shared_dates, entries, home_device)
        folders, other = _work_sizes(entries, home_device, external, chats, linked, warnings, progress)
        areas = _area_sizes(data, home, home_device, warnings, progress)
        shared = shared_job.result()
    # Wait until our own du and find processes have closed their handles.
    busy = _busy_dates(work, external) if folders else set()
    if shared is None:
        warnings.add("The check for hard links between dated folders was incomplete.")
    if busy is None:
        warnings.add("Open files could not be checked.")
    for row in folders:
        row["busy"] = row["name"] in busy if busy is not None else None
        row["shared"] = row["name"] in shared if shared is not None and row["state"] == "local" else None
    areas["working"] = other + sum(row["bytes"] for row in folders if row["state"] == "local")
    try:
        areas["retained"] = _allocated(work / ".retained-originals", device=home_device)
    except FileNotFoundError:
        areas["retained"] = 0
    except (OSError, ValueError, subprocess.SubprocessError):
        areas["retained"] = None
    _check(storage, pin)
    volumes = dict(home=_volume(home), library=dict(_volume(data), name=label, same_as_home=same_device))
    return dict(volumes=volumes, areas=areas, folders=folders, other=other, warnings=sorted(warnings))


def _work_sizes(entries, home_device, external, chats, linked, warnings, progress):
    folders, other = [], 0
    for i, path in enumerate(entries, start=1):
        try:
            info = path.lstat()
        except OSError:
            warnings.add("A working folder became unavailable during the scan.")
            continue
        if _date_name(path.name) and not stat.S_ISREG(info.st_mode):
            state, size = _folder(path, external, home_device)
            partial, moved = False, 0
            if state == "local":
                try:
                    partial, moved = _partial(path, external)
                except (OSError, ValueError, subprocess.SubprocessError):
                    partial = True
                    warnings.add("Some external work folders could not be verified.")
            folders.append(dict(name=path.name, state=state, bytes=size, partial=partial, moved_bytes=moved,
                                chats=chats[path.name] if chats is not None else None,
                                linked=linked[path.name] if linked is not None else None))
            if state in ("offline", "unavailable"):
                warnings.add("Some work folders are offline or could not be verified. Their sizes are excluded.")
        else:
            try:
                if stat.S_ISDIR(info.st_mode):
                    other += _allocated(path, device=home_device)
                elif stat.S_ISREG(info.st_mode):
                    other += info.st_blocks * 512
            except (OSError, ValueError, subprocess.SubprocessError):
                warnings.add("Other working files could only be measured in part.")
        progress(4 + 70 * i // len(entries))

    folders.sort(key=lambda row: (row["bytes"], row["name"]), reverse=True)
    return folders, other


def _area_sizes(data, home, home_device, warnings, progress):
    areas = {}
    locations = {
        "library": [data],
        "codex": [home / ".codex"],
        "support": [home / "Library/Application Support/Codex"],
        "caches": [home / "Library/Caches/com.openai.codex", home / "Library/Caches/com.openai.codex.ShipIt",
                   home / "Library/Caches/Codex", home / ".cache/codex-runtimes"],
    }
    for i, (area, roots) in enumerate(locations.items(), start=1):
        areas[area] = 0
        for root in roots:
            try:
                areas[area] += _allocated(root, device=None if area == "library" else home_device)
            except FileNotFoundError:
                continue
            except (OSError, ValueError, subprocess.SubprocessError):
                warnings.add("Some application storage is unavailable or linked elsewhere. Totals may be partial.")
        progress(74 + 25 * i // len(locations))
    return areas


def _run(storage, job):
    def progress(value):
        with _lock:
            job["result"]["progress"] = value

    try:
        measured = _measure(storage, job["pin"], progress)
        result = dict(state="ready", progress=100, **measured)
    except Exception:
        # Do not send the paths in OS, subprocess or SQLite exceptions to a tab.
        result = dict(state="error", progress=100, error="Couldn’t measure this library. Check the drive and retry.")
    result["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _lock:
        job.update(result=result, finished=time.monotonic())


def report(storage, *, refresh=False):
    """Coalesce polling tabs. A job is scoped to one verified library, never saved."""
    storage.check()
    pin = scan_library.workspace_code(storage.root, storage.database)
    with _lock:
        current = _jobs.get(storage)
        if current and current["pin"] == pin:
            if "finished" not in current or (not refresh and time.monotonic() - current["finished"] < _MAX_AGE):
                return current["result"].copy()
        job = dict(pin=pin, result=dict(state="working", progress=0, updated=None))
        _jobs[storage] = job
        Thread(target=_run, args=(storage, job), name="Storage inventory", daemon=True).start()
        return job["result"].copy()
