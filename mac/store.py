"""SQLite catalog and app-owned workspace state."""

from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

import codex_folders
from imports import redact, timestamp

APP = Path(__file__).resolve().parent
CATALOG = json.loads((APP / "catalog.json").read_text(encoding="utf-8"))
COLLECTIONS = dict(CATALOG["collections"])
PROJECTS = {project["id"]: project for project in CATALOG["projects"]}
FEATURED = CATALOG["featured"]
SNAPSHOT = json.loads((APP / "codex-snapshot.json").read_text(encoding="utf-8"))
STATUS = ("Discovered", "In progress", "Paused", "Ready", "Completed")
NOTE_KINDS = ("Backlog", "Decision", "Technical report", "Research", "Idea")
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.ASCII | re.I)
PAGE_SIZE = 30
CONVERSATION_SORTS = {
    "newest": "c.updated DESC, c.id DESC",
    "oldest": "c.updated = 0, c.updated ASC, c.id ASC",
    "created-newest": "c.created DESC, c.id DESC",
    "created-oldest": "c.created = 0, c.created ASC, c.id ASC",
    "name-az": "c.title COLLATE NOCASE ASC, c.id ASC",
    "name-za": "c.title COLLATE NOCASE DESC, c.id DESC",
    "source": "c.source ASC, c.updated DESC, c.id DESC",
}
APP_ID = 0x50434331
DEFAULT_WORKSPACE_NAME = "Project Command Center"
ROOTS = {"@app": APP}

SCHEMA = f"""
PRAGMA application_id={APP_ID};
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL CHECK(source IN ('codex','chatgpt')),
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    updated INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL,
    messages TEXT NOT NULL,
    body TEXT NOT NULL,
    project_id TEXT,
    UNIQUE(source, external_id)
);
CREATE INDEX IF NOT EXISTS conversation_order ON conversations(updated DESC, id DESC);
CREATE INDEX IF NOT EXISTS conversation_title_order ON conversations(title COLLATE NOCASE, id);
CREATE INDEX IF NOT EXISTS conversation_source_order ON conversations(source, updated DESC, id DESC);
CREATE INDEX IF NOT EXISTS conversation_project ON conversations(project_id);
CREATE VIRTUAL TABLE IF NOT EXISTS conversation_search
    USING fts5(title, body, content='conversations', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS conversation_insert AFTER INSERT ON conversations BEGIN
    INSERT INTO conversation_search(rowid, title, body) VALUES (new.id, new.title, new.body);
END;
CREATE TRIGGER IF NOT EXISTS conversation_update AFTER UPDATE OF title, body ON conversations
WHEN new.title != old.title OR new.body != old.body BEGIN
    INSERT INTO conversation_search(conversation_search, rowid, title, body)
        VALUES ('delete', old.id, old.title, old.body);
    INSERT INTO conversation_search(rowid, title, body) VALUES (new.id, new.title, new.body);
END;
CREATE TABLE IF NOT EXISTS project_details (
    id TEXT PRIMARY KEY,
    objective TEXT NOT NULL,
    status TEXT NOT NULL,
    next TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    collection TEXT NOT NULL,
    parent TEXT REFERENCES local_projects(id)
);
CREATE TABLE IF NOT EXISTS workspace_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    project_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

UPSERT = """
INSERT INTO conversations(source, external_id, title, updated, archived, messages, body, created)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(source, external_id) DO UPDATE SET
    title = excluded.title, updated = excluded.updated, archived = excluded.archived,
    messages = excluded.messages, body = excluded.body,
    created = CASE WHEN excluded.created > 0 THEN excluded.created ELSE conversations.created END
