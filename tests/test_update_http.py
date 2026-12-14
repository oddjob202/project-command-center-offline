"""Exercise the Mac launcher and restart with a signed, wholly local release."""

from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import select
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest

import library_files
import share_package


_FEED = b"""
def latest():
    return "1.4.0" if _newer("1.4.0") else None

def download(version):
    data = _PUBLIC_KEY.with_name("fixture.zip").read_bytes()
    _verify(data, _PUBLIC_KEY.with_name("fixture.sig").read_bytes(), version)
    return data
"""
_PID = b"""
    with Path(__file__).with_name("fixture-pids").open("a") as stream:
        print(os.getpid(), file=stream)
"""
_FAIL = b"""
    Path(__file__).with_name("fixture-started").touch()
    raise RuntimeError("Failed trial startup")
"""


def stamp(files):
    files["update-manifest.json"] = json.dumps({
        name: sha256(data).hexdigest() for name, data in files.items()
        if name not in library_files.EMPTY and name != "update-manifest.json"
    }, sort_keys=True).encode()


class UpdateHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys = tempfile.TemporaryDirectory()
        cls.addClassCleanup(keys.cleanup)
        cls.key = Path(keys.name) / "fixture.pem"
        subprocess.run(["/usr/bin/openssl", "genrsa", "-out", cls.key, "3072"],
                       check=True, stderr=subprocess.DEVNULL)
        cls.public = subprocess.check_output(["/usr/bin/openssl", "rsa", "-in", cls.key, "-pubout"],
                                             stderr=subprocess.DEVNULL)

    def launch(self, failing):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.app = home / "Fixture App"
        self.db = self.app / "data" / "workspace.sqlite3"
        source = Path(library_files.__file__).resolve().parent
        files = {name: (source / name).read_bytes() for name in library_files.FILES
                 if name not in library_files.EMPTY and name != "update-manifest.json"}
        files["update-key.pem"] = self.public
        files["update_feed.py"] = re.sub(rb'^VERSION = ".*"$', b'VERSION = "1.3.0"',
                                         files["update_feed.py"], flags=re.MULTILINE) + _FEED
        files["command_center.py"] = files["command_center.py"].replace(b"def main():", b"def main():" + _PID)
        stamp(files)
        self.seeds = {name: json.dumps(value).encode() + b"  \n" for name, value in library_files.EMPTY.items()}
        self.original = files.copy()
        for name, data in {**files, **self.seeds}.items():
            path = self.app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        launcher = self.app / "Launch.command"
        launcher.chmod(0o700)
        files.update({name: json.dumps(value).encode() for name, value in library_files.EMPTY.items()})
        files["update_feed.py"] = files["update_feed.py"].replace(b'VERSION = "1.3.0"', b'VERSION = "1.4.0"')
        if failing:
            entry = b'if __name__ == "__main__":'
            before, guard, after = files["command_center.py"].rpartition(entry)
            self.assertTrue(guard)
            files["command_center.py"] = before + guard + _FAIL + after
        stamp(files)
        archive = share_package._archive(files)
        (self.app / "fixture.zip").write_bytes(archive)
        signature = subprocess.check_output(["/usr/bin/openssl", "dgst", "-sha256", "-sign", self.key],
                                            input=archive)
        (self.app / "fixture.sig").write_bytes(signature)
        self.server = subprocess.Popen(
            [launcher, "--no-open-browser", "--port", "0"], cwd=home,
            env=dict(os.environ, HOME=str(home), CC_NO_UPDATE_CHECK="1"),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self.stop)
        self.assertTrue(select.select([self.server.stdout], [], [], 12)[0])
        line = self.server.stdout.readline().strip()
        self.assertRegex(line, r"http://127\.0\.0\.1:\d+$")
        self.authority = line.split("http://")[-1]
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("""INSERT INTO conversations(source, external_id, title, updated, archived, messages, body)
                          VALUES ('codex','fixture','Keep me',1,0,'[]','')""")
            db.commit()
        artwork = home / "linked artwork.jpg"
        artwork.write_bytes(b"private")
        self.link = self.db.parent / "artwork.jpg"
        self.link.symlink_to(artwork)

    def stop(self):
        if self.server.poll() is None:
            self.server.terminate()
        self.server.communicate(timeout=8)

    def request(self, path="/api/updates", payload=None, origin=True):
        headers = {"Content-Type": "application/json", "X-Command-Center": "local"}
        if origin:
            headers["Origin"] = "http://" + self.authority
        with closing(HTTPConnection(self.authority, timeout=3)) as conn:
            conn.request("GET" if payload is None else "POST", path,
                         None if payload is None else json.dumps(payload), headers)
            response = conn.getresponse()
            data = response.read()
            self.assertIn(response.status, (200, 202) if origin else (403,), data[:200])
            return json.loads(data)

    def wait(self, *states):
        deadline = time.monotonic() + 25
        last = None
        while time.monotonic() < deadline:
            if self.server.poll() is not None:
                self.fail("Server stopped during update. " + self.server.stdout.read()[-1000:])
            try:
                last = self.request()
                if last["state"] in states:
                    return last
            except (OSError, HTTPException):
                pass  # The listener is briefly offline while the process restarts.
            time.sleep(0.05)
        self.fail(f"Update did not finish. Last response was {last}")

    def exercise(self, failing):
        self.launch(failing)
        inode = self.db.stat().st_ino
        before = self.request("/api/mac/status")
        self.assertEqual(before["conversations"], 1)
        self.assertEqual(self.request()["version"], "1.3.0")
        self.request("/api/updates/settings", {"automatic": False})
        self.request("/api/updates/check", {}, origin=False)
        self.request("/api/updates/check", {})
        self.assertEqual(self.wait("available", "error")["latest"], "1.4.0")
        self.request("/api/updates/install", {"version": "1.4.0"})
        result = self.wait("idle", "error")
        if failing:
            self.assertTrue((self.app / "fixture-started").exists(), result)
            self.assertEqual((result["version"], result["state"]), ("1.3.0", "error"))
            for name, data in self.original.items():
                self.assertEqual((self.app / name).read_bytes(), data, name)
        else:
            self.assertEqual((result["version"], result["state"]), ("1.4.0", "idle"), result)
        self.assertFalse(result["automatic"])
        self.assertEqual(self.request("/api/mac/status"), before)
        self.assertIsNone(self.server.poll())
        pids = (self.app / "fixture-pids").read_text().splitlines()
        self.assertEqual(pids, [str(self.server.pid)] * 2)
        self.assertEqual(self.db.stat().st_ino, inode)
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(self.link.read_bytes(), b"private")
        for name, data in self.seeds.items():
            self.assertEqual((self.app / name).read_bytes(), data)
        updates = self.app / ".cc-updates"
        self.assertFalse((updates / "pending.json").exists())
        backup, = updates.glob("release-*/workspace.sqlite3")
        self.assertEqual(stat.S_IMODE(backup.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual((backup.parent / "previous/update_feed.py").read_bytes(), self.original["update_feed.py"])
        for path in (self.db, backup):
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                self.assertEqual(db.execute("SELECT title FROM conversations").fetchall(), [("Keep me",)])

    def test_install(self):
        self.exercise(False)

    def test_rollback(self):
        self.exercise(True)
