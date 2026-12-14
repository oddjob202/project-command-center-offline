import base64
import http.client
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from command_center import Server
import image_library
from imports import parse_export
import store


TEST_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB9sAAAAASUVORK5CYII="
)
TEST_GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def zip_bytes(entries):
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as export_zip:
        for name, raw in entries:
            export_zip.writestr(name, raw)
    return archive.getvalue()


def msg(role, text, **fields):
    return {"author": {"role": role}, "content": {"content_type": "text", "parts": [text]}, **fields}


def export(version=1):
    return [{
        "id": "chatgpt-fixture",
        "title": "Harbor Atlas fixture",
        "update_time": version,
        "current_node": "end",
        "mapping": {
            "user": {"parent": None, "message": msg("user", "Harbor Atlas storyboard")},
            "abandoned": {"parent": "user", "message": msg("assistant", "ghostbranchword")},
            "tool": {"parent": "user", "message": msg("tool", "internaltoolpayload")},
            "end": {"parent": "tool", "message": msg(
                "assistant", f"revisionvalue{version} <script>fixture</script> API_KEY=hiddenvalue123456"
            )},
        },
    }]


class ImportTest(unittest.TestCase):
    def test_mapping_follows_selected_branch_and_masks_secrets(self):
        rows, skipped, duplicates = parse_export(json.dumps(export()).encode())
        self.assertEqual((skipped, duplicates), (0, 0))
        row, = rows
        self.assertEqual([item["role"] for item in row["messages"]], ["user", "assistant"])
        self.assertIn("<script>fixture</script> [redacted]", row["messages"][1]["text"])
        self.assertNotIn("ghostbranchword", str(row))
        self.assertNotIn("hiddenvalue123456", str(row))

    def test_many_formats_and_duplicate_ids(self):
        fixture = [
            {"id": "a", "title": "Old", "update_time": 1, "messages": []},
            {"conversation_id": "a", "title": "New", "update_time": 2, "messages": [
                {"role": "user", "content": "emoji 🐈"},
                msg("assistant", "private tool route", recipient="other"),
            ]},
            {"title": "Missing message structure"},
        ]
        rows, skipped, duplicates = parse_export(json.dumps({"conversations": fixture}).encode())
        self.assertEqual((skipped, duplicates), (1, 1))
        row, = rows
        self.assertEqual(row["title"], "New")
        self.assertEqual(row["messages"], [{"role": "user", "text": "emoji 🐈"}])

    def test_corrupt_mapping_is_skipped_and_bad_json_rejected(self):
        cyclic = {"id": "loop", "current_node": "a", "mapping": {"a": {"parent": "a"}}}
        rows, skipped, _ = parse_export(json.dumps([cyclic, *export()]).encode())
        self.assertEqual((len(rows), skipped), (1, 1))
        with self.assertRaises(ValueError):
            parse_export(b'{"name":"an unrelated account file"}')

    def test_export_without_current_node_uses_latest_leaf(self):
        fixture = export()
        del fixture[0]["current_node"]
        fixture[0]["mapping"]["end"]["message"]["create_time"] = 4
        fixture[0]["mapping"]["abandoned"]["message"]["create_time"] = 3
        rows, _, _ = parse_export(json.dumps(fixture).encode())
        row, = rows
        self.assertIn("revisionvalue1", row["messages"][-1]["text"])


