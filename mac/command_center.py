"""Run Project Command Center on the Mac's loopback interface."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryFile
from urllib.parse import parse_qs, urlsplit

import appearance
import codex_folders
import image_library
import image_zip
from imports import MAX_IMPORT, parse_export, redact
import scan_library
import store

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/theme.css": ("theme.css", "text/css; charset=utf-8"),
    "/appearance.css": ("appearance.css", "text/css; charset=utf-8"),
    "/appearance.js": ("appearance.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/moonlit-woodland.jpg": ("moonlit-woodland.jpg", "image/jpeg"),
    "/redrock-dusk.jpg": ("redrock-dusk.jpg", "image/jpeg"),
}
MAX_FORM = 128 * 1024
SOURCE_NAMES = {"", "codex", "chatgpt"}


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def text_field(payload, key, limit, required=False):
    value = payload.get(key)
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise RequestError(400, f"Check the {key} field.")
    return redact(value.strip())


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, database, project_root=codex_folders.DEFAULT_ROOT):
        self.db_path = database
        self.project_root = Path(os.path.abspath(project_root))
        super().__init__(("127.0.0.1", port), Handler)
        self.authority = f"127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *_args):
        # Request URLs can contain private search terms.
        return

    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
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
            if write:
                origin = f"http://{self.server.authority}"
                if self.headers.get_all("Origin") != [origin] or self.headers.get("X-Command-Center") != "local":
                    raise RequestError(403, "Open Command Center at its local address to make changes.")
                if target.path == "/api/images/import-zip":
                    self.json(self.import_image_zip())
                    return
                limit = {
                    "/api/import": MAX_IMPORT,
                    "/api/images/assign": 2 * 1024 * 1024,
                }.get(target.path, MAX_FORM)
                payload = self.read_body(limit)
                with store.connection(self.server.db_path) as db:
                    result = self.write_route(db, target.path, payload)
                self.json(result)
            elif target.path in STATIC:
                name, mime = STATIC[target.path]
                self.respond(200, (store.APP / "static" / name).read_bytes(), mime)
            else:
                query = parse_qs(target.query, max_num_fields=12)
                params = {key: values[0] for key, values in query.items()}
                with store.connection(self.server.db_path) as db:
                    if target.path == "/api/images/file":
                        body, content_type = image_library.image_data(
                            db, self.server.db_path.parent / "image-thumbnails", params.get("id"),
                            params.get("thumbnail") == "1",
                        )
                    else:
                        result = self.read_route(db, target.path, params)
                if target.path == "/api/images/file":
                    self.respond(200, body, content_type)
                    return
                self.json(result)
        except (RequestError, codex_folders.FolderError, image_library.ImageError) as error:
            self.json({"error": error.message}, error.status)
        except (ValueError, RecursionError):
            self.json({"error": "Invalid request."}, 400)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            return
        except (OSError, sqlite3.Error):
            self.json({"error": "A local database or file operation failed."}, 500)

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
        data_directory = self.server.db_path.parent
        with TemporaryFile(dir=data_directory) as archive:
            while remaining:
                chunk = self.rfile.read(min(remaining, image_zip.CHUNK_BYTES))
                if not chunk:
                    raise RequestError(400, "The ZIP transfer was incomplete.")
                archive.write(chunk)
                remaining -= len(chunk)
            archive.seek(0)
            with store.connection(self.server.db_path) as db:
                return image_zip.import_images(db, data_directory, archive)

    def read_route(self, db, path, params):
        if path == "/api/overview":
            projects = store.all_projects(db)
            return dict(
                workspace_name=store.workspace_name(db),
                appearance={"selection": appearance.current(db), "themes": appearance.THEMES},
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
            return codex_folders.summary(codex_folders.get(db, params.get("id")), self.server.project_root)
        if path == "/api/library-scan":
            instructions = store.APP / "SCAN-WITH-CODEX.md"
            return {
                "report": scan_library.read_scan_summary(db),
                "prompt": (
                    "Scan my ChatGPT and Codex conversation libraries into my local Project Command Center. "
                    f"Follow the workflow in {instructions}. "
                    f"Use this local workspace database: {self.server.db_path}. "
                    f"Use this Python executable for the local scripts: {sys.executable}. "
                    "Include active and archived conversations and accessible project chats. "
                    "Keep conversation data on this Mac and report coverage and any limits."
                ),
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

        if path == "/api/appearance":
            try:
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

        if path == "/api/library-scan/open":
            cli = codex_folders.CODEX_CLI
            if not cli.is_file() or not os.access(cli, os.X_OK):
                raise RequestError(503, "Open your signed-in Codex app to send the scan prompt.")
            try:
                subprocess.run([str(cli), "app", str(store.APP)], check=True, timeout=12,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as error:
                raise RequestError(503, "Open your signed-in Codex app to send the scan prompt.") from error
            return {"ok": True}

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="Local port, or 0 to use an available port.")
    parser.add_argument("--db", type=Path, default=store.APP / "data" / "workspace.sqlite3")
    parser.add_argument("--project-root", type=Path, default=codex_folders.DEFAULT_ROOT)
    parser.add_argument("--image-root", type=Path, help="Opt in to scanning a local image folder on launch.")
    parser.add_argument("--open-browser", action=argparse.BooleanOptionalAction, default=False)
    options = parser.parse_args()
    os.umask(0o077)
    try:
        database = Path(os.path.abspath(options.db.expanduser()))
        store.prepare(database)
        with store.connection(database) as db:
            image_library.prepare(db, options.image_root.expanduser() if options.image_root else None)
            db.commit()
            image_library.refresh(db)
        with Server(options.port, database, options.project_root.expanduser()) as server:
            print(f"Project Command Center is ready at http://{server.authority}", flush=True)
            if options.open_browser:
                try:
                    subprocess.Popen(["/usr/bin/open", f"http://{server.authority}"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    print("Open the local address above in your browser.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Could not start Project Command Center. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
