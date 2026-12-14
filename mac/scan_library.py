"""Index user-visible Codex history and a private ChatGPT desktop scan locally."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys

from imports import normalize, redact, timestamp


SCHEMA = """CREATE TABLE IF NOT EXISTS library_scans (
    source TEXT PRIMARY KEY, finished TEXT NOT NULL, threads INTEGER NOT NULL,
    with_text INTEGER NOT NULL, messages INTEGER NOT NULL, partial INTEGER NOT NULL,
    failed INTEGER NOT NULL, clipped INTEGER NOT NULL, pending INTEGER NOT NULL DEFAULT 0
)"""
MESSAGE_RECORD = re.compile(rb'"type"\s*:\s*"response_item".*?"payload"\s*:\s*\{\s*"type"\s*:\s*"message"')
RUNTIME_PREFIXES = (
    "<environment_context>", "# AGENTS.md instructions", "<user_instructions>",
    "<app-context>", "<permissions instructions>", "<system-reminder>",
    "<developer_instructions>", "<multi_agent_role>",
)
USERNAME_SOURCES = {"vscode", "cli", "appServer", "app-server"}
USER_THREAD_TYPES = {"user", "chatgpt_handoff", "avatar_quick_chat", "agent_created_thread", "voice_chat"}


def workspace_code(app, database):
    """Identify a folder and its database without putting paths in a draft.

    This checks for mix-ups. Copies and replacement files have different
    identities even when their names and contents are identical.
    """
    digest = hashlib.blake2s(digest_size=8)
    for path in (app, database):
        actual = path.resolve(strict=True)
        info = actual.stat()
        digest.update(os.fsencode(actual) + b"\0")
        digest.update(f"{info.st_dev}:{info.st_ino}\0".encode("ascii"))
    return digest.hexdigest()


def verify_workspace(app, database, code):
    if Path.cwd() != app:
        raise ValueError("Workspace mismatch.")
    verify_destination(app, database, code)


def verify_destination(app, database, code):
    """Validate the tab's pinned library without changing a threaded server's cwd."""
    # Verify before importing store (which loads local seed files), creating
    # checkpoints or opening either history source.
    if (not isinstance(code, str) or not re.fullmatch(r"[0-9a-f]{16}", code)
            or workspace_code(app, database) != code):
        raise ValueError("Workspace mismatch.")
    for name in ("SCAN-WITH-CODEX.md", "Launch.command", "scan/collect-chatgpt.js", "scan/receive.py"):
        if not (app / name).is_file() or (app / name).is_symlink():
            raise ValueError("Incomplete installation.")
    prepare_scan(database)


def has_sync_results(row):
    run = row.get("last_run") or {}
    if run.get("rate_limited") and not run.get("completed"):
        # Old completed checkpoints are still in the report during a blocked run.
        return False
    return row["threads"] > row["failed"] + row.get("pending", 0)


def read_scan_summary(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_scans'").fetchone():
        return []
    report = [dict(row) for row in db.execute("SELECT * FROM library_scans ORDER BY source")]
    for row in report:
        if row["source"] == "codex":
            folders = db.execute("SELECT value FROM workspace_settings WHERE key='last_run.codex_folders'").fetchone()
            if folders:
                row["desktop"] = json.loads(folders[0])
            local = db.execute("SELECT value FROM workspace_settings WHERE key='last_run.local'").fetchone()
            if local:
                row["local"] = json.loads(local[0])
        if row["source"] == "chatgpt":
            saved = db.execute("SELECT value FROM workspace_settings WHERE key='last_run.chatgpt'").fetchone()
            row["last_run"] = json.loads(saved[0]) if saved else {
                "hourly": False, "rate_limited": False, "completed": None,
            }
        if has_sync_results(row):
            row["last_synced"] = row["finished"]
        else:
            saved = db.execute("SELECT value FROM workspace_settings WHERE key=?",
                               ("last_sync." + row["source"],)).fetchone()
            row["last_synced"] = saved[0] if saved else None
    return report


def transcript_from_rollout(stream):
    messages = []
    seen = set()
    bad_lines = 0
    for line in stream:
        if not MESSAGE_RECORD.search(line[:384]):
            continue
        try:
            item = json.loads(line).get("payload")
        except (ValueError, RecursionError):
            bad_lines += 1
            continue
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        role = item.get("role")
        if role not in ("user", "assistant"):
            continue
        text_parts = [
            value for part in item.get("content", []) if isinstance(part, dict)
            and part.get("type") in ("input_text", "output_text", "text")
            and isinstance(value := part.get("text"), str)
            and not (role == "user" and value.lstrip().startswith(RUNTIME_PREFIXES))
        ]
        combined = "\n".join(text_parts).strip()
        item_id = item.get("id")
        if not combined or (isinstance(item_id, str) and item_id in seen):
            continue
        if isinstance(item_id, str):
            seen.add(item_id)
        messages.append({"role": role, "content": combined})
    return messages, bad_lines


def source_files(codex_root):
    import store

    index = codex_root.resolve() / "state_5.sqlite"
    if not index.is_file():
        return
    uri = index.as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        for item in db.execute(
            "SELECT id, title, COALESCE(updated_at_ms,updated_at), COALESCE(created_at_ms,created_at), "
            "archived, rollout_path, source, thread_source, agent_role "
            "FROM threads ORDER BY updated_at DESC"
        ):
            thread_id, title, updated, created, archived, rollout, source, origin, agent_role = item
            if not store.UUID.fullmatch(thread_id) or agent_role or (
                source not in USERNAME_SOURCES and origin not in USER_THREAD_TYPES
            ):
                continue
            path = Path(rollout) if rollout else None
            yield (
                {"id": thread_id, "title": title, "update_time": updated, "create_time": created,
                 "is_archived": bool(archived), "messages": [], "state": "failed", "clipped": 0},
                path,
            )


def codex_rows(codex_root):
    roots = ((codex_root / "sessions").resolve(), (codex_root / "archived_sessions").resolve())
    zstd = shutil.which("zstd")

    def read(entry):
        record, path = entry
        try:
            if path and path.suffix == ".jsonl" and not path.is_file():
                path = path.with_suffix(".jsonl.zst")
            resolved = path.resolve(strict=True) if path else None
            if resolved is None or not any(resolved.is_relative_to(root) for root in roots):
                return record
            if not stat.S_ISREG(resolved.stat().st_mode):
                return record
            if resolved.name.endswith(".jsonl.zst") and zstd:
                with subprocess.Popen([zstd, "-dcq", "--", str(resolved)], stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL) as child:
                    record["messages"], errors = transcript_from_rollout(child.stdout)
                    errors += child.wait() != 0
            elif resolved.name.endswith(".jsonl"):
                with resolved.open("rb") as source:
                    record["messages"], errors = transcript_from_rollout(source)
            else:
                return record
            record["state"] = "partial" if errors else "complete"
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
            record["state"] = "partial" if record["messages"] else "failed"
        return record

    with ThreadPoolExecutor(max_workers=3) as workers:
        yield from workers.map(read, source_files(codex_root))


def checkpoint_time(value):
    """Compare connector revisions before the catalog rounds them to seconds."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            # Python 3.9 requires exactly 3 or 6 digits after the decimal point.
            iso = re.sub(r"(?<=:\d\d)\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), value)
            try:
                parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                value = parsed.timestamp()
            except (ValueError, OSError, OverflowError):
                return 0
    if type(value) not in (int, float) or not 0 < value < 253402300800000:
        return 0
    return round(value / 1000 if value > 253402300800 else value, 6)


def chatgpt_rows(scan_file, inventory_file=None, defer_unreadable=False):
    best = {}
    inventory = {}
    complete = {}
    states = {"pending": 0, "failed": 1, "partial": 2, "complete": 3}
    for path in (inventory_file, scan_file):
        if path is None:
            continue
        with path.open("rb") as results:
            info = os.fstat(results.fileno())
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("The incoming scan file must be owner-private.")
            for line in results:
                row = json.loads(line)
                if defer_unreadable and row["state"] == "failed":
                    row["state"] = "pending"
                key = row["id"]
                revision = checkpoint_time(row.get("update_time")) or checkpoint_time(row.get("create_time"))
                if row["state"] == "complete" and row["messages"]:
                    if key not in complete or revision >= complete[key][0]:
                        complete[key] = revision, row
                # A complete older transcript does not satisfy a newer inventory entry.
                rank = (revision, states[row["state"]], len(row["messages"]) if row["state"] == "partial" else 0)
                if key not in best or rank >= best[key][0]:
                    best[key] = rank, row
                    if path == inventory_file:
                        inventory[key] = revision, row
    for key, (rank, row) in best.items():
        if key in inventory and inventory[key][0] == rank[0]:
            # Renames and archive changes need not change the message revision.
            meta = inventory[key][1]
            for field in ("title", "is_archived", "create_time"):
                if meta.get(field) is not None:
                    row[field] = meta[field]
        if key in complete and row["state"] != "complete":
            # An interruption may have saved a checkpoint but never reached
            # SQLite. Keep its full text without marking the new revision read.
            prior = complete[key][1]
            row["messages"] = prior["messages"]
            row["clipped"] = prior.get("clipped", 0)
        row["update_time"] = rank[0]
        yield row


def preserve_full_messages(previous, incoming):
    """Allow new turns after a clipped prefix without shortening saved messages."""
    if len(previous) > len(incoming):
        return previous
    marker = r"(?:\[truncated\]|\[output truncated\]|… \(truncated\))$"
    for index, old in enumerate(previous):
        new = incoming[index]
        if old == new:
            continue
        if old["role"] != new["role"]:
            return previous
        prefix = re.sub(marker, "", new["text"], flags=re.I).rstrip()
        if old["text"].startswith(prefix):
            incoming[index] = old
        elif not new["text"].startswith(re.sub(marker, "", old["text"], flags=re.I).rstrip()):
            # Different branches cannot be spliced safely without message IDs.
            return previous
    return incoming


def save_record(db, source, record):
    import store

    row = normalize(record)
    if row["created"]:
        db.execute("UPDATE conversations SET created=? WHERE source=? AND external_id=? AND created=0",
                   (row["created"], source, row["external_id"]))
    existing = db.execute(
        "SELECT title, updated, archived, messages FROM conversations WHERE source=? AND external_id=?",
        (source, row["external_id"]),
    ).fetchone()
    with_text = bool(row["messages"])
    if existing:
        existing_text = existing["messages"] != "[]"
        if source == "chatgpt" and existing_text:
            if existing["updated"] > row["updated"]:
                return True, len(json.loads(existing["messages"])), False
            # Keep existing text searchable while new metadata and pending status
            # are saved. Totals describe the text actually retained in SQLite.
            if record.get("state") != "complete" or not with_text or record.get("clipped"):
                previous = json.loads(existing["messages"])
                # A resumed scan can extend an earlier partial transcript by
                # prepending older pages to exactly the same saved suffix.
                if row["messages"][-len(previous):] != previous:
                    if record.get("state") == "complete" and record.get("clipped"):
                        row["messages"] = preserve_full_messages(previous, row["messages"])
                    else:
                        row["messages"] = previous
            with_text = True
        elif existing_text and (record.get("state") != "complete" or record.get("clipped")):
            return with_text, len(row["messages"]), False
        if not existing_text and with_text and existing["updated"] > row["updated"]:
            row["updated"] = existing["updated"]
            row["title"] = existing["title"]
            if source == "chatgpt":
                row["archived"] = existing["archived"]
        if existing_text and not with_text:
            return with_text, 0, False
    return with_text, len(row["messages"]), bool(store.upsert(db, source, **row))


def validate_database(database):
    import store

    if (database.is_symlink() or not database.is_file() or database.stat().st_nlink != 1
            or database.stat().st_uid != os.getuid()
            or database.stat().st_mode & 0o077):
        raise ValueError("Choose the existing owner-private Command Center database.")
    with store.connection(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("PRAGMA application_id").fetchone()[0] != store.APP_ID:
            raise ValueError("That file is not a Project Command Center database.")


def prepare_scan(database):
    """Validate the local destination before requesting any conversation history."""
    if database.parent.is_symlink():
        raise ValueError("Choose a local workspace data folder.")
    validate_database(database)
    folder = database.parent / "library-scan"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The scan folder must be private.")
    for name in ("chatgpt.jsonl", "inventory.jsonl"):
        path = folder / name
        if path.is_symlink() or (path.exists() and (
                not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077)):
            raise ValueError("Check the privacy of the scan checkpoint files.")


def import_rows(database, source, rows, *, hourly=False, rate_limited=False, read_count=None):
    import store

    validate_database(database)
    totals = Counter()
    with store.connection(database.resolve().as_uri() + "?mode=rw", uri=True) as db:
        db.execute(SCHEMA)
        if not any(row["name"] == "pending" for row in db.execute("PRAGMA table_info(library_scans)")):
            db.execute("ALTER TABLE library_scans ADD COLUMN pending INTEGER NOT NULL DEFAULT 0")
        for record in rows:
            with_text, count, changed = save_record(db, source, record)
            totals.update(threads=1, with_text=with_text, messages=count, changed=changed,
                          partial=record.get("state") == "partial", failed=record.get("state") == "failed",
                          clipped=record.get("clipped", 0), pending=record.get("state") == "pending")
            if totals["threads"] % 40 == 0:
                db.commit()
        finished = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        fields = ("threads", "with_text", "messages", "partial", "failed", "clipped", "pending")
        if totals["threads"]:
            run = {"hourly": hourly, "rate_limited": rate_limited, "completed": read_count}
            if source == "chatgpt":
                if not has_sync_results(dict(totals, last_run=run)):
                    # Resolve the previous success before replacing either half
                    # of the report, including across consecutive blocked runs.
                    for old in read_scan_summary(db):
                        if old["source"] == source and old["last_synced"]:
                            db.execute("INSERT OR REPLACE INTO workspace_settings(key,value) "
                                       "VALUES('last_sync.chatgpt',?)", (old["last_synced"],))
                db.execute("INSERT OR REPLACE INTO workspace_settings(key,value) "
                           "VALUES('last_run.chatgpt',?)", (json.dumps(run),))
            elif not has_sync_results(totals):
                db.execute(
                    "INSERT OR REPLACE INTO workspace_settings(key,value) "
                    "SELECT 'last_sync.' || source, finished FROM library_scans "
                    "WHERE source=? AND threads > failed + pending", (source,),
                )
            db.execute(
                "INSERT OR REPLACE INTO library_scans VALUES (?,?,?,?,?,?,?,?,?)",
                [source, finished, *(totals[field] for field in fields)],
            )
    return dict(totals)


def main():
    app = Path(__file__).resolve().parent
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=app / "data" / "workspace.sqlite3")
    parser.add_argument("--workspace", required=True, help="Workspace code from this scan request.")
    parser.add_argument("--prepare", action="store_true", help="Check the workspace and prepare private checkpoints only.")
    parser.add_argument("--collector", action="store_true", help="Return verified local paths to the ChatGPT collector.")
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--refresh-images", action="store_true", help="Refresh already linked desktop image sources.")
    parser.add_argument("--link-generated-images", action="store_true", help="Link the local Codex generated image library.")
    parser.add_argument("--link-project-images", type=int, metavar="COUNT",
                        help="Link the currently approved number of desktop project folders.")
    parser.add_argument("--codex-root", type=Path, default=Path.home() / ".codex")
    parser.add_argument("--chatgpt", type=Path)
    parser.add_argument("--chatgpt-inventory", type=Path)
    parser.add_argument("--defer-unreadable", action="store_true")
    parser.add_argument("--hourly", action="store_true", help="Record a scheduled hourly ChatGPT scan.")
    parser.add_argument("--rate-limited", action="store_true", help="The ChatGPT collector reached a rate limit.")
    parser.add_argument("--read-count", type=int, help="ChatGPT conversations completed this run, excluding checkpoints.")
    args = parser.parse_args()
    if args.read_count is not None and args.read_count < 0:
        parser.error("The read count cannot be negative.")
    if args.collector and not args.prepare:
        parser.error("The collector requires --prepare.")
    images = args.refresh_images or args.link_generated_images or args.link_project_images is not None
    if not (args.prepare or args.codex or args.chatgpt or images):
        parser.error("Choose at least one conversation source.")
    try:
        verify_workspace(app, args.database, args.workspace)
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        parser.error("Workspace verification failed. Stop and choose Open Codex again in the intended Command Center.")
    if args.prepare:
        if args.collector:
            print(json.dumps({"workspace": args.workspace, "folder": str(args.database.resolve().parent / "library-scan"),
                              "receiver": str(app / "scan" / "receive.py")}))
        else:
            print("Workspace verified.")
        return
    if args.chatgpt:
        rows = chatgpt_rows(args.chatgpt, args.chatgpt_inventory, args.defer_unreadable)
        summary = import_rows(args.database, "chatgpt", rows, hourly=args.hourly,
                              rate_limited=args.rate_limited, read_count=args.read_count)
        print(json.dumps({"chatgpt": summary}), flush=True)
    if args.codex:
        try:
            summary = import_rows(args.database, "codex", codex_rows(args.codex_root))
        except (OSError, sqlite3.Error) as error:
            print(f"Could not read the local Codex history index. {error}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps({"codex": summary}), flush=True)
    if images:
        import image_library
        import store
        try:
            verify_workspace(app, args.database, args.workspace)
        except (ValueError, OSError, RuntimeError, sqlite3.Error):
            parser.error("Workspace verification failed. Stop and choose Open Codex again in the intended Command Center.")
        try:
            with store.connection(args.database.resolve().as_uri() + "?mode=rw", uri=True) as db:
                image_library.prepare(db, None)
                db.execute("BEGIN IMMEDIATE")
                image_library.bind_desktop(db, generated=args.link_generated_images,
                                           project_count=args.link_project_images)
                summary = image_library.refresh_desktop(db)
        except (image_library.ImageError, sqlite3.Error, OSError, RuntimeError, ValueError):
            parser.error("Desktop image sources are unavailable or have changed. No image links saved.")
        print(json.dumps({"images": summary}), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