class StoreTest(unittest.TestCase):
    def test_unrelated_database_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "existing.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE original (text)")
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "not a Project Command Center database"):
                store.prepare(path)
            self.assertEqual(path.read_bytes(), before)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "data/workspace.sqlite3"
        self.project_root = Path(self.temp.name) / "projects"
        store.prepare(self.db)
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = Server(0, self.db, self.project_root)
        self.worker = threading.Thread(target=self.server.serve_forever)
        self.worker.start()

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def request(self, path, data=None, **override):
        headers = {}
        if data is not None:
            headers.update({
                "Content-Type": "application/json",
                "Origin": f"http://{self.server.authority}",
                "X-Command-Center": "local",
            })
        headers.update(override)
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            body = data if isinstance(data, bytes) or data is None else json.dumps(data)
            client.request("GET" if data is None else "POST", path, body, headers)
            response = client.getresponse()
            raw = response.read()
            result = json.loads(raw) if response.headers["Content-Type"].startswith("application/json") else raw
            return response.status, result, response.headers
        finally:
            client.close()

    def get(self, path):
        status, result, _ = self.request(path)
        self.assertEqual(status, 200, result)
        return result

    def post(self, path, body):
        status, result, _ = self.request(path, body)
        self.assertEqual(status, 200, result)
        return result

    def test_catalog_tabs_and_handoff_boundary(self):
        status, html, headers = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Project Command Center", html)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        overview = self.get("/api/overview")
        self.assertEqual(overview["counts"], {"chatgpt": 0, "codex": 0, "projects": 0, "inbox": 0})
        self.assertEqual(overview["codex_folders"], [])
        self.assertEqual(overview["projects"], [])
        scan = self.get("/api/library-scan")
        self.assertEqual(scan["report"], [])
        self.assertTrue(scan["custom_database"])
        code = overview["sync_workspace"]
        self.assertRegex(code, r"^[0-9a-f]{16}$")
        self.assertEqual(scan["prompt"], (
            f"Follow SCAN-WITH-CODEX.md. Verify workspace {code} before reading any history. "
            "Stop if verification fails. Otherwise scan my ChatGPT and Codex libraries, "
            "save them locally and report coverage."
        ))
        self.assertNotIn(str(self.db), json.dumps(scan))
        self.assertNotIn(str(store.APP), json.dumps(scan))
        self.assertEqual(self.request("/data/workspace.sqlite3")[0], 404)

    def add_project(self, title="Harbor Atlas", parent=None):
        return self.post("/api/projects", {"title": title, "objective": "", "parent": parent})["id"]

    def test_one_chat_and_ambiguous_project(self):
        parent = self.add_project("Field trips")
        child = self.add_project(parent=parent)
        self.assertEqual(self.get(f"/api/project?id={child}")["parent"], parent)
        self.assertEqual(self.post("/api/import", export()[0])["imported"], 1)
        record, = self.get("/api/conversations?inbox=1")["items"]
        self.assertEqual(record["suggestion"]["project"], child)
        url = f"/api/conversation?id={record['id']}"
        self.assertEqual(self.get(url)["suggestion"]["project"], child)
        self.add_project()
        self.assertIsNone(self.get(url)["suggestion"])
        self.assertIsNone(self.get(url)["project_id"])
        self.post("/api/import", {"id":"chatgpt-fixture","title":"Empty","messages":[],"update_time":5})
        self.assertEqual(len(self.get(url)["messages"]), 2)

    def test_conversation_sorts_apply_before_batching(self):
        conversations = [
            {"id": f"sorting-{i}", "title": f"Sortfixture {i:02d}",
             "update_time": 64 - i, "messages": []}
            for i in reversed(range(65))
        ]
        self.post("/api/import", conversations)
        for sort, expected in [
            ("name-az", list(range(65))),
            ("name-za", list(reversed(range(65)))),
            ("newest", list(range(65))),
            ("oldest", list(reversed(range(64))) + [64]),
        ]:
            with self.subTest(sort=sort):
                batches = [self.get(f"/api/conversations?q=Sortfixture&sort={sort}&page={page}")
                           for page in (1, 2, 3)]
                self.assertEqual([batch["has_more"] for batch in batches], [True, True, False])
                self.assertEqual(
                    [row["title"] for batch in batches for row in batch["items"]],
                    [f"Sortfixture {i:02d}" for i in expected],
                )
        self.assertEqual({"chatgpt"}, {row["source"] for row in self.get("/api/conversations?sort=source")["items"]})
        self.assertEqual(self.request("/api/conversations?sort=invalid")[0], 400)

    def test_image_library_bulk_organization_and_file_boundary(self):
        project_id = self.add_project()
        root = Path(self.temp.name) / "generations"
        root.mkdir()
        first = root / "Moonbeam.png"
        first.write_bytes(TEST_PNG)
        (root / "credentials.png").write_bytes(TEST_PNG)
        (root / ".private.png").write_bytes(TEST_PNG)
        (root / "wrong-format.png").write_text("This file only looks like an image by extension.")
        another = Path(self.temp.name) / "outside.png"
        another.write_bytes(TEST_PNG)
        (root / "alias.png").symlink_to(another)
        downloads = Path(self.temp.name) / "Downloads"
        downloads.mkdir()
        second = downloads / "Aurora.png"
        second.write_bytes(TEST_PNG)
        before = [(image.stat().st_mtime_ns, image.stat().st_ino) for image in (first, second)]

        with store.connection(self.db) as db:
            image_library.prepare(db, root)
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 1)
        with patch("command_center.codex_folders.choose_folder", return_value=""):
            self.assertTrue(self.post("/api/images/choose", {})["cancelled"])
        with patch("command_center.codex_folders.choose_folder", return_value=str(downloads)):
            self.assertEqual(self.post("/api/images/choose", {})["total"], 2)
        self.assertEqual(self.post("/api/images/attach", {"path": str(downloads)})["total"], 2)
        self.assertEqual(self.request("/api/images/attach", {"path": str(second)})[0], 400)
        images = self.get("/api/images")
        ids = [row["id"] for row in images["items"]]
        self.assertEqual({row["source"] for row in images["items"]}, {"Codex", "Downloads"})
        self.assertEqual(self.post("/api/images/assign", {"ids": ids, "album": "Night sky", "project": project_id}),
                         {"updated": 2})
        self.assertEqual(self.request("/api/images/assign", {"ids": [ids[0], "0" * 64], "album": "Invalid"})[0], 404)
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 2)
        self.assertEqual(self.get(f"/api/images?album=album%3Anight+sky&project={project_id}")["total"], 2)
        self.assertEqual(self.get("/api/images?q=Moonbeam")["total"], 1)
        image_id = self.get("/api/images?q=Moonbeam")["items"][0]["id"]
        status, body, headers = self.request(f"/api/images/file?id={image_id}")
        self.assertEqual((status, body, headers["Content-Type"]), (200, TEST_PNG, "image/png"))
        self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertEqual(self.request("/api/images/file?id=" + "0" * 64)[0], 404)
        self.assertEqual(self.request(f"/api/images/file?id={image_id}&thumbnail=1")[2]["Content-Type"], "image/jpeg")
        self.assertEqual([(image.stat().st_mtime_ns, image.stat().st_ino) for image in (first, second)], before)
        self.assertEqual([image.read_bytes() for image in (first, second)], [TEST_PNG, TEST_PNG])

        first.rename(root / "hidden-for-test")
        first.symlink_to(another)
        self.assertEqual(self.request(f"/api/images/file?id={image_id}")[0], 404)
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 1)
        first.unlink()
        (root / "hidden-for-test").rename(first)
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 2)
        self.assertEqual(self.get("/api/images?album=album%3ANight+sky")["total"], 2)
        self.post("/api/images/assign", {"ids": ids, "album": None, "project": None})
        self.assertEqual(self.get("/api/images?album=unassigned&project=unassigned")["total"], 2)

    def test_chatgpt_zip_import_reads_images_only_and_deduplicates(self):
        project_id = self.add_project()
        with store.connection(self.db) as db:
            image_library.prepare(db, Path(self.temp.name) / "codex")
        link = ZipInfo("pretend.png")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        nested = zip_bytes([("file_a131.dat", TEST_GIF), ("conversations-001.json", b"private messages")])
        archive = zip_bytes([
            ("dalle-generations/Moonlight.png", TEST_PNG),
            ("file-copied.png", TEST_PNG),
            ("User Online Activity/Conversations__export.zip", nested),
            ("conversations.json", json.dumps(export()).encode()),
            ("../escape.png", TEST_PNG),
            (".hidden/hidden.png", TEST_PNG),
            ("passwords.png", TEST_PNG),
            ("file-video.dat", b"this is not an image"),
            (link, TEST_PNG),
        ])
        content_type = {"Content-Type": "application/zip"}
        endpoint = "/api/images/import-zip"
        self.assertEqual(self.request(endpoint, archive, **content_type, Origin="https://example.com")[0], 403)
        self.assertEqual(self.request(endpoint, b"broken zip", **content_type)[0], 400)
        self.assertEqual(self.request(endpoint, archive)[0], 415)
        self.assertEqual(
            self.request(endpoint, zip_bytes([("file.txt", b"fixture")]), **content_type)[1],
            {"imported": 0, "duplicates": 0, "skipped": 0},
        )
        status, result, _ = self.request(endpoint, archive, **content_type)
        self.assertEqual((status, result), (200, {"imported": 2, "duplicates": 1, "skipped": 5}))
        images = self.get("/api/images?q=ChatGPT+export")["items"]
        by_name = {image["name"]: image["id"] for image in images}
        self.assertEqual(set(by_name), {"Moonlight.png", "file_a131.gif"})
        status, image, headers = self.request(f"/api/images/file?id={by_name['file_a131.gif']}")
        self.assertEqual((status, image, headers["Content-Type"]), (200, TEST_GIF, "image/gif"))
        self.assertEqual(self.get("/api/overview")["counts"]["chatgpt"], 0)
        self.post("/api/images/assign", {"ids": list(by_name.values()), "album": "Forest", "project": project_id})
        self.assertEqual(self.request(endpoint, archive, **content_type)[1],
                         {"imported": 0, "duplicates": 3, "skipped": 5})
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 2)
        self.assertEqual(self.get(f"/api/images?album=album%3AForest&project={project_id}")["total"], 2)
        root = self.db.parent / "chatgpt-images"
        self.assertEqual(root.stat().st_mode & 0o077, 0)
        self.assertCountEqual([file.suffix for file in root.iterdir()], [".png", ".gif"])
        self.assertEqual(list(self.db.parent.glob(".image-import-*")), [])
        self.assertFalse((self.db.parent / "escape.png").exists())

    def test_image_selection_spans_multiple_batches(self):
        root = Path(self.temp.name) / "generations"
        root.mkdir()
        for number in range(53):
            (root / f"Image {number}.png").write_bytes(TEST_PNG)
        with store.connection(self.db) as db:
            image_library.prepare(db, root)
        self.assertEqual(self.post("/api/images/refresh", {})["total"], 53)
        results = [self.get(f"/api/images?page={page}") for page in (1, 2, 3)]
        ids = [row["id"] for result in results for row in result["items"]]
        self.assertEqual(len(set(ids)), 53)
        self.assertEqual([result["has_more"] for result in results], [True, True, False])
        self.assertEqual(self.post("/api/images/assign", {"ids": ids, "album": "Across batches"})["updated"], 53)
        self.assertEqual(self.get("/api/images?album=album%3AAcross+batches")["total"], 53)

    def test_import_approval_reimport_search_and_restart(self):
        project_id = self.add_project()
        self.assertEqual(self.post("/api/import", export())["imported"], 1)
        listing = self.get("/api/conversations?source=chatgpt&inbox=1")["items"]
        record, = listing
        self.assertIsNone(record["project_id"])
        self.assertEqual(record["suggestion"]["project"], project_id)
        self.assertEqual(len(self.get("/api/conversations?q=storyboard&source=chatgpt")["items"]), 1)
        self.assertEqual(self.get("/api/conversations?q=ghostbranchword")["items"], [])
        self.assertEqual(self.get("/api/conversations?q=hiddenvalue123456")["items"], [])
        self.post("/api/assign", {"id": record["id"], "project": project_id})
        self.post("/api/project", {"project": project_id, "objective": "An updated brief", "next": "Review fixtures", "status": "In progress"})
        self.post("/api/note", {"project": project_id, "title": "Durable checklist", "body": "Validation evidence", "kind": "Backlog"})
        self.assertEqual(self.post("/api/import", export())["unchanged"], 1)
        self.assertEqual(self.post("/api/import", export(2))["imported"], 1)
        self.assertEqual(self.post("/api/import", export(1))["unchanged"], 1)

        self.stop_server()
        store.prepare(self.db)
        self.start_server()
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        updated, = self.get("/api/conversations?q=revisionvalue2")["items"]
        self.assertEqual(updated["id"], record["id"])
        self.assertEqual(updated["project_id"], project_id)
        self.assertEqual(self.get("/api/conversations?q=revisionvalue1")["items"], [])
        self.assertEqual(self.get("/api/conversations?source=chatgpt&inbox=1")["items"], [])
        self.assertEqual(self.get("/api/conversations?q=durable+checklist")["notes"][0]["kind"], "Backlog")
        project = self.get(f"/api/project?id={project_id}")
        self.assertEqual(project["objective"], "An updated brief")
        self.post("/api/note/status", {"project": project_id, "id": project["notes"][0]["id"], "done": True})
        self.assertEqual(self.get(f"/api/project?id={project_id}")["notes"][0]["done"], 1)
        self.post("/api/assign", {"id": record["id"], "project": None})
        self.assertEqual(len(self.get("/api/conversations?source=chatgpt&inbox=1")["items"]), 1)

    def test_host_origin_and_file_boundaries(self):
        self.assertEqual(self.request("/", Host="external.invalid")[0], 403)
        self.assertEqual(self.request("/api/import", export(), Origin="https://external.invalid")[0], 403)
        self.assertEqual(self.request("/api/import", export(), **{"X-Command-Center": "missing"})[0], 403)
        self.assertEqual(self.request("/api/import", export(), **{"Content-Length": "67108865"})[0], 413)
        self.assertEqual(self.request("/../catalog.json")[0], 404)
        self.assertEqual(self.request("/codex-snapshot.json")[0], 404)
        self.assertEqual(self.request("/desktop-folders.json")[0], 404)

    def test_codex_folder_creation_handoff_and_collaboration(self):
        created = self.post("/api/codex-folders", {"name": "Test workspace"})
        folder_id = created["id"]
        path = self.project_root / "Test workspace"
        self.assertTrue(path.is_dir())
        folder = self.get(f"/api/codex-folder?id={folder_id}")
        self.assertEqual((folder["state"], folder["managed"], folder["removable"]), ("empty", True, True))
        self.assertEqual(self.request("/api/codex-folders", {"name": "Test workspace"})[0], 409)
        self.assertEqual(self.request("/api/codex-folders", {"name": "../outside"})[0], 400)
        self.assertEqual(self.request("/api/codex-folders", {"name": "Foreign"}, Origin="https://external.invalid")[0], 403)
        self.assertFalse((self.project_root / "Foreign").exists())

        cli = Path(self.temp.name) / "mock-codex"
        cli.touch(mode=0o700)
        with patch("codex_folders.CODEX_CLI", cli), patch("codex_folders.subprocess.run") as launch:
            self.post("/api/codex-folders/open", {"id": folder_id, "application": "codex"})
            self.assertEqual(launch.call_args.args[0], [str(cli), "app", str(path)])
            self.post("/api/codex-folders/open", {"id": folder_id, "application": "finder"})
            self.assertEqual(launch.call_args.args[0], ["/usr/bin/open", "-a", "Finder", str(path)])
            self.assertEqual(self.request("/api/codex-folders/open", {"id": path.as_posix(), "application": "codex"})[0], 404)
            self.assertEqual(launch.call_count, 2)

        route = "/api/codex-folders/github"
        for url in (
            "https://github.com.evil.invalid/team/sample",
            "https://example@github.com/team/sample",
            "https://github.com/team/sample?token=example",
            "https://github.com/team/..",
        ):
            self.assertEqual(self.request(route, {"id": folder_id, "url": url})[0], 400)
        self.post(route, {"id": folder_id, "url": "https://github.com/team/sample.git"})
        store.prepare(self.db)
        self.assertEqual(self.get(f"/api/codex-folder?id={folder_id}")["github"], "https://github.com/team/sample")
        self.post(route, {"id": folder_id, "url": ""})
        self.assertIsNone(self.get(f"/api/codex-folder?id={folder_id}")["github"])

    def test_codex_folder_removal_refuses_contents_even_after_a_stale_check(self):
        folder_id = self.post("/api/codex-folders", {"name": "Removal test"})["id"]
        path = self.project_root / "Removal test"
        (path / ".git").mkdir()
        remove = "/api/codex-folders/remove"
        payload = {"id": folder_id}
        self.assertFalse(self.get(f"/api/codex-folder?id={folder_id}")["removable"])
        self.assertEqual(self.request(remove, payload)[0], 409)
        with patch("codex_folders.disk_state", return_value="empty"):
            self.assertEqual(self.request(remove, payload)[0], 409)
        self.assertTrue((path / ".git").is_dir())
        self.assertEqual(self.get(f"/api/codex-folder?id={folder_id}")["state"], "populated")
        (path / ".git").rmdir()
        self.post(remove, payload)
        self.assertFalse(path.exists())
        self.assertEqual(self.request(f"/api/codex-folder?id={folder_id}")[0], 404)

    def test_codex_folder_removal_preserves_imported_and_replaced_directories(self):
        folder_id = self.post("/api/codex-folders", {"name": "Replacement test"})["id"]
        path = self.project_root / "Replacement test"
        path.rename(self.project_root / "Original")
        path.mkdir()
        remove = "/api/codex-folders/remove"
        self.assertEqual(self.request(remove, {"id": folder_id})[0], 409)
        self.assertTrue(path.is_dir())
        self.assertTrue((self.project_root / "Original").is_dir())

        imported = Path(self.temp.name) / "Imported folder"
        imported.mkdir()
        seed = {"id": "test-import", "name": imported.name, "path": str(imported), "github": None}
        with patch("codex_folders.DESKTOP_FOLDERS", [seed]):
            store.prepare(self.db)
            (imported / "notes.txt").write_text("Keep this file.")
            self.assertEqual(self.request(remove, {"id": seed["id"]})[0], 409)
            self.assertEqual((imported / "notes.txt").read_text(), "Keep this file.")
            (imported / "notes.txt").unlink()
            self.post(remove, {"id": seed["id"]})
            store.prepare(self.db)
        self.assertTrue(imported.is_dir())
        self.assertEqual(self.request(f"/api/codex-folder?id={seed['id']}")[0], 404)

    def test_add_existing_codex_folder_by_chooser_or_path(self):
        existing = (Path(self.temp.name) / "Existing Project").resolve()
        existing.mkdir()
        keep = existing / ".keep"
        keep.write_text("Existing file")
        alias = Path(self.temp.name) / "Short cut"
        alias.symlink_to(existing, target_is_directory=True)
        attach = "/api/codex-folders/attach"
        choose = "/api/codex-folders/choose"
        with patch("codex_folders.subprocess.run") as picker:
            picker.return_value.stdout = f"{existing}/\n"
            picked = self.post(choose, {})
            self.assertEqual(picker.call_args.args[0][:2], ["/usr/bin/osascript", "-e"])
            picker.return_value.stdout = "\n"
            self.assertEqual(self.post(choose, {}), {"cancelled": True})
        listed = self.get(f'/api/codex-folder?id={picked["id"]}')
        self.assertEqual((listed["path"], listed["managed"], listed["removable"]), (str(existing), False, False))
        self.assertEqual(self.post(attach, {"path": str(alias)}), {"id": picked["id"], "already_listed": True})
        self.assertEqual(self.request(attach, {"path": str(keep)})[0], 400)
        self.assertEqual(self.request(attach, {"path": "relative/path"})[0], 400)
        self.assertEqual(self.request(attach, {"path": str(existing / "missing")})[0], 404)
        self.assertEqual(keep.read_text(), "Existing file")
        self.assertFalse(self.project_root.exists())
        self.assertEqual(sum(row["path"] == str(existing) for row in self.get("/api/overview")["codex_folders"]), 1)

        keep.unlink()
        self.post("/api/codex-folders/remove", {"id": picked["id"]})
        self.assertTrue(existing.is_dir())
        restored = self.post(attach, {"path": str(existing)})
        self.assertEqual(restored, {"id": picked["id"], "already_listed": False})

    def test_workspace_rename_stays_local_and_restores_default(self):
        route = "/api/workspace/name"
        self.assertEqual(self.get("/api/overview")["workspace_name"], "Project Command Center")
        self.assertEqual(self.post(route, {"name": "My creative workspace"})["name"], "My creative workspace")
        self.assertEqual(self.request(route, {"name": "Bad\nName"})[0], 400)
        store.prepare(self.db)
        self.assertEqual(self.get("/api/overview")["workspace_name"], "My creative workspace")
        self.assertEqual(self.post(route, {"name": ""})["name"], "Project Command Center")
        self.assertEqual(self.get("/api/overview")["workspace_name"], "Project Command Center")


if __name__ == "__main__":
    unittest.main()
