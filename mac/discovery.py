"""Local, read-only project suggestions and explicit, transactional approval."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import stat
from unicodedata import normalize

import codex_folders
from imports import redact
import store


INDEX = Path.home() / ".codex" / "state_5.sqlite"
MAX_FOLDERS = 200
SKIP = {"node_modules", "venv", "__pycache__", "build", "dist", "target", "vendor", "data"}
STOP = set("""
a about add after again all also am an and any are as ask at be been best build but by can change chat
chatgpt check choose code codex come compare continue conversation could create design did do does down
draft edit email explain file find first fix for from get give go good guide help here how i ideas if image
images in into is it its just like list look make me more my need new no not now of on one open or other
our out please project prompt put re read report request review run s save scan search see set should so
some step steps summary support t tell text than that the their them then there these they this to tool try
turn up update use using want was we what when where which who why will with work workspace would write
you your instructions follow library verify untitled assistant user via way rewrite question questions
""".split())
WORD = re.compile(r"[^\W_]+", re.UNICODE)
BREAK = STOP - {"of", "and", "for"}


class Problem(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status
        super().__init__(message)


def words(text):
    return WORD.findall(normalize("NFKC", text).casefold())


def canonical(text):
    return " ".join(words(text))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def linked(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_folders'").fetchone():
        return {}
    return {row["folder_id"]: row["project_id"] for row in db.execute(
        "SELECT folder_id, project_id FROM project_folders JOIN codex_folders ON id=folder_id WHERE hidden=0")}


def project_folders(db, project):
    assignments = linked(db)
    return [dict(row) for row in db.execute("SELECT id,name,path FROM codex_folders WHERE hidden=0 ORDER BY name")
            if assignments.get(row["id"]) == project]


def workspaces(rows, index):
    """Only consult local working-directory metadata for Codex IDs already in this library."""
    ids = [r["external_id"] for r in rows if r["source"] == "codex" and store.UUID.fullmatch(r["external_id"])]
    folders = {}
    if not ids:
        return folders, True
    if not index or not index.is_file():
        return folders, False
    try:
        src = sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            for offset in range(0, len(ids), 400):
                batch = ids[offset:offset + 400]
                sql = "SELECT id,cwd FROM threads WHERE id IN (" + ",".join("?" for _ in batch) + ")"
                for key, cwd in src.execute(sql, batch):
                    if not cwd or not isinstance(cwd, str) or not cwd.startswith("/"):
                        continue
                    path = Path(cwd)
                    # Default per-chat scratch directories aren't project folders.
                    if (len(path.parts) < 4 or path in (store.APP, Path.home()) or
                            path.name.casefold() in {"desktop","downloads","documents","codex","projects","tmp"} or
                            any(part.startswith(".") for part in path.parts) or
                            re.search(r"/Codex/\d{4}-\d{2}-\d{2}(/|$)", cwd, re.I)):
                        continue
                    folders[key] = path
        finally:
            src.close()
    except (OSError, ValueError, sqlite3.Error):
        return {}, False
    return folders, True


def directory_options(root, chosen, warnings):
    """Only names and directory metadata, no file contents or recursive traversal."""
    for parent, children in [(root, True), *chosen]:
        if parent != root:
            yield parent
        if not children:
            continue
        try:
            if not parent.is_dir() or parent.is_symlink():
                continue
            count = 0
            for path in sorted(parent.iterdir(), key=lambda p: p.name):
                if (path.name.startswith(".") or path.name in SKIP
                        or path.is_symlink() or not path.is_dir()):
                    continue
                if count >= MAX_FOLDERS:
                    warnings.add(f"Only the first {MAX_FOLDERS} subfolders in each directory were considered.")
                    break
                yield path
                count += 1
        except OSError:
            warnings.add("Some project folders could not be listed.")


def title_candidates(rows):
    """Find repeated, meaningful title phrases. Count a phrase at most once per chat."""
    counts = Counter()
    spellings = {}
    for row in rows:
        tokens = WORD.findall(normalize("NFKC", row["title"]))[:24]
        seen = set()
        for end, token in enumerate(tokens, 1):
            if len(token) < 2 or not token.isalpha() or token.casefold() in STOP:
                continue
            for size in range(1, min(end, 4) + 1):
                original = tokens[end-size:end]
                phrase = " ".join(original).casefold()
                if (original[0].casefold() in STOP or not original[0].isalpha()
                        or len(original[0]) < 2 or len(phrase) > 64 or len(phrase) < 4):
                    continue
                if size == 1 and len(phrase) < 5:
                    continue
                if size > 1 and any(t.casefold() in BREAK for t in original[1:-1]):
                    continue
                seen.add(phrase)
                spellings.setdefault(phrase, " ".join(original))
        counts.update(seen)
    return {phrase: (spellings[phrase], count) for phrase, count in counts.items()
            if count >= (2 if " " in phrase else 5)}


def preview(db, root, chosen=(), index=INDEX):
    rows = list(db.execute(
        "SELECT id,source,external_id,title,updated,substr(body,1,8000) AS sample FROM conversations "
        "WHERE project_id IS NULL ORDER BY updated DESC,id DESC"))
    existing = {p["id"]: p for p in store.all_projects(db)}
    named = defaultdict(list)
    for key, project in existing.items():
        named[canonical(project["title"])].append(key)
    warnings = set()
    working, available = workspaces(rows, index)
    if not available:
        warnings.add("Codex working directories were unavailable. Other matches are still shown.")
    registry = {Path(r["path"]): r["id"] for r in db.execute("SELECT id,path FROM codex_folders WHERE hidden=0")}
    approved = linked(db)
    topics = {}
    phrases = {}
    folder_keys = {}
    def topic(label, project=None):
        name = canonical(label)
        if not name:
            return None
        if project is None and len(named[name]) == 1:
            project = named[name][0]
        if project:
            label = existing[project]["title"]
        key = "p:" + project if project else "s:" + digest(name)[:24]
        if key not in topics:
            topics[key] = dict(key=key, name=label[:100], existing=project, parent=None, folders=[], chats=[])
        if len(named[name]) < 2:
            phrases[name] = key
        return key

    for pid, project in existing.items():
        key = topic(project["title"], pid)
        if key and project["parent"]:
            topics[key]["parent"] = "p:" + project["parent"]

    paths = dict.fromkeys([*registry, *directory_options(root, chosen, warnings), *working.values()])
    for path in paths:
        try:
            if (not path.is_absolute() or path.name.startswith(".") or path.is_symlink()
                    or path.resolve(strict=True) != path or not stat.S_ISDIR((info := path.stat()).st_mode)):
                continue
        except (OSError, ValueError, RuntimeError):
            if path in registry or any(path == pick for pick, _ in chosen):
                warnings.add("An unavailable folder was skipped.")
            continue
        project = approved.get(registry.get(path))
        label = redact(re.sub(r"[_-]+", " ", path.name)).strip()
        if project not in existing:
            project = None
        key = topic(label, project)
        if not key:
            continue
        folder_keys[path] = key
        if not project:
            topics[key]["folders"].append(dict(key=digest([str(path), info.st_dev, info.st_ino])[:24],
                                               path=str(path), name=path.name))

    seeds = title_candidates(rows)
    for phrase in sorted(seeds):
        if phrase in phrases or phrase in named:
            continue
        label = seeds[phrase][0]
        topic(label[0].upper() + label[1:])
    prepared = [(r, " " + canonical(r["title"]) + " ") for r in rows]
    # Prefer specific phrases. A one-off subgroup falls back to a broader repeated match.
    phrase_list = [(p, " " + p + " ", key) for p, key in sorted(phrases.items()) if len(p) >= 3]
    named_phrases = {p for p, _, k in phrase_list if topics[k]["existing"] or topics[k]["folders"]}
    choices = {}
    support = Counter()
    for row, title in prepared:
        folder = folder_keys.get(working.get(row["external_id"])) if row["source"] == "codex" else None
        if folder:
            choices[row["id"]] = [(folder, "folder", "")]
            continue
        hits = []
        for phrase, needle, key in phrase_list:
            if needle in title:
                parts = phrase.split()
                anchored = phrase in named_phrases or any(
                    " ".join(parts[:i]) in named_phrases for i in range(1, len(parts)))
                rank = (anchored, len(parts), seeds.get(phrase, (None, 0))[1])
                hits.append((rank, key, "title", phrase))
        # A single generic title word shouldn't hide a named folder mentioned in the text.
        strong_title = any(rank[0] or rank[1] > 1 for rank, *_ in hits)
        if not strong_title and row["sample"]:
            body = " " + canonical(row["sample"]) + " "
            for phrase, needle, key in phrase_list:
                group = topics[key]
                known = bool(group["existing"] or group["folders"])
                if (known and len(phrase) >= 5 or " " in phrase and len(phrase) >= 9) and needle in body:
                    hits.append(((known, len(phrase.split()), 0), key, "messages", phrase))
        hits.sort(reverse=True)
        if len(hits) > 1 and hits[0][0] == hits[1][0] and hits[0][1] != hits[1][1]:
            continue
        if hits:
            choices[row["id"]] = [hit[1:] for hit in hits]
            if hits[0][2] == "title":
                support[hits[0][1]] += 1

    for row, _ in prepared:
        for key, reason, phrase in choices.get(row["id"], []):
            group = topics[key]
            if not (group["existing"] or group["folders"] or support[key] >= (2 if " " in phrase else 4)):
                continue
            group["chats"].append(dict(id=row["id"], title=row["title"][:320], source=row["source"],
                                       reason=reason, phrase=phrase, title_only=not bool(row["sample"])))
            break

    # Nest by actual directory containment, then by a shared, supported title prefix.
    for path, key in folder_keys.items():
        group = topics[key]
        if not group["existing"] and len(group["folders"]) == 1:
            group["parent"] = next((folder_keys[p] for p in path.parents if p in folder_keys and folder_keys[p] != key), None)
    active = {key for key, g in topics.items() if g["chats"] or g["folders"]}
    descendants = Counter()
    for key in active:
        tokens = canonical(topics[key]["name"]).split()
        descendants.update(" ".join(tokens[:i]) for i in range(2, len(tokens)))
    for key in sorted(active):
        group = topics[key]
        if group["existing"] or group["folders"]:
            continue
        parts = canonical(group["name"]).split()
        for size in range(len(parts)-1, 0, -1):
            value = " ".join(parts[:size])
            parent = phrases.get(value)
            if not parent or parent == key:
                continue
            if (topics[parent]["existing"] or parent in active or
                    descendants[value] >= 2):
                group["parent"] = parent
                active.add(parent)
                break
    # A folder name may repeat at different depths. Never emit a cyclic hierarchy.
    for key in sorted(active):
        current, seen = key, set()
        while current and current in topics:
            if current in seen:
                topics[key]["parent"] = None
                break
            seen.add(current)
            current = topics[current]["parent"]
    groups = [topics[key] for key in sorted(active)]
    groups.sort(key=lambda g: (-len(g["chats"]), not g["folders"], g["name"].casefold()))
    projects = [dict(key="p:"+key, name=p["title"], parent="p:"+p["parent"] if p["parent"] else None)
                for key, p in existing.items()]
    result = dict(groups=groups, projects=projects, total=len(rows),
                  matched=sum(len(g["chats"]) for g in groups),
                  title_only=sum(not r["sample"] for r in rows), warnings=sorted(warnings))
    if chosen:
        result["focus"] = folder_keys.get(chosen[-1][0])
    result["revision"] = digest([result, [(r["id"],r["updated"]) for r in rows]])
    return result


def approve(db, root, chosen, payload, index=INDEX):
    """Recheck the proposal under a write lock. The caller commits or rolls back the whole batch."""
    selected = payload.get("groups")
    if not isinstance(selected, list) or not selected:
        raise Problem("Select at least one conversation or folder.")
    db.execute("BEGIN IMMEDIATE")
    current = preview(db, root, chosen, index)
    if payload.get("revision") != current["revision"]:
        raise Problem("The library or folders changed. Refresh suggestions and review your choices again.", 409)
    offered = {g["key"]: g for g in current["groups"]}
    projects = {p["key"]: p for p in current["projects"]}
    names = {(p["parent"], canonical(p["name"])) for p in projects.values()}
    plan = {}
    required = set()
    for item in selected:
        if not isinstance(item, dict):
            raise Problem("Invalid selection.")
        key = item.get("key")
        if not isinstance(key, str) or key not in offered or key in plan:
            raise Problem("Choose a suggested project once.")
        group = offered[key]
        parent, name = item.get("parent"), item.get("name")
        if parent is not None and not isinstance(parent, str):
            raise Problem("Invalid parent project.")
        if key in projects:
            if name != group["name"] or parent != group["parent"]:
                raise Problem("Existing projects cannot be changed in this review.")
        else:
            if (not isinstance(name, str) or len(name) > 100 or not canonical(name)
                    or not name.isprintable() or name.strip() != name or redact(name) != name):
                raise Problem("Use a project name of 1–100 characters without private credentials.")
            pair = (parent, canonical(name))
            if pair in names:
                raise Problem("Two projects have the same name under one parent. Change a name or parent.")
            names.add(pair)
        for field, identity, kind in (("chats", "id", int), ("folders", "key", str)):
            items = item.get(field)
            allowed = {row[identity] for row in group[field]}
            if (not isinstance(items, list) or any(type(i) is not kind or i not in allowed for i in items)
                    or len(set(items)) != len(items)):
                raise Problem("Only select items from the matching project.")
            if items:
                required.add(key)
        plan[key] = item
    # Sort parents first, rejecting cycles, unattached blank projects and missing parents.
    order = []
    visited = set()
    for key in sorted(required):
        chain = []
        while key not in visited:
            if key not in plan or key in chain or len(chain) >= 32:
                raise Problem("Review the project hierarchy and choose a valid parent.")
            chain.append(key)
            parent = plan[key]["parent"]
            if key in projects or not parent or parent in projects:
                break
            key = parent
        order.extend(reversed(chain))
        visited.update(chain)
    if visited != set(plan):
        raise Problem("Select chats or a folder for each project, or include it as a parent.")
    ids = {key: key[2:] for key in projects}
    created = filed = attached = 0
    for key in order:
        item = plan[key]
        if key not in ids:
            ids[key] = store.create_project(db, item["name"], ids.get(item["parent"]), "")
            created += 1
        for chat in item["chats"]:
            changed = db.execute("UPDATE conversations SET project_id=? WHERE id=? AND project_id IS NULL",
                                 (ids[key],chat)).rowcount
            if changed != 1:
                raise Problem("A chat has already been filed. Refresh suggestions and try again.", 409)
            filed += 1
        if item["folders"]:
            db.execute("CREATE TABLE IF NOT EXISTS project_folders (folder_id TEXT PRIMARY KEY, project_id TEXT NOT NULL)")
            paths = {f["key"]:f["path"] for f in offered[key]["folders"]}
            for folder in item["folders"]:
                path = paths[folder]
                info = Path(path).lstat()
                if not stat.S_ISDIR(info.st_mode) or digest([path, info.st_dev, info.st_ino])[:24] != folder:
                    raise Problem("A folder changed. Refresh suggestions and try again.", 409)
                fid = codex_folders.attach(db, path)["id"]
                if fid in linked(db):
                    raise Problem("This folder is already linked to a project.", 409)
                db.execute("INSERT INTO project_folders VALUES (?,?)", (fid, ids[key]))
                attached += 1
    return dict(created=created, filed=filed, attached=attached)
