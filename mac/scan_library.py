"""Index user-visible Codex history and a private ChatGPT desktop scan locally."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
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
import store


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


def read_scan_summary(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_scans'").fetchone():
        return []
    return [dict(row) for row in db.execute("SELECT * FROM library_scans ORDER BY source")]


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


def chatgpt_rows(scan_file, inventory_file=None, defer_unreadable=False):
    best = {}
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
                saved = best.get(row["id"])
                if not saved or states[row["state"]] >= states[saved["state"]]:
                    best[row["id"]] = row
    yield from best.values()


def save_record(db, source, record):
    row = normalize(record)
    if row["created"]:
        db.execute("UPDATE conversations SET created=? WHERE source=? AND external_id=? AND created=0",
                   (row["created"], source, row["external_id"]))
    existing = db.execute(
        "SELECT title, updated, messages FROM conversations WHERE source=? AND external_id=?",
        (source, row["external_id"]),
    ).fetchone()
    with_text = bool(row["messages"])
    if existing:
        existing_text = existing["messages"] != "[]"
        if existing_text and (record.get("state") != "complete" or record.get("clipped")):
            return with_text, len(row["messages"]), False
        if not existing_text and with_text and existing["updated"] > row["updated"]:
            row["updated"] = existing["updated"]
            row["title"] = existing["title"]
        if existing_text and not with_text:
            return with_text, 0, False
    return with_text, len(row["messages"]), bool(store.upsert(db, source, **row))


def validate_database(database):
    if (database.is_symlink() or not database.is_file() or database.stat().st_uid != os.getuid()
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


def import_rows(database, source, rows):
    validate_database(database)
    totals = Counter()
    with store.connection(database) as db:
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
            db.execute(
                "INSERT OR REPLACE INTO library_scans VALUES (?,?,?,?,?,?,?,?,?)",
                [source, finished, *(totals[field] for field in fields)],
            )
    return dict(totals)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=store.APP / "data" / "workspace.sqlite3")
    parser.add_argument("--prepare", action="store_true", help="Check the workspace and prepare private checkpoints only.")
    parser.add_argument("--codex", action="store_true")
    parser.add_argument("--codex-root", type=Path, default=Path.home() / ".codex")
    parser.add_argument("--chatgpt", type=Path)
    parser.add_argument("--chatgpt-inventory", type=Path)
    parser.add_argument("--defer-unreadable", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        try:
            prepare_scan(args.database)
        except (ValueError, OSError, sqlite3.Error):
            parser.error("Open the correct app folder and verify that its local workspace is private and initialized.")
        print("Workspace ready.")
        return
    if not (args.codex or args.chatgpt):
        parser.error("Choose at least one conversation source.")
    if args.chatgpt:
        rows = chatgpt_rows(args.chatgpt, args.chatgpt_inventory, args.defer_unreadable)
        print(json.dumps({"chatgpt": import_rows(args.database, "chatgpt", rows)}), flush=True)
    if args.codex:
        try:
            summary = import_rows(args.database, "codex", codex_rows(args.codex_root))
        except (OSError, sqlite3.Error) as error:
            print(f"Could not read the local Codex history index. {error}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps({"codex": summary}), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main()
