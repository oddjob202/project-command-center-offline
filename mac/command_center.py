"""Run Project Command Center on the Mac's loopback interface."""

import argparse
import fcntl
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import signal
import shutil
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryFile
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import update_boot


def _installation():
    # Acquire before importing any managed module other than the fixed recovery
    # code. A second portable server can read the app but prevents an update.
    if hasattr(sys, "_cc_restart"):
        return sys._cc_restart
    root = Path(__file__).resolve().parent
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(fd, fcntl.LOCK_SH)
    if os.path.lexists(root / ".cc-updates" / "pending.json"):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if update_boot.recover(root):
            # This script itself might have been replaced. Re-read it.
            os.environ["CC_RECOVERED"] = "1"
            os.execv(sys.executable, [sys.executable, "-B", str(root / "command_center.py"), *sys.argv[1:]])
        fcntl.flock(fd, fcntl.LOCK_SH)
    return fd, None, "recovered" if os.environ.pop("CC_RECOVERED", "") else "normal"


if __name__ == "__main__":
    _app_fd, _listener, _startup = _installation()
else:
    _app_fd, _listener, _startup = None, None, "normal"


import update_feed
import update_install
import update_manager
import appearance
import codex_desktop
import codex_folders
import discovery
import image_library
import image_zip
import library_storage
import project_sync
import resume
import share_package
from imports import MAX_IMPORT, parse_export, redact
import scan_library
from scan.receive import library_lock
import store

