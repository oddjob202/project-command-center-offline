"""Catalog and organize local raster images without changing their source files."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import TemporaryDirectory


DEFAULT_ROOT = Path.home() / ".codex" / "generated_images"
PAGE_SIZE = 24
MAX_SELECTION = 20000
MAX_IMAGE_BYTES = 64 * 1024 * 1024
# Keep desktop sources out of generic recursion, including on older servers.
# ZIP imports use managed=1 and ordinary user-attached folders use zero.
DESKTOP_SOURCE = 2
TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif",
}
ID = re.compile(r"[0-9a-f]{64}")
PRIVATE_WORDS = re.compile(r"(?:^|\W|_)(?:passwords?|credentials?|secrets?|api[-_ ]?keys?)(?:$|\W|_)", re.I)
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class ImageError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def prepare(db, default_root):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS image_sources (
            path TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            managed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS image_assets (
            id TEXT PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL REFERENCES image_sources(path),
            name TEXT NOT NULL,
            modified INTEGER NOT NULL,
            size INTEGER NOT NULL,
            available INTEGER NOT NULL DEFAULT 1,
            album TEXT COLLATE NOCASE,
            project_id TEXT
        );
        CREATE INDEX IF NOT EXISTS image_album ON image_assets(album);
        CREATE INDEX IF NOT EXISTS image_project ON image_assets(project_id);
        CREATE TABLE IF NOT EXISTS desktop_image_sources (
            path TEXT PRIMARY KEY, folder_id TEXT, device INTEGER NOT NULL, inode INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS desktop_image_filing (
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL
        );
    """)
    if not any(row["name"] == "managed" for row in db.execute("PRAGMA table_info(image_sources)")):
        db.execute("ALTER TABLE image_sources ADD COLUMN managed INTEGER NOT NULL DEFAULT 0")
    if default_root is not None:
        db.execute(
            "INSERT OR IGNORE INTO image_sources(path,name) VALUES (?,?)", (str(default_root.resolve()), "Codex")
        )


def eligible(part):
    return not part.startswith(".") and not PRIVATE_WORDS.search(part)


