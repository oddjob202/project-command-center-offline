"""Local project links and a verified, single-use handoff to the desktop connector."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
import sys
import time

import scan_library

INDEX = "chatgpt-project-index"
LINKS = "chatgpt-project-links"
DRAFT = "chatgpt-project-draft:"
LIMIT = 50
LIFETIME = 1800


class Problem(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.message, self.status = message, status


def load(db, key):
    row = db.execute("SELECT value FROM workspace_settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def save(db, key, data):
    db.execute("INSERT OR REPLACE INTO workspace_settings(key,value) VALUES(?,?)",
               (key, json.dumps(data, ensure_ascii=True)))


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_:.\-]{1,256}", value))


def publish(db, previous, data):
    """Replace only a complete inventory. Project links survive a missing/renamed project."""
    projects, members = data["projects"], data["members"]
    if not isinstance(projects, dict) or not isinstance(members, dict):
        raise ValueError
    for remote, label in projects.items():
        if (not identifier(remote) or not isinstance(label, str) or not 0 < len(label.strip()) <= 512
                or any(ord(c) < 32 for c in label)):
            raise ValueError
    for chat, remote in members.items():
        if not identifier(chat) or (remote is not None and not identifier(remote)):
            raise ValueError
    db.execute("BEGIN IMMEDIATE")
    if load(db, INDEX).get("revision", "") != previous:
        raise Problem("Another refresh finished. Reload the list.")
    save(db, INDEX, dict(revision=secrets.token_hex(16), updated=int(time.time()),
                         projects=projects, members=members))
    db.execute("DELETE FROM workspace_settings WHERE key LIKE ?", (DRAFT + "%",))


def overview(db, local):
    import store

    if not isinstance(local, str) or not store.project_record(db, local):
        raise Problem("Choose a local project.", 404)
    snapshot = load(db, INDEX)
    links = load(db, LINKS)
    projects = snapshot.get("projects", {})
    members = snapshot.get("members", {})
    linked = links.get(local)
    target = linked and linked["id"]
    available = bool(linked and projects.get(target) == linked["name"])
    counts = Counter(members.values())
    used = {v["id"] for k, v in links.items() if k != local}
    choices = [dict(id=k, name=v, count=counts[k], used=k in used)
               for k, v in sorted(projects.items(), key=lambda item: item[1].casefold())]
    result = dict(choices=choices, linked=linked, available=available,
                  updated=snapshot.get("updated"), count=0, same=0, other=0, unknown=0,
                  elsewhere=0, missing=0, incoming=[], outgoing=[], limit=LIMIT)
    records = {}
    remote_count = counts[target] if available else 0
    for row in db.execute("""SELECT id,external_id,title,project_id,archived FROM conversations
                             WHERE source='chatgpt' ORDER BY updated DESC, id DESC"""):
        chat = row["external_id"]
        here = row["project_id"] == local
        if here:
            result["count"] += 1
        if not available:
            continue
        if members.get(chat) == target:
            remote_count -= 1
            if here:
                result["same"] += 1
                continue
            if row["project_id"] is not None:
                result["elsewhere"] += 1
                continue
            direction = "incoming"
        elif here:
            if chat not in members:
                result["unknown"] += 1
                continue
            if members[chat] is not None:
                result["other"] += 1
                continue
            direction = "outgoing"
        else:
            continue
        records[row["id"]] = chat
        result[direction].append(dict(id=row["id"], title=row["title"], archived=bool(row["archived"])))
    result["missing"] = remote_count
    result["version"] = digest([local, snapshot.get("revision"), result, records])
    return result, records


def prompt(code, token=None, count=None):
    intro = (f"Follow CHATGPT-PROJECTS.md. Verify workspace {code} before reading any history or projects. "
             "Stop if verification fails. ")
    if token:
        noun = "chat" if count == 1 else "chats"
        return intro + (f"Apply my reviewed move {token} for {count} ChatGPT {noun} to the linked project. "
                        "Skip chats already in a project. Refresh the local list and report counts only.")
    return intro + ("Refresh ChatGPT project names and membership in this library only. "
                    "Do not move or edit chats or projects. Report counts only.")


def selected(state, records, ids, direction):
    if (not isinstance(ids, list) or not 1 <= len(ids) <= LIMIT
            or not all(type(i) is int for i in ids) or len(ids) != len(set(ids))
            or not set(ids) <= {row["id"] for row in state[direction]}):
        raise Problem(f"Choose between 1 and {LIMIT} eligible chats and review again.")
    return [records[i] for i in ids]


def check_draft(db, code, token, consume=False):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
        raise Problem("Invalid move draft.")
    key = DRAFT + token
    plan = load(db, key)
    if (not plan or digest(plan) != token or code != plan["workspace"]
            or not 0 <= time.time() - plan["created"] < LIFETIME):
        raise Problem("This move expired or was used. Review your selection again.")
    state, records = overview(db, plan["local"])
    if state["version"] != plan["version"] or not state["available"]:
        raise Problem("The project changed. Review your selection again.")
    chats = selected(state, records, plan["ids"], "outgoing")
    if consume:
        db.execute("DELETE FROM workspace_settings WHERE key=?", (key,))
    return {"target": state["linked"], "chats": chats}


def change(db, code, payload):
    action = payload.get("action")
    if payload.get("workspace") != code:
        raise Problem("This library changed. Reload the page.")
    db.execute("BEGIN IMMEDIATE")
    local = payload.get("local")
    state, records = overview(db, local)
    if payload.get("version") != state["version"]:
        raise Problem("The project changed. Reload the list before continuing.")
    if action in ("link", "unlink"):
        links = load(db, LINKS)
        if action == "link":
            choice = next((c for c in state["choices"] if c["id"] == payload.get("target")), None)
            if not choice or choice["used"] or state["linked"]:
                raise Problem("Choose an available ChatGPT project.")
            links[local] = dict(id=choice["id"], name=choice["name"])
        else:
            links.pop(local, None)
        save(db, LINKS, links)
    elif action in ("file", "plan") and state["available"]:
        ids = payload.get("ids")
        selected(state, records, ids, "incoming" if action == "file" else "outgoing")
        if action == "file":
            db.executemany("""UPDATE conversations SET project_id=?
                              WHERE id=? AND source='chatgpt' AND project_id IS NULL""",
                           [(local, i) for i in ids])
        else:
            plan = dict(workspace=code, local=local, version=state["version"], ids=ids,
                        salt=secrets.token_hex(16), created=time.time())
            token = digest(plan)
            # Keep just the most recently reviewed draft for this local project.
            clear_drafts(db, local)
            save(db, DRAFT + token, plan)
            return dict(token=token, prompt=prompt(code, token, len(ids)))
    elif action != "cancel":
        raise Problem("Choose an available project and review the changes.")
    clear_drafts(db, local)
    return {"ok": True}


def clear_drafts(db, local):
    for key, value in db.execute("SELECT key,value FROM workspace_settings WHERE key LIKE ?",
                                 (DRAFT + "%",)).fetchall():
        draft = json.loads(value)
        if draft["local"] == local or time.time() - draft["created"] >= LIFETIME:
            db.execute("DELETE FROM workspace_settings WHERE key=?", (key,))


def pending_count(db, local, version):
    for row in db.execute("SELECT value FROM workspace_settings WHERE key LIKE ?", (DRAFT + "%",)):
        draft = json.loads(row[0])
        if (draft["local"] == local and draft["version"] == version
                and 0 <= time.time() - draft["created"] < LIFETIME):
            return len(draft["ids"])
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--move")
    parser.add_argument("--consume", action="store_true")
    parser.add_argument("--receive", action="store_true")
    parser.add_argument("--previous", default="")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    database = root / "data" / "workspace.sqlite3"

    def verify():
        scan_library.verify_workspace(root, database, args.workspace)
        for name in ("CHATGPT-PROJECTS.md", "scan/projects.js", "project_sync.py"):
            path = root / name
            if not path.is_file() or path.resolve() != path:
                raise ValueError

    verify()
    import store

    if args.receive:
        print("READY", flush=True)
        raw = sys.stdin.buffer.readline(16 * 1024 * 1024)
        if not raw.endswith(b"\n") or sys.stdin.buffer.readline(5) != b"END\n":
            raise ValueError
        data = json.loads(raw)
        verify()
        with store.connection(database.as_uri() + "?mode=rw", uri=True) as db:
            publish(db, args.previous, data)
        print("COMPLETE")
        return
    with store.connection(database.as_uri() + "?mode=rw", uri=True) as db:
        db.execute("BEGIN IMMEDIATE" if args.consume else "BEGIN")
        state = dict(workspace=args.workspace, previous=load(db, INDEX).get("revision", ""))
        if args.move:
            state["plan"] = check_draft(db, args.workspace, args.move, args.consume)
    print(json.dumps(state))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Project check failed. Stop and reopen the project in the intended library.")