STATIC = {
    "/updates.js": ("updates.js", "text/javascript; charset=utf-8"),
    "/updates.css": ("updates.css", "text/css; charset=utf-8"),
    "/guide.html": ("guide.html", "text/html; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/theme.css": ("theme.css", "text/css; charset=utf-8"),
    "/appearance.css": ("appearance.css", "text/css; charset=utf-8"),
    "/appearance.js": ("appearance.js", "text/javascript; charset=utf-8"),
    "/share.css": ("share.css", "text/css; charset=utf-8"),
    "/share.js": ("share.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/resume.js": ("resume.js", "text/javascript; charset=utf-8"),
    "/storage-manager.css": ("storage-manager.css", "text/css; charset=utf-8"),
    "/recovery.js": ("recovery.js", "text/javascript; charset=utf-8"),
    "/storage-manager.js": ("storage-manager.js", "text/javascript; charset=utf-8"),
    "/discovery.js": ("discovery.js", "text/javascript; charset=utf-8"),
    "/project-sync.js": ("project-sync.js", "text/javascript; charset=utf-8"),
    **{f"/{name}": (name, "image/jpeg") for name in appearance.ARTWORK_FILES.values()},
}
MAX_FORM = 128 * 1024
SOURCE_NAMES = {"", "codex", "chatgpt"}


def scan_prompt(code):
    return (
        f"Follow SCAN-WITH-CODEX.md. Verify workspace {code} before reading any history. "
        "Stop if verification fails. Otherwise scan my ChatGPT and Codex libraries, "
        "save them locally and report coverage."
    )


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def sync_now(storage, payload):
    """Sync the library bound to this tab, using this server's trusted code."""
    if not isinstance(payload, dict) or set(payload) != {"workspace"}:
        raise RequestError(400, "Refresh Command Center before syncing.")
    database = storage.database

    def verify():
        storage.check()
        try:
            scan_library.verify_destination(storage.root, database, payload["workspace"])
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            raise RequestError(409, "The library could not be verified. Check Storage and reload this tab.") from exc

    verify()
    try:
        with library_lock(database.parent / "library-scan"):
            verify()
            codex = Path.home() / ".codex"
            index = codex / "state_5.sqlite"
            errors = []
            chats, folders, images = {}, {}, {}
            # Preserve successful stages and their timestamps if another source
            # is offline. Never read the ChatGPT checkpoints on the local path.
            if index.is_file():
                try:
                    chats = scan_library.import_rows(database, "codex", scan_library.codex_rows(codex))
                except (OSError, ValueError, sqlite3.Error):
                    errors.append("Codex history")
                verify()
                try:
                    with storage.connection() as db:
                        folders = codex_desktop.sync_local(db, index)
                    if folders.get("sidebar_unavailable"):
                        errors.append("Codex folders")
                except (OSError, ValueError, sqlite3.Error):
                    errors.append("Codex folders")
            else:
                errors.extend(["Codex history", "Codex folders"])
            verify()
            try:
                storage.prepare_images()
                with storage.connection() as db:
                    images = image_library.refresh(db, details=True)
            except (OSError, ValueError, image_library.ImageError, sqlite3.Error):
                errors.append("Images")
            result = dict(codex=chats, folders=folders, images=images, errors=errors,
                          finished=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            with storage.connection() as db:
                db.execute("INSERT OR REPLACE INTO workspace_settings(key,value) VALUES ('last_run.local',?)",
                           (json.dumps(result),))
            return result
    except BlockingIOError as exc:
        raise RequestError(409, "This library is already syncing. Check View scan results in a moment.") from exc


def text_field(payload, key, limit, required=False):
    value = payload.get(key)
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise RequestError(400, f"Check the {key} field.")
    return redact(value.strip())


class Server(ThreadingHTTPServer):
    daemon_threads = True
    pinned = None

    def __init__(self, port, database, project_root=codex_folders.DEFAULT_ROOT):
        self.libraries = library_storage.Libraries(database)
        self.project_root = Path(os.path.abspath(project_root))
        self.pending_update = None
        self.updates = update_manager.Manager(database)
        super().__init__(("127.0.0.1", port), Handler, bind_and_activate=_listener is None)
        if _listener is not None:
            self.socket.close()
            self.socket = socket.socket(fileno=os.dup(_listener))
            self.server_address = self.socket.getsockname()
            self.server_name, self.server_port = self.server_address
            if self.server_address != ("127.0.0.1", port):
                raise ValueError("Update listener mismatch.")
        self.authority = f"127.0.0.1:{self.server_port}"


    def queue_update(self, version, archive):
        self.pending_update = version, archive


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_args):
        # Request URLs can contain private search terms.
        return

    def respond(self, status, body, content_type, *, guide=False, download=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; frame-ancestors 'none'" if guide else
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def json(self, body, status=200):
        self.respond(status, json.dumps(body, ensure_ascii=True).encode("ascii"), "application/json; charset=utf-8")

    def do_GET(self):
        self.handle_request(False)

    def do_POST(self):
        self.handle_request(True)

    def handle_request(self, write):
        try:
            if self.headers.get_all("Host") != [self.server.authority]:
                raise RequestError(403, "Use the loopback address printed by the app.")
            target = urlsplit(self.path)
            if target.netloc or target.scheme:
                raise RequestError(400, "Invalid request path.")
            if self.server.pinned:
                primary = self.server.libraries.get("")
                if scan_library.workspace_code(primary.root, primary.database) != self.server.pinned:
                    raise RequestError(409, "The original library is offline or has changed.")
            if write:
                origin = f"http://{self.server.authority}"
                if self.headers.get_all("Origin") != [origin] or self.headers.get("X-Command-Center") != "local":
                    raise RequestError(403, "Open Command Center at its local address to make changes.")
            elif target.path in STATIC:
                name, mime = STATIC[target.path]
                self.respond(200, (store.APP / "static" / name).read_bytes(), mime, guide=name == "guide.html")
                return

            if target.path == "/api/updates" or target.path.startswith("/api/updates/"):
                if target.query:
                    raise RequestError(400, "Updates apply to the running app only.")
                self.server.libraries.get("").check()
                if not write and target.path == "/api/updates":
                    return self.json(self.server.updates.status())
                if write and target.path.startswith("/api/updates/"):
                    try:
                        action = target.path[len("/api/updates/"):]
                        return self.json(self.server.updates.post(action, json.loads(self.read_body(1024))))
                    except update_manager.Problem as error:
                        raise RequestError(409, str(error)) from None
                raise RequestError(404, "Unknown update action.")

            # Sharing uses the running installation's code only. Never open
            # the selected library or accept a source or destination path.
            if target.path == "/api/share" or target.path.startswith("/api/share/"):
                if target.query:
                    raise RequestError(400, "Share does not take a library or a path.")
                return self.share(target.path, write)

            query = parse_qs(target.query, keep_blank_values=True, max_num_fields=12)
            keys = query.pop("library", [""])
            if len(keys) != 1:
                raise RequestError(400, "Choose one library.")
            self.storage = self.server.libraries.get(keys[0])
            # A library created in Finder may never have run its own launcher.
            if target.path == "/api/images" or target.path.startswith("/api/images/"):
                self.storage.prepare_images()
            if write:
                if target.path == "/api/images/import-zip":
                    self.json(self.import_image_zip())
                    return
                limit = {
                    "/api/import": MAX_IMPORT,
                    "/api/discovery/apply": 2 * 1024 * 1024,
                    "/api/images/assign": 2 * 1024 * 1024,
                }.get(target.path, MAX_FORM)
                payload = self.read_body(limit)
                with self.storage.connection() as db:
                    result = self.write_route(db, target.path, payload)
                self.json(result)
            else:
                params = {key: values[0] for key, values in query.items()}
                with self.storage.connection() as db:
                    if target.path == "/api/images/file":
                        body, content_type = image_library.image_data(
                            db, self.storage.database.parent / "image-thumbnails", params.get("id"),
                            params.get("thumbnail") == "1",
                        )
                    else:
                        result = self.read_route(db, target.path, params)
                if target.path == "/api/images/file":
                    self.respond(200, body, content_type)
                    return
                self.json(result)
        except (RequestError, codex_folders.FolderError, image_library.ImageError,
                discovery.Problem, project_sync.Problem) as error:
            self.json({"error": error.message}, error.status)
        except (ValueError, RecursionError):
            self.json({"error": "Invalid request."}, 400)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            return
        except (OSError, sqlite3.Error):
            self.json({"error": "A local database or file operation failed."}, 500)

    def share(self, path, write):
        try:
            if write:
                payload = json.loads(self.read_body(1024))
                if path == "/api/share" and payload == {}:
                    return self.json(share_package.create(store.APP))
                if path == "/api/share/reveal" and isinstance(payload, dict) and set(payload) == {"digest"}:
                    library_storage.reveal(share_package.locate(store.APP, payload["digest"]))
                    return self.json({"ok": True})
                raise RequestError(400, "Use Share to create a new blank ZIP.")
            if path.startswith("/api/share/"):
                digest = path[len("/api/share/"):]
                data = share_package.download(store.APP, digest)
                return self.respond(200, data, "application/zip",
                                    download=f"Command-Center-Blank-Mac-{digest[:16]}.zip")
            raise RequestError(405, "Use the Share button to create a blank ZIP.")
        except share_package.Problem as error:
            raise RequestError(409, str(error)) from error

    def body_length(self):
        lengths = self.headers.get_all("Content-Length")
        if not lengths or len(lengths) != 1 or self.headers.get("Transfer-Encoding"):
            raise RequestError(411, "A bounded request body is required.")
        if not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 20:
            raise RequestError(400, "Invalid request size.")
        return int(lengths[0])

    def read_body(self, limit):
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "Send a JSON request.")
        size = self.body_length()
        if size <= 0 or size > limit:
            raise RequestError(413, f"Select a JSON file under {limit // 1024} KiB.")
        body = self.rfile.read(size)
        if len(body) != size:
            raise RequestError(400, "The request was incomplete.")
        return body

    def import_image_zip(self):
        if self.headers.get_content_type() != "application/zip":
            raise RequestError(415, "Choose a ChatGPT export ZIP.")
        remaining = self.body_length()
        if not 0 < remaining <= image_zip.MAX_ARCHIVE_BYTES:
            raise RequestError(413, "Choose a nonempty ZIP file up to 16 GiB.")
        data_directory = self.storage.database.parent
        with TemporaryFile(dir=data_directory) as archive:
            while remaining:
                chunk = self.rfile.read(min(remaining, image_zip.CHUNK_BYTES))
                if not chunk:
                    raise RequestError(400, "The ZIP transfer was incomplete.")
                archive.write(chunk)
                remaining -= len(chunk)
            archive.seek(0)
            with self.storage.connection() as db:
                return image_zip.import_images(db, data_directory, archive)

    def read_route(self, db, path, params):
        if path == "/api/storage/recovery":
            import storage_recovery_api
            try:
                return storage_recovery_api.listing(self.storage)
            except storage_recovery_api.Problem as error:
                raise RequestError(409, str(error)) from error
        if path == "/api/storage/inventory":
            import storage_manager
            return storage_manager.inventory(self.storage)
        if path == "/api/mac/status":
            # Report only the default app's counts. A temporary library opened
            # in a browser tab must never become the Mac launcher's target.
            if self.storage is not self.server.libraries.get("") or not self.storage.standard:
                raise RequestError(409, "This is not the launcher's library.")
            storage = self.storage
            return dict(workspace=scan_library.workspace_code(storage.root, storage.database),
                        conversations=db.execute("SELECT count(*) FROM conversations").fetchone()[0],
                        projects=len(store.project_ids(db)),
                        images=db.execute("SELECT count(*) FROM image_assets WHERE available=1").fetchone()[0])
        if path == "/api/storage":
            database = self.storage.database
            return {"folder": self.storage.root.name, "database": library_storage.display_path(database),
                    "workspace": scan_library.workspace_code(self.storage.root, database),
                    "database_bytes": database.stat().st_size,
                    "free_bytes": shutil.disk_usage(database.parent).free,
                    "standard": self.storage.standard}
        if path == "/api/overview":
            projects = store.all_projects(db)
            return dict(
                sync_workspace=scan_library.workspace_code(self.storage.root, self.storage.database),
                resume=resume.current(db),
                workspace_name=store.workspace_name(db),
                scan_report=scan_library.read_scan_summary(db),
                appearance={"selection": appearance.current(db), "themes": appearance.THEMES,
                            "favorites": appearance.favorites(db)},
                projects=projects,
                codex_folders=codex_folders.listing(db, self.server.project_root),
                codex_folder_root=str(self.server.project_root),
                collections=store.COLLECTIONS,
                featured=store.FEATURED or [p["id"] for p in projects if p["parent"] is None][:6],
                counts=store.stats(db),
                snapshot_date=store.SNAPSHOT["as_of"],
                recent=store.conversations(db)["items"][:4],
                statuses=store.STATUS,
                note_kinds=store.NOTE_KINDS,
            )
        if path == "/api/codex-folder":
            folder = codex_folders.summary(codex_folders.get(db, params.get("id")), self.server.project_root)
            folder["project_id"] = discovery.linked(db).get(folder["id"])
            return folder
        if path == "/api/project-sync":
            db.execute("BEGIN")
            state, _ = project_sync.overview(db, params.get("id"))
            code = scan_library.workspace_code(self.storage.root, self.storage.database)
            return dict(state, workspace=code, prompt=project_sync.prompt(code),
                        pending=project_sync.pending_count(db, params["id"], state["version"]),
                        standard=self.storage.standard)
        if path == "/api/library-scan":
            return {
                "report": scan_library.read_scan_summary(db),
                "prompt": scan_prompt(scan_library.workspace_code(self.storage.root, self.storage.database)),
                "custom_database": not self.storage.standard,
            }
        if path == "/api/images":
            page = int(params.get("page", "1"))
            album = params.get("album", "")
            project = params.get("project", "")
            if not 1 <= page <= 20000 or len(album) > 86 or len(project) > 80:
                raise RequestError(400, "Invalid image filters.")
            return image_library.listing(db, params.get("q", "").strip()[:150], album, project, page)
        if path == "/api/conversations":
            query = params.get("q", "").strip()[:150]
            source = params.get("source", "")
            sort = params.get("sort", "")
            if source not in SOURCE_NAMES:
                raise RequestError(400, "Unknown conversation source.")
            if sort and sort not in store.CONVERSATION_SORTS:
                raise RequestError(400, "Unknown conversation sort order.")
            page = int(params.get("page", "1"))
            if not 1 <= page <= 20000:
                raise RequestError(400, "Invalid page.")
            created_after = int(params["created_after"]) if "created_after" in params else None
            created_before = int(params["created_before"]) if "created_before" in params else None
            if ((created_after is not None and not -86400 <= created_after < 253402387200)
                or (created_before is not None and not -86400 <= created_before <= 253402387200)
                or (created_after is not None and created_before is not None and created_after >= created_before)):
                raise RequestError(400, "Choose a valid creation date range.")
            result = store.conversations(
                db, source=source, query=query, page=page, inbox=params.get("inbox") == "1",
                project=params.get("project", ""), sort=sort,
                created_after=created_after, created_before=created_before,
            )
            if query and not source and params.get("inbox") != "1" and not params.get("project"):
                result["projects"], result["notes"] = store.search_projects(db, query)
            return result
        if path == "/api/conversation":
            row = db.execute("SELECT * FROM conversations WHERE id=?", (params.get("id"),)).fetchone()
            if not row:
                raise RequestError(404, "Conversation unavailable.")
            return store.card(row, with_messages=True, rules=store.project_keywords(db))
        if path == "/api/project":
            project = store.get_project(db, params.get("id"))
            if not project:
                raise RequestError(404, "Project unavailable.")
            notes = db.execute(
                "SELECT id, kind, title, body, done, created FROM notes WHERE project_id=? ORDER BY id DESC",
                (project["id"],),
            )
            project["notes"] = [dict(row) for row in notes]
            project["folders"] = discovery.project_folders(db, project["id"])
            project["conversations"] = store.conversations(db, project=project["id"])
            return project
        raise RequestError(404, "Page unavailable.")

    def write_route(self, db, path, raw):
        if path == "/api/import":
            try:
                rows, skipped, duplicates = parse_export(raw)
            except ValueError as error:
                raise RequestError(400, str(error)) from error
            imported = unchanged = 0
            for row in rows:
                if store.upsert(db, "chatgpt", **row):
                    imported += 1
                else:
                    unchanged += 1
            return {"imported": imported, "skipped": skipped, "duplicates": duplicates, "unchanged": unchanged}

        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise RequestError(400, "Expected a JSON object.")

        if path in ("/api/storage/recovery-plan", "/api/storage/recover", "/api/storage/recovery-reveal"):
            import storage_recovery_api
            try:
                return storage_recovery_api.action(self.storage, path.rsplit("/", 1)[1], payload)
            except storage_recovery_api.Problem as error:
                raise RequestError(409, str(error)) from error

        if path in ("/api/storage/inventory", "/api/storage/plan", "/api/storage/move", "/api/storage/reveal"):
            import storage_manager
            try:
                return storage_manager.action(self.storage, path.rsplit("/", 1)[1], payload)
            except storage_manager.Problem as error:
                raise RequestError(409, str(error)) from error

        if path == "/api/resume":
            code = scan_library.workspace_code(self.storage.root, self.storage.database)
            if set(payload) != {"workspace", "view"} or payload["workspace"] != code:
                raise RequestError(409, "This tab belongs to a different library. Reopen Command Center.")
            return resume.save(db, payload["view"])

        if path == "/api/discovery/choose":
            selected = codex_folders.choose_folder()
            if not selected:
                return {"cancelled": True}
            folder = Path(selected).resolve(strict=True)
            ticket = token_urlsafe(20)
            with self.storage.lock:
                choices = self.storage.discovery_choices
                if len(choices) >= 64:
                    choices.pop(next(iter(choices)))
                choices[ticket] = (folder, payload.get("children") is True)
            return {"ticket": ticket}
        if path in ("/api/discovery/preview", "/api/discovery/apply"):
            picks = payload.get("picks", [])
            with self.storage.lock:
                choices = self.storage.discovery_choices
                if (not isinstance(picks, list) or len(picks) > 64
                        or any(not isinstance(k, str) or k not in choices for k in picks)):
                    raise RequestError(409, "Folder selection expired. Reopen discovery and choose the folder again.")
                chosen = [choices[k] for k in picks]
            if path.endswith("/apply"):
                return discovery.approve(db, self.server.project_root, chosen, payload)
            db.execute("BEGIN")
            return discovery.preview(db, self.server.project_root, chosen)

        if path == "/api/storage/open" and not payload:
            return self.server.libraries.pick()
        if path == "/api/storage/show" and not payload:
            library_storage.reveal(self.storage.database)
            return {"ok": True}
        if path == "/api/storage/choose" and not payload:
            return self.storage.choose()
        if path in ("/api/storage/create", "/api/storage/create-for-sync") and set(payload) == {"choice", "name"}:
            return self.server.libraries.create(self.storage, payload["choice"], payload["name"],
                                                review=path.endswith("/create-for-sync"))
        if path.startswith("/api/storage/"):
            raise RequestError(400, "Use the library storage controls to choose a folder.")

        if path in ("/api/appearance", "/api/appearance/favorites"):
            try:
                if path == "/api/appearance/favorites":
                    return {"favorites": appearance.change_favorites(db, payload)}
                return appearance.save(db, payload)
            except ValueError as error:
                raise RequestError(400, str(error)) from error

        if path == "/api/projects":
            title = text_field(payload, "title", 100, required=True)
            objective = text_field(payload, "objective", 2000)
            parent = payload.get("parent")
            if parent is not None and not isinstance(parent, str):
                raise RequestError(400, "Choose an available parent project.")
            try:
                return {"id": store.create_project(db, title, parent, objective)}
            except ValueError as error:
                raise RequestError(400, str(error)) from error

        if path in ("/api/project-sync", "/api/project-sync/open"):
            code = scan_library.workspace_code(self.storage.root, self.storage.database)
            if not self.storage.standard or payload.get("workspace") != code:
                raise RequestError(409, "Open the original library and reload the project list.")
            if path == "/api/project-sync":
                return project_sync.change(db, code, payload)
            if set(payload) not in ({"workspace"}, {"workspace", "token"}):
                raise RequestError(400, "Review the project again.")
            for name in ("CHATGPT-PROJECTS.md", "project_sync.py", "scan/projects.js"):
                file = self.storage.root / name
                if not file.is_file() or file.resolve() != file:
                    raise RequestError(409, "This copy needs the ChatGPT project update.")
            draft = project_sync.prompt(code)
            if "token" in payload:
                plan = project_sync.check_draft(db, code, payload["token"])
                draft = project_sync.prompt(code, payload["token"], len(plan["chats"]))
            return self.open_draft(draft)

        if path == "/api/library-scan/now":
            return sync_now(self.storage, payload)
        if path == "/api/library-scan/open":
            if set(payload) != {"workspace"}:
                raise RequestError(400, "Refresh Command Center and confirm the sync destination first.")
            # Bind the draft to the exact folder and database shown in the dialog.
            code = scan_library.workspace_code(self.storage.root, self.storage.database)
            if payload["workspace"] != code:
                raise RequestError(409, "The sync destination changed. Check the library and try Sync now again.")
            if not (self.storage.root / "SCAN-WITH-CODEX.md").is_file():
                raise RequestError(409, "SCAN-WITH-CODEX.md is missing. Check that you extracted the full Mac app.")
            return self.open_draft(scan_prompt(code))

        if path == "/api/workspace/name":
            name = text_field(payload, "name", 80)
            if len(name.splitlines()) > 1 or any(ord(character) < 32 or ord(character) == 127 for character in name):
                raise RequestError(400, "Use a single line for the workspace name.")
            return {"name": store.rename_workspace(db, name)}

        if path.startswith("/api/codex-folders"):
            return self.write_codex_folder(db, path, payload)

        if path == "/api/images/refresh":
            return image_library.refresh(db)
        if path == "/api/images/attach":
            return image_library.attach(db, payload.get("path"))
        if path == "/api/images/choose":
            folder = codex_folders.choose_folder()
            return image_library.attach(db, folder) if folder else {"cancelled": True}
        if path == "/api/images/assign":
            return image_library.assign(db, payload, store.project_ids(db))

        if path == "/api/assign":
            project = payload.get("project")
            conversation_id = payload.get("id")
            if type(conversation_id) is not int or (
                project is not None and (not isinstance(project, str) or store.project_record(db, project) is None)
            ):
                raise RequestError(400, "Choose a conversation and a project.")
            if not db.execute("UPDATE conversations SET project_id=? WHERE id=?", (project, conversation_id)).rowcount:
                raise RequestError(404, "Conversation unavailable.")
            return {"ok": True}

        project = payload.get("project")
        project_record = store.project_record(db, project) if isinstance(project, str) else None
        if project_record is None:
            raise RequestError(404, "Project unavailable.")
        if path == "/api/project":
            status = payload.get("status")
            if status not in store.STATUS:
                raise RequestError(400, "Choose a valid status.")
            db.execute(
                "INSERT INTO project_details VALUES (?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET objective=excluded.objective,status=excluded.status,next=excluded.next",
                (project, text_field(payload, "objective", 2000), status, text_field(payload, "next", 2000)),
            )
        elif path == "/api/note":
            kind = payload.get("kind")
            if kind not in store.NOTE_KINDS:
                raise RequestError(400, "Choose a record type.")
            db.execute(
                "INSERT INTO notes(project_id,kind,title,body) VALUES (?,?,?,?)",
                (project, kind, text_field(payload, "title", 200, True), text_field(payload, "body", 20000)),
            )
        elif path == "/api/note/status":
            note_id, done = payload.get("id"), payload.get("done")
            if type(note_id) is not int or type(done) is not bool:
                raise RequestError(400, "Invalid backlog item.")
            if not db.execute(
                "UPDATE notes SET done=? WHERE id=? AND project_id=? AND kind='Backlog'", (done, note_id, project)
            ).rowcount:
                raise RequestError(404, "Backlog item unavailable.")
        elif path == "/api/open":
            index = payload.get("link")
            links = project_record["links"]
            if type(index) is not int or not 0 <= index < len(links) or not links[index][1].startswith("@"):
                raise RequestError(400, "Choose a catalog folder.")
            folder = store.local_link(links[index][1])
            if not folder.is_dir():
                raise RequestError(404, "Folder unavailable. Check that the volume is mounted.")
            try:
                subprocess.run(
                    ["/usr/bin/open", "-a", "Finder", str(folder)], check=True, timeout=5,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except (subprocess.SubprocessError, OSError) as error:
                raise RequestError(503, "Finder could not open this folder.") from error
        else:
            raise RequestError(404, "Action unavailable.")
        return {"ok": True}

    def open_draft(self, draft):
        # Keep the local path out of the message, browser and clipboard.
        query = urlencode({"path": str(self.storage.root), "prompt": draft}, quote_via=quote)
        try:
            subprocess.run(["/usr/bin/open", "-b", "com.openai.codex", "codex://new?" + query],
                           check=True, timeout=12,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            raise RequestError(503, "Couldn’t open Codex. Copy the prompt into a local Codex chat in the folder with Launch.command.") from error
        return {"ok": True}

    def write_codex_folder(self, db, path, payload):
        folder_id = payload.get("id")
        if path == "/api/codex-folders":
            return codex_folders.create(db, self.server.project_root, payload.get("name"))
        if path == "/api/codex-folders/attach":
            return codex_folders.attach(db, payload.get("path"))
        if path == "/api/codex-folders/choose":
            path = codex_folders.choose_folder()
            return codex_folders.attach(db, path) if path else {"cancelled": True}
        if path == "/api/codex-folders/remove":
            codex_folders.remove(db, self.server.project_root, folder_id)
        elif path == "/api/codex-folders/github":
            codex_folders.link_repository(db, folder_id, payload.get("url"))
        elif path == "/api/codex-folders/open":
            codex_folders.open_folder(db, folder_id, payload.get("application"))
        else:
            raise RequestError(404, "Codex folder action unavailable.")
        return {"ok": True}


# Run the candidate in a clean interpreter. Keep both the native launcher's
# child PID and the listening socket, even if a rollback needs a second exec.
_RESTART = """
import os, runpy, sys
from pathlib import Path
root, lock, listener, mode, restart_code = sys.argv[1:6]
sys.path.insert(0, root)
import update_boot
sys._cc_restart = int(lock), int(listener), mode
args = sys.argv[6:]
sys.argv = [str(Path(root) / "command_center.py"), *args]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except BaseException:
    if mode == "trial" and update_boot.recover(Path(root)):
        os.execv(sys.executable, [sys.executable, "-I", "-B", "-S", "-c", restart_code,
                 root, lock, listener, "recovered", restart_code, *args])
    raise
"""


def _install(server, parent):
    import storage_manager

    version, archive = server.pending_update
    server.pending_update = None
    storage = server.libraries.get("")
    # The accept loop is paused. Let all in-flight writes finish first.
    server._threads.join()
    if len(server.libraries.opened) != 1:
        raise update_feed.Problem("Reopen just this library before installing an update.")
    with storage_manager._guard:
        if storage_manager._active is not None:
            raise update_feed.Problem("Wait for the storage operation to finish, then try again.")
    storage.check()
    code = server.pinned or scan_library.workspace_code(storage.root, storage.database)
    scan_library.verify_destination(storage.root, storage.database, code)
    args = ["--workspace", code, "--port", str(server.server_port), "--project-root", str(server.project_root)]
    if parent is not None:
        args.extend(["--parent-pid", str(parent)])
    listener = server.fileno()
    try:
        fcntl.flock(_app_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with library_lock(storage.database.parent / "library-scan"):
            transaction = update_install.stage(storage.root, storage.database, version, archive)
            storage.check()
            scan_library.verify_destination(storage.root, storage.database, code)
            if not os.path.samestat(os.fstat(_app_fd), storage.root.stat()):
                raise ValueError("The installation changed.")
            update_boot.apply(storage.root, *transaction)
            try:
                os.set_inheritable(_app_fd, True)
                os.set_inheritable(listener, True)
                os.execv(sys.executable, [sys.executable, "-I", "-B", "-S", "-c", _RESTART,
                         str(storage.root), str(_app_fd), str(listener), "trial", _RESTART, *args])
            except BaseException:
                update_boot.recover(storage.root)
                raise
    except BlockingIOError:
        raise update_feed.Problem("Close other launches of this copy and wait for sync to finish.") from None
    finally:
        os.set_inheritable(_app_fd, False)
        os.set_inheritable(listener, False)
        fcntl.flock(_app_fd, fcntl.LOCK_SH)


def serve_managed(server, parent):
    """Finish in-flight writes before quitting or switching versions."""
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    server.daemon_threads = False
    server.timeout = 0.4
    server.updates.start()
    try:
        while not stopping and (parent is None or os.getppid() == parent):
            server.handle_request()
            if server.pending_update and server.updates.status()["state"] == "restarting":
                try:
                    _install(server, parent)
                except update_feed.Problem as error:
                    server.updates.failed(str(error))
                except Exception:
                    server.updates.failed("Update stopped. Check your library drive and app files.")
    finally:
        server.updates.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local port, or 0 to use an available port.")
    parser.add_argument("--db", type=Path, default=store.APP / "data" / "workspace.sqlite3")
    parser.add_argument("--project-root", type=Path, default=codex_folders.DEFAULT_ROOT)
    parser.add_argument("--image-root", type=Path, help="Opt in to scanning a local image folder on launch.")
    parser.add_argument("--open-browser", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--workspace", help="Pin the server to an existing, verified library.")
    parser.add_argument("--parent-pid", type=int, help="Run only while this Mac app is running.")
    options = parser.parse_args()
    os.umask(0o077)
    try:
        database = Path(os.path.abspath(options.db.expanduser()))
        if options.parent_pid is not None and (
            not options.workspace or options.parent_pid <= 1 or options.parent_pid != os.getppid()
        ):
            raise ValueError("The launching application is unavailable.")
        if options.workspace is not None:
            if database != store.APP / "data" / "workspace.sqlite3" or options.image_root:
                raise ValueError("A pinned launch requires the original library.")
            scan_library.verify_destination(store.APP, database, options.workspace)
        else:
            store.prepare(database)
            with store.connection(database) as db:
                image_library.prepare(db, options.image_root.expanduser() if options.image_root else None)
                db.commit()
                image_library.refresh(db)
        with Server(options.port, database, options.project_root.expanduser()) as server:
            server.pinned = options.workspace
            if options.workspace and _startup == "normal":
                # Never create a replacement database or run a scan at login.
                with server.libraries.get("").connection() as db:
                    image_library.prepare(db, None)
            if server.libraries.get("").standard and _app_fd is not None:
                server.updates = update_manager.Manager(database, server.queue_update)
            if _startup == "recovered":
                server.updates.failed("The update did not finish. Your previous version was restored.")
            if _startup == "trial":
                update_boot.confirm(store.APP)
            if _listener is not None:
                os.close(_listener)
                os.set_inheritable(_app_fd, False)
                fcntl.flock(_app_fd, fcntl.LOCK_SH)
            print(f"Project Command Center is ready at http://{server.authority}", flush=True)
            if options.open_browser:
                try:
                    subprocess.Popen(["/usr/bin/open", f"http://{server.authority}"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    print("Open the local address above in your browser.", flush=True)
            serve_managed(server, options.parent_pid)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not start Project Command Center. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