def image_type(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


@contextmanager
def open_image(root, path):
    relative = path.relative_to(root)
    with ExitStack() as stack:
        descriptor = os.open(root.anchor, DIRECTORY_FLAGS)
        stack.callback(os.close, descriptor)
        for part in (*root.parts[1:], *relative.parts[:-1]):
            descriptor = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
            stack.callback(os.close, descriptor)
        file_descriptor = os.open(relative.name, FILE_FLAGS, dir_fd=descriptor)
        try:
            info = os.fstat(file_descriptor)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_IMAGE_BYTES:
                raise OSError("Unsupported image file.")
            with os.fdopen(file_descriptor, "rb", closefd=False) as image:
                header = image.read(12)
                if image_type(header) != TYPES.get(path.suffix.lower()):
                    raise OSError("Unsupported image format.")
                image.seek(0)
                yield image, info
        finally:
            os.close(file_descriptor)


def asset_row(root, path, name, info):
    return sha256(os.fsencode(path)).hexdigest(), str(path), str(root), name, info.st_mtime_ns, info.st_size


def discover(root, managed_roots):
    if not root.is_dir() or root.is_symlink():
        return
    for directory, dirs, files in os.walk(root, followlinks=False):
        # A linked project may itself be a Command Center installation. Never
        # feed generated thumbnails or another library's export into the gallery.
        library = "SCAN-WITH-CODEX.md" in files or "command_center.py" in files
        dirs[:] = [
            name for name in dirs if eligible(name) and name not in {"node_modules", "__pycache__"}
            and not (library and name == "data")
            and Path(directory, name) not in managed_roots
        ]
        for name in files:
            path = Path(directory) / name
            if path.suffix.lower() not in TYPES or not eligible(name):
                continue
            try:
                str(path).encode("utf-8")
                with open_image(root, path) as (_, info):
                    yield asset_row(root, path, name, info)
            except (OSError, UnicodeError):
                continue


def bind_desktop(db, *, generated=False, project_count=None):
    """Opt in only the selected sources, by identity. Never follow future new projects implicitly."""
    selected = []
    if generated:
        selected.append((DEFAULT_ROOT, "Codex", None))
    if project_count is not None:
        folders = db.execute("""
            SELECT DISTINCT f.path,f.id FROM codex_folders f
            JOIN project_folders l ON l.folder_id=f.id
            JOIN codex_desktop_projects p ON p.project_id=l.project_id
            WHERE f.hidden=0
        """).fetchall()
        if len(folders) != project_count or not folders:
            raise ImageError(409, "The set of desktop projects has changed.")
        selected.extend((Path(f["path"]), "Project folder", f["id"]) for f in folders)
    for root, name, folder_id in selected:
        if (not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir()
                or root in (Path(root.anchor), Path.home(), Path.home() / "Desktop", Path.home() / "Documents")):
            raise ImageError(409, "Choose a specific existing image directory.")
        info = root.stat()
        old = db.execute("SELECT * FROM desktop_image_sources WHERE path=?", (str(root),)).fetchone()
        if old and (old["folder_id"], old["device"], old["inode"]) != (folder_id, info.st_dev, info.st_ino):
            raise ImageError(409, "An image source has changed.")
        source = db.execute("SELECT managed FROM image_sources WHERE path=?", (str(root),)).fetchone()
        if source and source["managed"] == 1:
            raise ImageError(409, "The selected folder is managed by the ZIP importer.")
        db.execute("""INSERT INTO image_sources(path,name,managed) VALUES(?,?,?)
                    ON CONFLICT(path) DO UPDATE SET managed=excluded.managed""", (str(root), name, DESKTOP_SOURCE))
        db.execute("INSERT OR IGNORE INTO desktop_image_sources VALUES(?,?,?,?)",
                   (str(root), folder_id, info.st_dev, info.st_ino))


def desktop_available(root, source):
    try:
        info = root.stat()
        return (stat.S_ISDIR(info.st_mode) and root.resolve(strict=True) == root and
                (info.st_dev, info.st_ino) == (source["device"], source["inode"]))
    except (OSError, RuntimeError):
        return False


def refresh_desktop(db):
    """Index only previously approved desktop roots. Leave manual album and project choices intact."""
    sources = db.execute("SELECT * FROM desktop_image_sources").fetchall()
    totals = dict(sources=len(sources), offline=0, generated=0, project_files=0, filed=0, added=0)
    if not sources:
        return totals
    roots = {Path(row[0]) for row in db.execute("SELECT path FROM image_sources WHERE managed!=0")}
    roots.update(Path(row[2]).parent for row in db.execute("PRAGMA database_list") if row[1] == "main" and row[2])
    assignments = dict(db.execute("SELECT external_id,project_id FROM conversations WHERE source='codex' AND project_id IS NOT NULL"))
    for source in sources:
        path, fid = source["path"], source["folder_id"]
        root = Path(path)
        target = None
        if fid:
            link = db.execute("""SELECT p.project_id FROM project_folders p JOIN codex_folders f ON f.id=p.folder_id
                                  WHERE p.folder_id=? AND f.path=? AND f.hidden=0""", (fid, path)).fetchone()
            target = link[0] if link else None
        db.execute("UPDATE image_assets SET available=0 WHERE source=? AND available=1", (path,))
        if (fid and not target) or not desktop_available(root, source):
            totals["offline"] += 1
            continue
        for row in discover(root, roots):
            asset_id = row[0]
            key = Path(row[1]).relative_to(root).parts[0]
            project = target if fid else assignments.get(key)
            saved = db.execute("""SELECT a.project_id,m.project_id AS previous FROM image_assets a
                                LEFT JOIN desktop_image_filing m ON m.id=a.id WHERE a.id=?""", (asset_id,)).fetchone()
            totals["added"] += int(saved is None)
            if saved and saved["project_id"] != saved["previous"]:
                # A user reassigned this file or deliberately removed a project.
                project = saved["project_id"]
            elif project:
                db.execute("INSERT OR REPLACE INTO desktop_image_filing VALUES(?,?)", (asset_id, project))
            elif saved:
                project = saved["project_id"]
            db.execute("""INSERT INTO image_assets(id,path,source,name,modified,size,project_id) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET available=1,source=excluded.source,
                         modified=excluded.modified,size=excluded.size,project_id=excluded.project_id""", (*row, project))
            totals["project_files" if fid else "generated"] += 1
            totals["filed"] += int(bool(project))
    return totals


def refresh(db, added_path=None, *, details=False):
    db.execute("BEGIN IMMEDIATE")
    if added_path is not None:
        db.execute(
            "INSERT OR IGNORE INTO image_sources(path,name) VALUES (?,?)",
            (str(added_path), added_path.name or str(added_path)),
        )
    sources = db.execute("SELECT path, managed FROM image_sources ORDER BY rowid").fetchall()
    managed_roots = {Path(source["path"]) for source in sources if source["managed"]}
    db.execute(
        "UPDATE image_assets SET available=0 WHERE available=1 AND source IN "
        "(SELECT path FROM image_sources WHERE managed=0)"
    )
    for source in sources:
        if source["managed"]:
            continue
        db.executemany(
            "INSERT INTO image_assets(id,path,source,name,modified,size) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET source=excluded.source, modified=excluded.modified, "
            "size=excluded.size, available=1 WHERE image_assets.available=0",
            discover(Path(source["path"]), managed_roots),
        )
    desktop = refresh_desktop(db)
    for root in (Path(s["path"]) for s in sources if s["managed"] == 1):
        rows = db.execute("SELECT id, path, available FROM image_assets WHERE source=?", (str(root),)).fetchall()
        for row in rows:
            try:
                with open_image(root, Path(row["path"])):
                    available = 1
            except (OSError, ValueError):
                available = 0
            if available != row["available"]:
                db.execute("UPDATE image_assets SET available=? WHERE id=?", (available, row["id"]))
    result = {"total": db.execute("SELECT COUNT(*) FROM image_assets WHERE available=1").fetchone()[0]}
    if details:
        result.update(desktop)
        result["offline"] += sum(not Path(s["path"]).is_dir() for s in sources if not s["managed"])
    return result


def attach(db, value):
    if not isinstance(value, str) or not value or len(value) > 4096 or "\x00" in value:
        raise ImageError(400, "Enter an absolute path to an existing image folder.")
    try:
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise ImageError(400, "Enter an absolute path to an existing image folder.")
        path = path.resolve(strict=True)
        if not path.is_dir():
            raise ImageError(400, "Choose a folder.")
    except (OSError, RuntimeError, ValueError) as error:
        raise ImageError(404, "The selected folder is unavailable.") from error
    return refresh(db, path)


def listing(db, query, album, project, page):
    where = ["i.available=1"]
    values = []
    if query:
        where.append("(instr(lower(i.name), lower(?)) OR instr(lower(coalesce(i.album,'')), lower(?)) "
                     "OR instr(lower(s.name), lower(?)))")
        values.extend([query] * 3)
    if album:
        where.append("i.album IS NULL" if album == "unassigned" else "i.album=?")
        if album != "unassigned":
            values.append(album.removeprefix("album:"))
    if project:
        where.append("i.project_id IS NULL" if project == "unassigned" else "i.project_id=?")
        if project != "unassigned":
            values.append(project)
    sql = " FROM image_assets i JOIN image_sources s ON i.source=s.path WHERE " + " AND ".join(where)
    count = db.execute("SELECT COUNT(*)" + sql, values).fetchone()[0]
    page = min(page, max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE))
    rows = db.execute(
        "SELECT i.id,i.name,i.album,i.project_id,s.name AS source" + sql +
        " ORDER BY i.modified DESC,i.id LIMIT ? OFFSET ?", [*values, PAGE_SIZE, (page - 1) * PAGE_SIZE]
    )
    albums = db.execute(
        "SELECT DISTINCT album FROM image_assets WHERE available=1 AND album IS NOT NULL ORDER BY album"
    )
    return {
        "items": [dict(row) for row in rows],
        "albums": [row["album"] for row in albums],
        "total": count,
        "page": page,
        "has_more": page * PAGE_SIZE < count,
    }


