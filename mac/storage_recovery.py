"""Local, per-move recovery points. Only a verified receipt can select a path."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import time

import library_storage
import scan_library
import storage_git
import storage_inventory as inventory
import storage_transfer as move
from storage_transfer import Problem, _require


_PHASES = ("before", "after", "current")
_INVALID = "This recovery record is unavailable or has changed."
_CHANGED = "The folder or its link changed. Refresh and review the recovery point again."
_DAMAGED = "The backup failed verification. The working files were left in place."


def _date(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _digest(value):
    # Include every name, content digest, link relationship and Mac metadata.
    encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), default=bytes.hex)
    digest = hashlib.sha256()
    for part in encoder.iterencode(value):
        digest.update(part.encode("ascii"))
    return digest.hexdigest()


def _git(path, snapshot):
    try:
        return storage_git.checkpoints(path, snapshot)
    except ValueError as error:
        raise Problem("A Git repository changed or needs separate review. Close Git tools and check its layout.") from error


def _read(path):
    info = inventory._physical(path)
    _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
             and info.st_nlink == 1 and info.st_size <= 16_777_216, _INVALID)
    with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())), _INVALID)
        result = json.load(stream)
    _require(isinstance(result, dict), _INVALID)
    return result


def _directory(path, device, private=False):
    info = inventory._physical(path)
    _require(info.st_uid == os.getuid() and stat.S_ISDIR(info.st_mode) and info.st_dev == device
             and (not private or not info.st_mode & 0o077), _CHANGED)
    return info.st_dev, info.st_ino


def _key(key):
    _require(isinstance(key, str) and re.fullmatch(r"[0-9a-f]{24}", key), _INVALID)
    return key


def _base(storage, key):
    return storage.database.parent / "storage-backups" / _key(key)


def _receipt(storage, key):
    return storage.database.parent / "storage-journal" / (_key(key) + ".json")


def _record(storage, pin, key):
    path = _receipt(storage, key)
    _directory(path.parent, storage.database.stat().st_dev, private=True)
    data = _read(path)
    name = data.get("folder")
    _require(data.get("workspace") == pin and isinstance(name, str) and name.isprintable(), _INVALID)
    parts = name.split("/")
    _require(1 <= len(parts) <= 3 and inventory._date_name(parts[0])
             and all(part and not part.startswith(".") and "\\" not in part for part in parts)
             and all(type(data.get(field)) is int and data[field] >= 0 for field in ("bytes", "files", "updated"))
             and isinstance(data.get("checkpoints", {}), dict), _INVALID)
    return data


def _load_point(storage, key, record, phase):
    _require(phase in _PHASES and phase in record.get("checkpoints", {}), _INVALID)
    base = _base(storage, key)
    device = storage.database.stat().st_dev
    for directory in (base.parent, base, base / phase):
        _directory(directory, device, private=True)
    path = base / phase / "files"
    info = _read(path.parent / "manifest.json")
    _require(_digest(info) == record["checkpoints"][phase] and info["version"] == 1
             and info["workspace"] == record["workspace"] and info["folder"] == record["folder"]
             and info["key"] == key and info["phase"] == phase
             and list(_directory(path, device)) == info["identity"], _DAMAGED)
    return info, path


def _point(storage, key, record, phase):
    info, path = _load_point(storage, key, record, phase)
    # Only pre-existing moves captured together may refer to another saved
    # Git object store. Bind each dependency to its verified tree and receipt.
    # Load one hop so peers can share objects in both directions.
    if "group" in info:
        _require(phase == "current" and isinstance(info["group"], dict), _DAMAGED)
        for sibling, proof in info["group"].items():
            _require(sibling != key, _DAMAGED)
            peer = _record(storage, record["workspace"], sibling)
            point, folder = _load_point(storage, sibling, peer, "current")
            _require(point["folder"] == proof["folder"] and point["tree"] == proof["tree"], _DAMAGED)
            for name in proof["objects"]:
                relative = Path(name)
                _require(not relative.is_absolute() and ".." not in relative.parts
                         and relative.parts[-2:] == (".git", "objects"), _DAMAGED)
                _directory(folder / relative, storage.database.stat().st_dev)
    return info, path


def _saved_git(path, snapshot, info):
    if "group" not in info:
        return _git(path, snapshot)
    _require(info["phase"] == "current", _DAMAGED)
    # Compare the original paths as labels. Never follow a path in Git data.
    home = move.work_root()
    approved = {home / peer["folder"] / name for peer in info["group"].values()
                for name in peer["objects"]}
    try:
        return storage_git.grouped_checkpoints(path, snapshot, home / info["folder"], approved)
    except ValueError as exc:
        raise Problem(_DAMAGED) from exc


def _verify(path, info):
    copy = move._snapshot(path, full=True)
    _require(_digest(copy.details) == info["tree"] and _saved_git(path, copy, info) == info["git"]
             and copy.files == info["files"] and copy.logical == info["logical"], _DAMAGED)
    move._same(copy, move._snapshot(path))
    return copy


def checkpoint(storage, key, record, phase, source, original):
    """Stage and verify one independent copy before publishing its manifest."""
    _require(phase in _PHASES and phase not in record.get("checkpoints", {}), _INVALID)
    inventory._check(storage, record["workspace"])
    data = storage.database.parent
    base = _base(storage, key)
    move._private_dir(data, base.relative_to(data))
    stage = base / (".saving-" + secrets.token_hex(12))
    final = base / phase
    if phase == "current" and os.path.lexists(final):
        # A previous crash between publication and the receipt update can
        # leave an orphan. Preserve it and let the reviewed backup retry.
        _require("checkpoints" not in _record(storage, record["workspace"], key), _INVALID)
        _directory(final, storage.database.stat().st_dev, private=True)
        move._rename(final, base / (".unrecorded-" + secrets.token_hex(12)), 4)
    _require(not os.path.lexists(final), "This recovery point already exists.")
    repos = _git(source, original)
    stage.mkdir(mode=0o700)
    path = stage / "files"
    move._same(original, move._snapshot(source))
    move._copy(source, path)
    move._sidecars(source, path, original)
    move._flush()
    saved = move._snapshot(path, full=True)
    move._matches(original, saved)
    _require(repos == _git(path, saved), _DAMAGED)
    move._same(original, move._snapshot(source))
    move._same(saved, move._snapshot(path))
    info = dict(version=1, key=key, workspace=record["workspace"], folder=record["folder"],
                phase=phase, created=int(time.time()), files=saved.files, bytes=saved.allocated,
                logical=saved.logical, tree=_digest(saved.details), git=repos,
                identity=list(move.identity(path)))
    move.write_record(stage / "manifest.json", info)
    inventory._check(storage, record["workspace"])
    move._rename(stage, final, 4)
    move._flush()
    record.setdefault("checkpoints", {})[phase] = _digest(info)
    check_saved(storage, key, record, phase, saved)
    return saved


def check_saved(storage, key, record, phase, saved):
    _, path = _point(storage, key, record, phase)
    move._same(saved, move._snapshot(path))


def _locations(storage, key, record, root):
    """Only a vacant slot or the exact managed link can receive a restore."""
    source = move.work_root() / record["folder"]
    live = root / record["folder"]
    parent = _directory(source.parent, Path.home().stat().st_dev)
    _directory(live.parent, storage.database.stat().st_dev)
    link = target = None
    if os.path.lexists(source):
        _require(source.is_symlink() and os.readlink(source) == str(live), _CHANGED)
        link = move.identity(source)
    if os.path.lexists(live):
        target = _directory(live, storage.database.stat().st_dev)
        _require(list(target) == record.get("verified"), _CHANGED)
    _require(not os.path.lexists(_base(storage, key) / "retained"), _CHANGED)
    return source, live, (parent, link, target)


def _retained(storage, key, record):
    _require(record["phase"] == "restored" and record.get("retained_live"), _INVALID)
    path = _base(storage, key) / "retained"
    _require(list(_directory(path, storage.database.stat().st_dev)) == record["verified"], _CHANGED)
    return path


def reveal(storage, pin, key):
    inventory._check(storage, pin)
    record = _record(storage, pin, key)
    library_storage.reveal(_retained(storage, key, record))
    return dict(ok=True)


def _recoverable(record, state):
    # A crash can occur after exchanging the link or during internal
    # cleanup. In either case preserve any private remnants of the original.
    return record["phase"] == "complete" or (
        record["phase"] in {"published", "linked"} and state[1] is not None
        and "before" in record.get("checkpoints", {}))


def _entry(storage, pin, root, key):
    record = _record(storage, pin, key)
    status = {"complete": "moved", "restored": "restored", "cancelled": "cancelled"}.get(
        record["phase"], "incomplete")
    result = dict(id=key, name=record["folder"], files=record["files"], bytes=record["bytes"],
                  updated=_date(record["updated"]), status=status, can_backup=False, retained=False,
                  reason="", legacy=status == "moved" and "checkpoints" not in record, checkpoints=[])
    ready = False
    try:
        if status == "incomplete":
            result["reason"] = "The move did not finish. Check both locations before making changes."
        if status == "moved" or record["phase"] in ("published", "linked"):
            _, _, state = _locations(storage, key, record, root)
            _, link, target = state
            ready = _recoverable(record, state)
            result["can_backup"] = bool(result["legacy"] and link and target)
            if result["legacy"] and not result["can_backup"]:
                result["reason"] = "The original link or working files are missing."
        elif status == "restored" and record.get("retained_live"):
            _retained(storage, key, record)
            result["retained"] = True
    except (OSError, ValueError):
        result["reason"] = "A folder or link changed. Check the original location and external drive."
    for phase in _PHASES:
        if phase not in record.get("checkpoints", {}):
            continue
        item = dict(phase=phase, available=False, can_restore=False, created=None,
                    bytes=record["bytes"], files=record["files"], repos=None)
        try:
            point, _ = _point(storage, key, record, phase)
            if point.get("group") and not result["reason"]:
                result["reason"] = ("Git shares objects with other backed-up folders. Keep those folders "
                                    "at their original paths or restore them too.")
            item.update(available=True, can_restore=ready, created=_date(point["created"]),
                        bytes=point["bytes"], files=point["files"], repos=len(point["git"]))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
        result["checkpoints"].append(item)
    return result


def entries(storage):
    pin = scan_library.workspace_code(storage.root, storage.database)
    inventory._check(storage, pin)
    journal = storage.database.parent / "storage-journal"
    if not os.path.lexists(journal):
        return []
    _directory(journal, storage.database.stat().st_dev, private=True)
    root = move.external_root(storage)
    items = []
    for file in journal.glob("*.json"):
        try:
            items.append(_entry(storage, pin, root, file.stem))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            # Never disclose names, errors or paths from an untrusted receipt.
            continue
    return sorted(items, key=lambda item: item["updated"], reverse=True)


@dataclass(frozen=True)
class _Selection:
    storage: library_storage.Storage
    pin: str
    key: str
    phase: str
    plan: dict
    record: dict
    source: Path
    live: Path
    state: tuple

    def recheck(self):
        latest = _review(self.storage, self.pin, self.key, self.phase, space=False)
        _require(latest.plan["stamp"] == self.plan["stamp"], _CHANGED)


def _review(storage, pin, key, phase, *, space=True):
    inventory._check(storage, pin)
    record = _record(storage, pin, key)
    root = move.external_root(storage)
    move.check_drive(root)
    source, live, state = _locations(storage, key, record, root)
    _require(_recoverable(record, state), "This move needs review before recovery.")
    move._unlinked(storage, source)
    move._unlinked(storage, live)
    move._idle(source, live)
    if phase == "backup":
        _require("checkpoints" not in record and state[1] and state[2],
                 "Choose an earlier move with its original link and external files.")
        current = move._snapshot(live)
        size, logical, files = current.allocated, current.logical, current.files
        repos, fingerprint, disk = None, _digest(current.stamps), live
    else:
        point, path = _point(storage, key, record, phase)
        size, logical, files = point["bytes"], point["logical"], point["files"]
        repos, fingerprint, disk = len(point["git"]), point["tree"], source.parent
    if space:
        _require(shutil.disk_usage(disk).free > max(size, logical) + 1_000_000_000,
                 "The external drive needs more free space for the backup." if phase == "backup" else
                 "The Mac needs more free space for the restored folder.")
    plan = dict(name=record["folder"], drive=root.parents[2].name, phase=phase, bytes=size, files=files,
                repos=repos, stamp=_digest((record, state, phase, fingerprint)))
    return _Selection(storage, pin, key, phase, plan, record, source, live, state)


def review(storage, pin, key, phase):
    try:
        return _review(storage, pin, key, phase).plan
    except Problem:
        raise
    except (OSError, KeyError, ValueError, TypeError):
        raise Problem(_INVALID) from None


def _restore(selection, notify):
    notify("Checking the backup and its Git state")
    info, path = _point(selection.storage, selection.key, selection.record, selection.phase)
    saved = _verify(path, info)
    notify("Restoring a private copy on this Mac")
    stage = selection.source.parent / (".restoring-" + secrets.token_hex(12))
    verified = None
    try:
        move._copy(path, stage)
        move._sidecars(path, stage, saved)
        move._flush()
        notify("Comparing the restored files with SHA-256")
        restored = move._snapshot(stage, full=True)
        move._matches(saved, restored)
        _require(_saved_git(stage, restored, info) == info["git"], _DAMAGED)
        verified = restored
        _publish_restore(selection, path, saved, stage, restored, notify)
    except BaseException as exc:
        # A failed recheck or a successful rollback may return a private
        # duplicate to staging. Release only our own verified, unchanged copy.
        if os.path.lexists(stage):
            if verified is None or move.identity(stage) != verified.stamps[""][:2]:
                raise Problem("Restore stopped. An unverified temporary copy was left on this Mac for review.") from exc
            move._idle(stage)
            move._same(verified, move._snapshot(stage))
            move._release(stage, verified)
        raise
    return info["bytes"]


def _publish_restore(selection, path, saved, stage, restored, notify):
    source, live = selection.source, selection.live
    storage, record, key = selection.storage, selection.record, selection.key
    move._idle(stage)
    selection.recheck()
    move._same(saved, move._snapshot(path))
    move._same(restored, move._snapshot(stage))
    notify("Restoring the original folder and keeping external edits")
    _, link, target = selection.state
    retained = _base(storage, key) / "retained"
    staged_id = restored.stamps[""][:2]
    move._rename(stage, source, 2 if link else 4)
    kept = False
    try:
        _require(move.identity(source) == staged_id and (not link or move.identity(stage) == link), _CHANGED)
        move._same(restored, move._snapshot(source))
        inventory._check(storage, selection.pin)
        if target:
            _require(move.identity(live) == target, _CHANGED)
            move._idle(live)
            move._rename(live, retained, 4)
            kept = True
            _require(move.identity(retained) == target, _CHANGED)
        move._flush()
        record.update(phase="restored", restored_from=selection.phase, retained_live=kept, updated=int(time.time()))
        move.write_record(_receipt(storage, key), record)
    except BaseException:
        if kept and move.identity(retained) == target:
            move._rename(retained, live, 4)
        if move.identity(source) == staged_id and (not link or os.path.lexists(stage)):
            move._rename(source, stage, 2 if link else 4)
        raise
    if link and stage.is_symlink() and move.identity(stage) == link:
        stage.unlink()


def execute(storage, pin, key, phase, stamp, notify):
    selection = _review(storage, pin, key, phase)
    _require(selection.plan["stamp"] == stamp, _CHANGED)
    if phase != "backup":
        return _restore(selection, notify)
    live, record = selection.live, selection.record
    notify("Verifying the current working files")
    original = move._snapshot(live, full=True)
    notify("Saving the current files and Git state")
    checkpoint(storage, key, record, "current", live, original)
    selection.recheck()
    record["updated"] = int(time.time())
    move.write_record(_receipt(storage, key), record)
    return original.allocated