WHERE (excluded.messages != '[]' OR conversations.messages = '[]')
    AND (excluded.updated > conversations.updated OR (
        excluded.updated = conversations.updated AND (
            excluded.title != conversations.title OR excluded.archived != conversations.archived
            OR excluded.messages != conversations.messages
        )
    )
)
"""


@contextmanager
def connection(path, *, uri=False):
    db = sqlite3.connect(path, timeout=8, uri=uri)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def prepare(path):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Choose an app database that is not a symbolic link.")
    if path.exists():
        if not path.is_file():
            raise ValueError("Choose an app database file.")
        with connection(path.as_uri() + "?mode=ro", uri=True) as db:
            identity = db.execute("PRAGMA application_id").fetchone()[0]
        if identity != APP_ID:
            raise ValueError("That file is not a Project Command Center database.")
        if path.stat().st_mode & 0o077:
            raise ValueError("The existing app database is readable by other local accounts.")
    else:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)

    with connection(path) as db:
        db.executescript(SCHEMA)
        if not any(row["name"] == "created" for row in db.execute("PRAGMA table_info(conversations)")):
            db.execute("ALTER TABLE conversations ADD COLUMN created INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE INDEX IF NOT EXISTS conversation_creation_order ON conversations(created DESC, id DESC)")
        codex_folders.prepare(db)
        for item in SNAPSHOT["threads"]:
            if UUID.fullmatch(item["id"]) and not db.execute(
                "SELECT 1 FROM conversations WHERE source='codex' AND external_id=?", (item["id"],)
            ).fetchone():
                upsert(
                    db, "codex", item["id"], redact(item["title"] or "Untitled Codex thread"),
                    timestamp(item["updated"]), int(item["archived"]), [],
                )


def upsert(db, source, external_id, title, updated, archived, messages, created=0):
    changed = db.execute(
        UPSERT,
        (
            source, external_id, title, updated, archived,
            json.dumps(messages, ensure_ascii=False),
            "\n".join(message["text"] for message in messages),
            created,
        ),
    ).rowcount
    if not changed and created:
        changed = db.execute(
            "UPDATE conversations SET created=? WHERE source=? AND external_id=? AND created=0",
            (created, source, external_id),
        ).rowcount
    return changed


def workspace_name(db):
    setting = db.execute("SELECT value FROM workspace_settings WHERE key='name'").fetchone()
    return setting["value"] if setting else DEFAULT_WORKSPACE_NAME


def rename_workspace(db, value):
    name = value or DEFAULT_WORKSPACE_NAME
    db.execute(
        "INSERT INTO workspace_settings(key,value) VALUES ('name',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (name,),
    )
    return name


def local_link(value):
    root, _, relative = value.partition("/")
    if root not in ROOTS:
        raise ValueError("Unknown catalog root.")
    base = ROOTS[root]
    path = (base / relative).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError("Catalog path is outside its root.")
    return path


def valid_web_link(value):
    if not value.startswith("https://"):
        return False
    url = urlsplit(value)
    return bool(url.hostname and not url.username and not url.password and not url.query and not url.fragment)


def project_ids(db):
    return (*PROJECTS, *(row["id"] for row in db.execute("SELECT id FROM local_projects ORDER BY rowid")))


def project_record(db, project_id):
    if project_id in PROJECTS:
        return PROJECTS[project_id]
    row = db.execute("SELECT * FROM local_projects WHERE id=?", (project_id,)).fetchone()
    return {**dict(row), "icon": "tool", "objective": "", "next": "", "links": []} if row else None


def create_project(db, title, parent, objective):
    if parent is not None:
        parent_record = project_record(db, parent)
        if parent_record is None:
            raise ValueError("Choose an available parent project.")
        collection = parent_record["collection"]
    else:
        collection = "workspace"
    project_id = str(uuid4())
    db.execute("INSERT INTO local_projects VALUES (?,?,?,?)", (project_id, title, collection, parent))
    db.execute("INSERT INTO project_details VALUES (?,?,?,?)", (project_id, objective, "Discovered", ""))
    return project_id


def get_project(db, project_id):
    seed = project_record(db, project_id)
    if seed is None:
        return None
    row = db.execute("SELECT * FROM project_details WHERE id=?", (project_id,)).fetchone()
    links = []
    for index, (label, value) in enumerate(seed["links"]):
        if value.startswith("@"):
            try:
                path = local_link(value)
                links.append(dict(id=index, label=label, value=str(path), available=path.is_dir(), kind="folder"))
            except (OSError, ValueError):
                links.append(dict(id=index, label=label, value="", available=False, kind="folder"))
        elif valid_web_link(value):
            links.append(dict(id=index, label=label, value=value, available=True, kind="web"))
    return {
        **{key: seed[key] for key in ("id", "title", "collection", "parent", "icon")},
        "status": row["status"] if row else "Discovered",
        "objective": row["objective"] if row else seed["objective"],
        "next": row["next"] if row else seed["next"],
        "links": links,
    }


def all_projects(db):
    return [get_project(db, key) for key in project_ids(db)]


def stats(db):
    counts = dict(db.execute("SELECT source, COUNT(*) FROM conversations GROUP BY source"))
    return {
        "projects": len(project_ids(db)),
        "codex": counts.get("codex", 0),
        "chatgpt": counts.get("chatgpt", 0),
        "inbox": db.execute("SELECT COUNT(*) FROM conversations WHERE project_id IS NULL").fetchone()[0],
    }


def project_keywords(db):
    """Load once per inbox page. No ranking data leaves the local database."""
    rules = [(p["id"], phrase.casefold()) for p in PROJECTS.values() for phrase in p["keywords"]]
    for row in db.execute("SELECT id, title FROM local_projects"):
        phrase = row["title"].strip().casefold()
        if len(phrase) >= 3 and any(char.isalnum() for char in phrase):
            rules.append((row["id"], phrase))
    return rules


def suggestion(rules, title, body=""):
    title = title.casefold()
    sample = body[:8000].casefold()
    matches = []
    for project_id, phrase in rules:
        rule = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
        if re.search(rule, title):
            matches.append((2, len(phrase), project_id, phrase, "title"))
        elif sample and len(phrase) >= 8 and re.search(rule, sample):
            matches.append((1, len(phrase), project_id, phrase, "text"))
    matches.sort(reverse=True)
    if not matches:
        return None
    score, length, project, phrase, field = matches[0]
    if any(other[:2] == (score, length) and other[2] != project for other in matches[1:]):
        return None
    return {"project": project, "phrase": phrase, "field": field}


def card(row, with_messages=False, rules=None):
    item = {key: row[key] for key in ("id", "source", "title", "updated", "created", "archived", "project_id")}
    if row["source"] == "codex" and UUID.fullmatch(row["external_id"]):
        item["thread_id"] = row["external_id"]
    if rules is not None and not row["project_id"]:
        item["suggestion"] = suggestion(rules, row["title"], row["sample"] if "sample" in row.keys() else row["body"])
    if with_messages:
        item["messages"] = json.loads(row["messages"])
    return item


def conversations(db, source="", query="", project="", inbox=False, page=1, sort="", created_after=None, created_before=None):
    fields = "c.id,c.source,c.external_id,c.title,c.updated,c.created,c.archived,c.project_id"
    if inbox:
        fields += ",substr(c.body,1,8000) AS sample"
    sql = f"SELECT {fields} FROM conversations c"
    filters = []
    values = []
    order = CONVERSATION_SORTS[sort or "newest"]
    if query:
        terms = re.findall(r"[^\W_]+", query, flags=re.UNICODE)[:12]
        if not terms:
            return {"items": [], "has_more": False}
        sql += " JOIN conversation_search ON c.id=conversation_search.rowid"
        filters.append("conversation_search MATCH ?")
        values.append(" AND ".join(f'"{term}"*' for term in terms))
        if not sort:
            order = "bm25(conversation_search, 5.0, 1.0), " + order
    if source:
        filters.append("c.source=?")
        values.append(source)
    if project:
        filters.append("c.project_id=?")
        values.append(project)
    if inbox:
        filters.append("c.project_id IS NULL")
    if created_after is not None:
        filters.append("c.created>0 AND c.created>=?")
        values.append(created_after)
    if created_before is not None:
        filters.append("c.created>0 AND c.created<?")
        values.append(created_before)
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    rows = db.execute(
        sql + f" ORDER BY {order} LIMIT ? OFFSET ?",
        [*values, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE],
    ).fetchall()
    rules = project_keywords(db) if inbox else None
    return {
        "items": [card(row, rules=rules) for row in rows[:PAGE_SIZE]],
        "has_more": len(rows) > PAGE_SIZE,
    }


def search_projects(db, query):
    terms = query.casefold().split()
    projects = [
        project
        for project in all_projects(db)
        if all(term in " ".join(
            (project["title"], COLLECTIONS[project["collection"]], project["objective"], project["next"])
        ).casefold() for term in terms)
    ]
    notes = []
    for row in db.execute("SELECT id, project_id, kind, title, body FROM notes ORDER BY id DESC"):
        if all(term in f"{row['title']} {row['body']}".casefold() for term in terms):
            notes.append({**dict(row), "body": row["body"][:210]})
        if len(notes) >= PAGE_SIZE:
            break
    return projects, notes
