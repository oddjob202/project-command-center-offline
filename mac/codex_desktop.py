"""Import local Codex sidebar links. Never open project files or change Codex."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
from uuid import uuid4

import scan_library


def valid(value, size=4096):
    return isinstance(value, str) and 0 < len(value.strip()) <= size and not any(ord(c) < 32 for c in value)


def parse(data):
    projects, members = {}, {}
    for project in data["projects"]:
        key, label, roots = project["id"], project["label"], project["roots"]
        if (not valid(key) or key in projects or not valid(label, 512)
                or not isinstance(roots, list) or not roots):
            raise ValueError
        for root in roots:
            if not valid(root) or not Path(root).is_absolute() or ".." in Path(root).parts or not Path(root).name:
                raise ValueError
        projects[key] = (label, roots)
    for chat, key in data["members"]:
        if not valid(chat, 256) or not valid(key) or chat in members:
            raise ValueError
        members[chat] = key
    return projects, members


def counts(projects):
    return Counter(projects=projects, linked=0, created=0, folders=0, new_folders=0,
                   offline=0, skipped=0, direct=0, by_folder=0, assigned=0, matched=0,
                   kept_filing=0, missing_chats=0, name_matches=0, index_unavailable=0)


def sync_local(db, index):
    """Use the read-only sidebar index after the caller has verified this library."""
    import store

    ids = [row[0] for row in db.execute("SELECT external_id FROM conversations WHERE source='codex'")
           if store.UUID.fullmatch(row[0])]
    projects, members, working = {}, [], {}
    try:
        if not index or not index.is_file() or index.is_symlink():
            raise ValueError
        with closing(sqlite3.connect(index.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as src:
            # Take one snapshot. Never read project metadata or unrelated chat contents.
            src.execute("BEGIN")
            for key, label, path in src.execute("""
                    SELECT p.id,p.name,r.path FROM projects p
                    JOIN project_roots r ON r.project_id=p.id
                    ORDER BY p.position,p.id,r.position"""):
                key = str(key) if type(key) is int else key
                project = projects.setdefault(key, dict(id=key, label=label, roots=[]))
                if path not in project["roots"]:
                    project["roots"].append(path)
            src.execute("SELECT id,project_id,cwd FROM threads LIMIT 0")
            for offset in range(0, len(ids), 400):
                batch = ids[offset:offset + 400]
                sql = "SELECT id,project_id,cwd FROM threads WHERE id IN (" + ",".join("?" for _ in batch) + ")"
                for tid, key, cwd in src.execute(sql, batch):
                    if key is not None:
                        # Unknown explicit projects must block inference by directory.
                        members.append((tid, str(key) if type(key) is int else key))
                    elif valid(cwd) and Path(cwd).is_absolute() and ".." not in Path(cwd).parts:
                        working[tid] = Path(cwd)
        data = dict(projects=list(projects.values()), members=members)
        parse(data)
    except (OSError, ValueError, sqlite3.Error):
        # Missing or incompatible local index. Keep the last good sidebar report.
        return dict(counts(0), index_unavailable=1, sidebar_unavailable=1)
    return sync(db, data, index=index, local_workspaces=working)


def sync(db, data, *, index, preview=False, local_workspaces=None):
    import discovery
    import store

    projects, members = parse(data)
    totals = counts(len(projects))
    local = local_workspaces is not None
    if local:
        totals["sidebar_unavailable"] = 0
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS project_folders(folder_id TEXT PRIMARY KEY,project_id TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS codex_desktop_projects(
        desktop_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, label TEXT NOT NULL, created_here INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS codex_desktop_members(
        external_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, automatic INTEGER NOT NULL)""")
    # The connector and local index use unrelated IDs. Keep one canonical
    # desktop row, promoting provisional keys once the connector sees the root.
    db.execute("""CREATE TABLE IF NOT EXISTS codex_index_projects(
        index_id TEXT PRIMARY KEY, desktop_id TEXT UNIQUE NOT NULL, provisional INTEGER NOT NULL)""")
    registry, identities = {}, {}
    for folder in db.execute("SELECT * FROM codex_folders"):
        registry[folder["path"]] = folder
        try:
            info = os.stat(folder["path"])
            identities[(info.st_dev, info.st_ino)] = folder
        except OSError:
            pass
    links = dict(db.execute("SELECT folder_id,project_id FROM project_folders"))
    by_id = {row["desktop_id"]:row for row in db.execute("SELECT * FROM codex_desktop_projects")}
    aliases = {row["index_id"]:row for row in db.execute("SELECT * FROM codex_index_projects")}
    by_desktop = {row["desktop_id"]:row for row in aliases.values()}
    by_target = defaultdict(list)
    for row in by_id.values():
        by_target[row["project_id"]].append(row)
    local_ids = set(store.project_ids(db))
    labels = {row[0].casefold() for row in db.execute("SELECT title FROM local_projects")}
    targets, roots = {}, defaultdict(set)
    folders_seen = set()
    claimed = set()
    for key, (label, paths) in projects.items():
        alias = aliases.get(key) if local else None
        if local:
            previous = by_id.get(alias["desktop_id"]) if alias else None
            if alias and not previous:
                totals["skipped"] += len(paths)
                continue
        else:
            previous = by_id.get(key)
        existing = {previous["project_id"]} if previous else set()
        selected = {}
        for root in paths:
            try:
                path = Path(root).resolve(strict=True)
                info = path.stat()
                if not stat.S_ISDIR(info.st_mode):
                    totals["skipped"] += 1
                    continue
                identity = (info.st_dev, info.st_ino)
            except (OSError, RuntimeError):
                # External drives can be off-line. Keep the sidebar reference
                # without making any directory or inferring chat matches.
                path, identity = Path(root), None
                totals["offline"] += 1
            folder = registry.get(str(path)) or identities.get(identity)
            if folder:
                if folder["hidden"] or (folder["inode"] is not None and identity != (folder["device"], folder["inode"])):
                    totals["skipped"] += 1
                    continue
                if folder["id"] in links:
                    existing.add(links[folder["id"]])
            selected[str(path)] = (root, identity, folder)
        if len(existing) > 1 or not existing.issubset(local_ids):
            totals["skipped"] += len(selected)
            continue
        if not selected:
            continue
        # Reuse a stable ID or an actual folder link, never a similar title.
        if existing:
            target = next(iter(existing))
            if target in claimed or (not previous and len(by_target[target]) > 1):
                totals["skipped"] += len(selected)
                continue
            if not previous and by_target[target]:
                previous = by_target[target][0]
                known = by_desktop.get(previous["desktop_id"])
                if local and known and known["index_id"] != key:
                    if known["index_id"] in projects:
                        # Two active projects cannot both own the same folder link.
                        totals["skipped"] += len(selected)
                        continue
                    db.execute("UPDATE codex_index_projects SET index_id=? WHERE index_id=?",
                               (key, known["index_id"]))
                    alias = known
                if not local:
                    if previous["desktop_id"] in projects:
                        totals["skipped"] += len(selected)
                        continue
                    db.execute("UPDATE codex_desktop_projects SET desktop_id=? WHERE desktop_id=?",
                               (key, previous["desktop_id"]))
                    db.execute("UPDATE codex_index_projects SET desktop_id=?,provisional=0 WHERE desktop_id=?",
                               (key, previous["desktop_id"]))
            owned = previous["created_here"] if previous else 0
            if owned and label != previous["label"]:
                db.execute("UPDATE local_projects SET title=? WHERE id=? AND title=?", (label, target, previous["label"]))
        else:
            totals["name_matches"] += label.casefold() in labels
            target = store.create_project(db, label, None, "")
            local_ids.add(target)
            owned = 1
            totals["created"] += 1
        claimed.add(target)
        if local:
            desktop_id = previous["desktop_id"] if previous else "index:" + str(uuid4())
            if not alias:
                db.execute("INSERT INTO codex_index_projects VALUES(?,?,?)", (key, desktop_id, int(not previous)))
        else:
            desktop_id = key
        db.execute("INSERT OR REPLACE INTO codex_desktop_projects VALUES(?,?,?,?)", (desktop_id, target, label, owned))
        totals["linked"] += 1
        targets[key] = target
        for path, (raw, identity, folder) in selected.items():
            name = label if len(paths) == 1 else Path(path).name
            if not folder:
                folder_id = str(uuid4())
                db.execute("INSERT INTO codex_folders(id,name,path) VALUES(?,?,?)", (folder_id, name, path))
                folder = db.execute("SELECT * FROM codex_folders WHERE id=?", (folder_id,)).fetchone()
                registry[path] = folder
                if identity:
                    identities[identity] = folder
                totals["new_folders"] += 1
            elif previous and len(paths) == 1 and folder["name"] == previous["label"] and name != folder["name"]:
                db.execute("UPDATE codex_folders SET name=? WHERE id=?", (name, folder["id"]))
            fid = folder["id"]
            db.execute("INSERT OR IGNORE INTO project_folders VALUES(?,?)", (fid, target))
            links[fid] = target
            folders_seen.add(fid)
            if identity:
                roots[Path(raw)].add(target)
                roots[Path(path)].add(target)
    totals["folders"] = len(folders_seen)
    chats = list(db.execute("SELECT external_id,project_id,source FROM conversations WHERE source='codex'"))
    if local:
        working = local_workspaces
    else:
        working, available = discovery.workspaces([c for c in chats if c["external_id"] not in members], index)
        totals["index_unavailable"] = int(not available)
    prior = {r["external_id"]:r for r in db.execute("SELECT * FROM codex_desktop_members")}
    totals["missing_chats"] = len({k for k, v in members.items() if v in targets} - {c["external_id"] for c in chats})
    for chat in chats:
        tid, current = chat["external_id"], chat["project_id"]
        saved = prior.get(tid)
        if tid in members:
            target = targets.get(members[tid])
            if not target:
                continue
            totals["direct"] += 1
        else:
            choices = roots.get(working.get(tid), ())
            if saved and saved["project_id"] not in choices:
                # An exact working directory is a fallback. It must never undo
                # an authoritative match made by the other sync path.
                if saved["project_id"] in claimed:
                    totals["matched" if current == saved["project_id"] else "kept_filing"] += 1
                continue
            if len(choices) != 1:
                continue
            target = next(iter(choices))
            totals["by_folder"] += 1
        # Respect manual moves, including putting an imported chat back in Inbox.
        automatic = (saved is None and current is None) or bool(
            saved and saved["automatic"] and current == saved["project_id"])
        if automatic and current != target:
            db.execute("UPDATE conversations SET project_id=? WHERE source='codex' AND external_id=? AND project_id IS ?",
                       (target, tid, current))
            totals["assigned"] += 1
            current = target
        totals["matched" if current == target else "kept_filing"] += 1
        db.execute("INSERT OR REPLACE INTO codex_desktop_members VALUES(?,?,?)", (tid, target, int(automatic)))
    report = dict(totals, finished=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    db.execute("INSERT OR REPLACE INTO workspace_settings VALUES('last_run.codex_folders',?)", (json.dumps(report),))
    if preview:
        db.rollback()
    return dict(totals)


def main():
    app = Path(__file__).resolve().parent
    parser = ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--database", type=Path, default=app / "data" / "workspace.sqlite3")
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    def verify():
        try:
            scan_library.verify_workspace(app, args.database, args.workspace)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            raise SystemExit("VERIFICATION_FAILED")
    verify()
    print("READY", flush=True)
    try:
        line = sys.stdin.buffer.readline(16 * 1024 * 1024)
        if not line.endswith(b"\n"):
            raise ValueError
        payload = json.loads(line)
        verify()
        import store
        with store.connection(args.database.resolve().as_uri() + "?mode=rw", uri=True) as db:
            result = sync(db, payload, index=Path.home()/".codex"/"state_5.sqlite", preview=args.preview)
        print(json.dumps(result), flush=True)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error):
        raise SystemExit("Codex folder import failed. No changes committed.")


if __name__ == "__main__":
    os.umask(0o077)
    main()
