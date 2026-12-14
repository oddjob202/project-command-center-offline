"""Private receiver for a single writer and durable incremental scan checkpoints."""

import fcntl
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import stat
import sys
from tempfile import NamedTemporaryFile


def check(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SystemExit("Scan results require an owner-only file.")


@contextmanager
def library_lock(folder):
    """One scan at a time, across browser tabs, launches and the desktop collector."""
    fd = os.open(Path(folder) / "sync.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("The scan lock must be owner-private.")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def save_inventory(path, rows):
    # Preserve entries no longer returned by the connector. Repeated listings
    # replace their metadata instead of appending thousands of duplicate rows.
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.writelines(rows.values())
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def join_pages(stream, row):
    # The connector pages from newest to oldest. Join only a continuation of
    # this exact revision and cursor, without returning any text to the caller.
    cursor = row.pop("from_cursor")
    stream.seek(0)
    previous = None
    for line in stream:
        item = json.loads(line)
        if item["id"] == row["id"] and item.get("update_time") == row.get("update_time"):
            if item.get("next_cursor") == cursor and item["state"] == "partial":
                previous = item
    if not previous or not cursor:
        raise SystemExit("No matching partial checkpoint.")
    row["messages"].extend(previous["messages"])
    row["clipped"] += previous["clipped"]
    return json.dumps(row, ensure_ascii=False).encode() + b"\n"


def main():
    path = Path(sys.argv[1]).absolute()
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise SystemExit("Scan results require an owner-only directory.")
    manifest = path.name == "inventory.jsonl"
    if not manifest and path.name != "chatgpt.jsonl":
        raise SystemExit("Unknown checkpoint.")
    if manifest:
        receive(path, True)
        return
    try:
        with library_lock(path.parent):
            receive(path, False)
    except BlockingIOError:
        print("BUSY", flush=True)


def receive(path, manifest):
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+b") as output:
        check(os.fstat(descriptor))
        # The collector holds this lock from before listing through import.
        # A lost client cannot block tomorrow's scans.
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("BUSY", flush=True)
            return
        signal.alarm(55 * 60)
        print("READY", flush=True)
        inventory = {}
        if manifest:
            output.seek(0)
            for line in output:
                inventory[json.loads(line)["id"]] = line
        for line in sys.stdin.buffer:
            if line == b"CANCEL\n":
                return
            if line == b"END\n":
                if manifest:
                    save_inventory(path, inventory)
                else:
                    os.fsync(descriptor)
                print("COMPLETE", flush=True)
                return
            if line == b"FLUSH\n" and not manifest:
                os.fsync(descriptor)
                print("SAVED", flush=True)
                continue
            try:
                row = json.loads(line)
                if not isinstance(row.get("id"), str) or row.get("state") not in ("complete", "partial", "failed", "pending"):
                    raise ValueError("Invalid row")
            except (ValueError, TypeError, AttributeError):
                raise SystemExit("Invalid scan data.")
            if manifest:
                inventory[row["id"]] = line
            elif row["state"] != "pending":
                # Missing text is already pending in the inventory.
                if "from_cursor" in row:
                    line = join_pages(output, row)
                output.write(line)
                output.flush()
    raise SystemExit("The scan connection ended early.")


if __name__ == "__main__":
    main()