def assign(db, payload, projects):
    ids = payload.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_SELECTION or any(
        not isinstance(value, str) or not ID.fullmatch(value) for value in ids
    ):
        raise ImageError(400, f"Select between 1 and {MAX_SELECTION:,} images.")
    updates = {}
    if "album" in payload:
        album = payload["album"]
        if album is not None and (
            not isinstance(album, str) or len(album) > 80 or not album.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in album)
        ):
            raise ImageError(400, "Enter an album name up to 80 characters.")
        updates["album"] = album.strip() if album else None
    if "project" in payload:
        project = payload["project"]
        if project is not None and (not isinstance(project, str) or project not in projects):
            raise ImageError(400, "Choose a project.")
        updates["project_id"] = project
    if not updates:
        raise ImageError(400, "Choose an album or a project to apply.")
    ids = list(dict.fromkeys(ids))
    changed = 0
    for offset in range(0, len(ids), 250):
        batch = ids[offset:offset + 250]
        changed += db.execute(
            "UPDATE image_assets SET " + ", ".join(f"{field}=?" for field in updates) +
            " WHERE available=1 AND id IN (" + ",".join("?" for _ in batch) + ")",
            [*updates.values(), *batch],
        ).rowcount
    if changed != len(ids):
        raise ImageError(404, "Some selected images are no longer available. Refresh the library.")
    return {"updated": changed}


