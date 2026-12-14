"""Verify in-place library imports and the public-facing local scan summary."""

import io
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest

import scan_library
import store


class LibraryScanTest(unittest.TestCase):
    def test_prepare_checks_the_local_database_before_accessing_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "app folder" / "data" / "workspace.sqlite3"
            with self.assertRaises(ValueError):
                scan_library.prepare_scan(db)
            self.assertFalse(db.parent.exists())
            store.prepare(db)
            before = db.read_bytes()
            scan_library.prepare_scan(db)
            private = db.parent / "library-scan"
            self.assertEqual(private.stat().st_mode & 0o777, 0o700)
            self.assertEqual(list(private.iterdir()), [])
            (private / "chatgpt.jsonl").symlink_to(root / "elsewhere")
            with self.assertRaises(ValueError):
                scan_library.prepare_scan(db)
            self.assertEqual(before, db.read_bytes())

    def test_prepare_refuses_an_unrelated_database(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "workspace.sqlite3"
            db.touch(mode=0o600)
            with sqlite3.connect(db) as other:
                other.execute("CREATE TABLE other(id INTEGER)")
            with self.assertRaises(ValueError):
                scan_library.prepare_scan(db)
            self.assertFalse((db.parent / "library-scan").exists())

    def test_rollout_includes_visible_roles_and_excludes_runtime_items(self):
        def record(role, *parts, item_id=None):
            return json.dumps({"type": "response_item", "payload": {
                "type": "message", "role": role, "id": item_id,
                "content": [{"type": "input_text", "text": value} for value in parts],
            }}).encode() + b"\n"

        source = io.BytesIO(
            record("developer", "runtime developer message")
            + record("user", "<environment_context>fixture</environment_context>")
            + record("user", "A question", item_id="u")
            + record("assistant", "A response", item_id="a")
            + record("assistant", "Repeated", item_id="a")
            + b'{"type":"response_item","payload":{"type":"function_call_output","output":"Tool text"}}\n'
        )
        messages, errors = scan_library.transcript_from_rollout(source)
        self.assertEqual(errors, 0)
        self.assertEqual(messages, [{"role": "user", "content": "A question"},
                                    {"role": "assistant", "content": "A response"}])

    def test_import_is_searchable_preserves_filing_and_survives_prepare(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "workspace.sqlite3"
            store.prepare(database)
            thread_id = "00000000-0000-4000-8000-000000000001"
            with store.connection(database) as db:
                project = store.create_project(db, "Sample", None, "")
                store.upsert(db, "codex", thread_id, "Empty", 12345, 1, [])
                db.execute("UPDATE conversations SET project_id=? WHERE external_id=?", (project, thread_id))
            row = {
                "id": thread_id, "title": "Updated local title", "update_time": 12345,
                "is_archived": True, "state": "complete", "clipped": 0, "messages": [
                    {"role": "user", "content": "staging fixture beacon API_KEY=fixturesecret12345"},
                    {"role": "assistant", "content": "fixture response"},
                ],
            }
            totals = scan_library.import_rows(database, "codex", [row])
            self.assertEqual(totals["with_text"], 1)
            self.assertEqual(totals["messages"], 2)
            self.assertEqual(scan_library.import_rows(database, "codex", [row])["changed"], 0)
            scan_library.import_rows(database, "codex", [{**row, "state": "failed", "messages": []}])
            store.prepare(database)
            with store.connection(database) as db:
                hit, = store.conversations(db, source="codex", query="fixture beacon")["items"]
                self.assertEqual(hit["project_id"], project)
                self.assertEqual(hit["title"], "Updated local title")
                messages = db.execute("SELECT messages FROM conversations WHERE id=?", (hit["id"],)).fetchone()[0]
                self.assertIn("[redacted]", messages)
                self.assertNotIn("fixturesecret12345", messages)
                report, = scan_library.read_scan_summary(db)
                self.assertEqual(report["failed"], 1)

    def test_local_history_in_place(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "app" / "workspace.sqlite3"
            store.prepare(database)
            index = root / "state_5.sqlite"
            with sqlite3.connect(index) as db:
                db.execute("""CREATE TABLE threads(id, title, updated_at_ms, updated_at, created_at_ms,
                           created_at, archived, rollout_path, source, thread_source, agent_role)""")
                for n, parent in enumerate(["sessions/2026/03/01", "archived_sessions", "other", "sessions"]):
                    path = root / parent / f"sample-{n}.jsonl"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    payload = {"type": "message", "role": "user",
                               "content": [{"type": "input_text", "text": f"sample-{n}"}]}
                    path.write_text(json.dumps({"type": "response_item", "payload": payload}) + "\n")
                    db.execute("INSERT INTO threads VALUES (?,?,NULL,200,NULL,100,?,?,?,?,?)",
                               (f"00000000-0000-4000-8000-{n:012d}", "Test chat", int(n == 1),
                                str(path), "cli", "user", "internal" if n == 3 else None))
            original = index.read_bytes()
            summary = scan_library.import_rows(database, "codex", scan_library.codex_rows(root))
            self.assertEqual((summary["threads"], summary["with_text"], summary["failed"]), (3, 2, 1))
            self.assertEqual(index.read_bytes(), original)
            with store.connection(database) as db:
                hits = store.conversations(db, query="sample")["items"]
                self.assertEqual(sorted(row["archived"] for row in hits), [0, 1])
                self.assertTrue(all(row["created"] == 100 for row in hits))

    def test_chatgpt_retry_keeps_the_best_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chatgpt.jsonl"
            path.touch(mode=0o600)
            entries = [
                {"id": "fixture-1", "state": "partial", "messages": []},
                {"id": "fixture-1", "state": "complete", "messages": [{"role": "user", "content": "Fixture"}]},
                {"id": "fixture-1", "state": "failed", "messages": []},
            ]
            path.write_text("".join(json.dumps(row) + "\n" for row in entries))
            self.assertEqual(list(scan_library.chatgpt_rows(path)), [dict(entries[1], update_time=0)])


    def test_rate_limited_inventory_preserves_available_text(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inventory = root / "inventory.jsonl"
            scan = root / "chatgpt.jsonl"
            for file in (inventory, scan):
                file.touch(mode=0o600)
            first = {"id": "first", "title": "First", "state": "pending", "messages": []}
            second = {"id": "second", "title": "Second", "state": "pending", "messages": []}
            inventory.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n")
            scan.write_text(json.dumps({
                **first, "state": "complete", "messages": [{"role": "user", "content": "Retrieved text"}],
            }) + "\n" + json.dumps({**second, "state": "failed"}) + "\n")
            self.assertEqual(
                [(row["id"], row["state"]) for row in scan_library.chatgpt_rows(scan, inventory, True)],
                [("first", "complete"), ("second", "pending")],
            )


if __name__ == "__main__":
    unittest.main()