def image_data(db, cache, image_id, thumbnail):
    if not isinstance(image_id, str) or not ID.fullmatch(image_id):
        raise ImageError(404, "Image unavailable.")
    row = db.execute("SELECT * FROM image_assets WHERE id=? AND available=1", (image_id,)).fetchone()
    if row is None:
        raise ImageError(404, "Image unavailable.")
    path = Path(row["path"])
    bound = db.execute("SELECT * FROM desktop_image_sources WHERE path=?", (row["source"],)).fetchone()
    if bound and not desktop_available(Path(row["source"]), bound):
        raise ImageError(404, "This image folder is unavailable or has been replaced.")
    try:
        with open_image(Path(row["source"]), path) as (image, info):
            if thumbnail:
                return preview(cache, image_id, path.suffix.lower(), image, info), "image/jpeg"
            body = image.read(MAX_IMAGE_BYTES + 1)
            if len(body) > MAX_IMAGE_BYTES:
                raise OSError("Image exceeds the file size limit.")
            return body, TYPES[path.suffix.lower()]
    except (OSError, ValueError) as error:
        raise ImageError(404, "Image unavailable. Its folder or file may have changed.") from error


def preview(cache, image_id, suffix, image, info):
    cache.mkdir(mode=0o700, exist_ok=True)
    if cache.is_symlink() or cache.stat().st_mode & 0o077:
        raise OSError("The thumbnail folder must be private.")
    thumbnail = cache / f"{image_id}-{info.st_mtime_ns}-{info.st_size}.jpg"
    if thumbnail.is_file():
        return thumbnail.read_bytes()
    try:
        with TemporaryDirectory(dir=cache) as scratch:
            source = Path(scratch) / f"source{suffix}"
            result = Path(scratch) / "preview.jpg"
            source.write_bytes(image.read(MAX_IMAGE_BYTES + 1))
            subprocess.run(
                ["/usr/bin/sips", "-Z", "480", "-s", "format", "jpeg", str(source), "--out", str(result)],
                check=True, timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            result.replace(thumbnail)
    except (OSError, subprocess.SubprocessError) as error:
        raise ImageError(422, "This image could not be previewed.") from error
    return thumbnail.read_bytes()
