"""Only mocked feeds and a private temporary settings folder are used here."""

import json
import os
from pathlib import Path
import stat
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

import update_feed
import update_manager


class ManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / "data"
        self.data.mkdir(mode=0o700)
        self.db = self.data / "workspace.sqlite3"  # Must never be opened or created.
        self.file = self.data / "update-settings.json"
        self.install = Mock()
        self.latest = self.mock(patch.object(update_feed, "latest", return_value="1.10.0"))
        self.download = self.mock(patch.object(update_feed, "download", return_value=b"verified"))
        self.mock(patch.object(update_feed, "VERSION", "1.3.0"))
        self.clock = self.mock(patch.object(update_manager, "time", return_value=1800000000))
        self.mock(patch.dict(os.environ, CC_NO_UPDATE_CHECK="0"))

    def mock(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def manager(self, **kwargs):
        kwargs.setdefault("install", self.install)
        manager = update_manager.Manager(self.db, **kwargs)
        self.addCleanup(manager.close)
        return manager

    def wait(self, manager, state):
        with manager._lock:
            self.assertTrue(manager._lock.wait_for(
                lambda: manager.status()["state"] == state and not manager._working, timeout=3),
                manager.status())
        return manager.status()

    def available(self):
        manager = self.manager()
        self.assertEqual(manager.post("check", {})["state"], "checking")
        self.wait(manager, "available")
        return manager

    def test_init_is_passive_and_posts_are_strict(self):
        m = self.manager()
        self.assertEqual(m.status(), dict(version="1.3.0", latest=None, automatic=True,
                                         checked=None, error=None, state="idle"))
        m.status()["latest"] = "1.10.0"
        for action, payload in [("other", {}), ("check", []), ("check", {"url": "ignored"}),
                                ("settings", {"automatic": 1}), ("settings", {"automatic": False, "x": 3}),
                                ("install", {}), ("install", {"version": None}), ("install", {"version": "1.10.0"})]:
            with self.assertRaises(update_manager.Problem):
                m.post(action, payload)
        self.assertEqual(list(self.data.iterdir()), [])
        self.latest.assert_not_called()
        self.download.assert_not_called()

    def test_automatic_cache_daily_check_and_opt_out(self):
        m = self.manager()
        m.start()
        m.start()
        self.wait(m, "available")
        self.latest.assert_called_once_with()
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertFalse(self.db.exists())
        m.close()
        m = self.manager()
        self.assertEqual(m.status()["latest"], "1.10.0")
        self.assertEqual(m.status()["checked"], self.clock())
        m.start()
        m.post("settings", {"automatic": False})
        m.close()
        self.clock.return_value += 86400
        self.latest.return_value = None
        m = self.manager()
        m.start()
        self.assertFalse(m.status()["automatic"])
        self.latest.assert_called_once_with()
        m.post("settings", {"automatic": True})
        result = self.wait(m, "idle")
        self.assertIsNone(result["latest"])
        self.assertEqual(result["checked"], self.clock())
        self.assertEqual(self.latest.call_count, 2)
        self.assertIsNone(self.manager().status()["latest"])

    def test_environment_disables_only_background_checks(self):
        os.environ["CC_NO_UPDATE_CHECK"] = "1"
        m = self.manager()
        m.start()
        self.assertEqual(m.status()["state"], "idle")
        self.latest.assert_not_called()
        m.post("check", {})
        self.wait(m, "available")
        self.latest.assert_called_once_with()

    def test_cache_can_only_offer_newer_versions(self):
        self.available().close()
        update_feed.VERSION = "1.10.0"
        m = self.manager()
        self.assertIsNone(m.status()["latest"])
        with self.assertRaises(update_manager.Problem):
            m.post("install", {"version": "1.10.0"})
        data = json.loads(self.file.read_text())
        data["latest"] = "1.20.0/other"
        self.file.write_text(json.dumps(data))
        m = self.manager()
        self.assertIsNone(m.status()["latest"])
        with self.assertRaises(update_manager.Problem):
            m.post("install", {"version": data["latest"]})
        self.download.assert_not_called()

    def test_only_cached_offer_revalidated_once_then_restart_or_rollback(self):
        self.available().close()
        m = self.manager()
        for payload in [{"version": "2.0.0"}, {"version": "1.10.0", "path": "file"}, {"version": []}]:
            with self.assertRaises(update_manager.Problem):
                m.post("install", payload)
        self.download.assert_not_called()
        proceed = Event()
        self.addCleanup(proceed.set)
        self.download.side_effect = lambda version: proceed.wait(3) and b"verified"
        self.assertEqual(m.post("install", {"version": "1.10.0"})["state"], "installing")
        with self.assertRaises(update_manager.Problem):
            m.post("check", {})
        with self.assertRaises(update_manager.Problem):
            m.post("install", {"version": "1.10.0"})
        proceed.set()
        self.wait(m, "restarting")
        with self.assertRaises(update_manager.Problem):
            m.post("install", {"version": "1.10.0"})
        self.download.assert_called_once_with("1.10.0")
        self.install.assert_called_once_with("1.10.0", b"verified")
        m.failed("Restored the previous version.")
        self.assertEqual(m.status()["state"], "error")
        self.assertEqual(m.status()["error"], "Restored the previous version.")

    def test_installer_disabled_and_errors_are_safe(self):
        self.available().close()
        m = self.manager(install=None)
        with self.assertRaises(update_manager.Problem):
            m.post("install", {"version": "1.10.0"})
        self.download.assert_not_called()
        m = self.manager()
        self.download.side_effect = update_feed.Problem("The release changed.")
        m.post("install", {"version": "1.10.0"})
        self.assertEqual(self.wait(m, "error")["error"], "The release changed.")
        self.install.assert_not_called()
        self.download.side_effect = None
        self.install.side_effect = RuntimeError("Private filename")
        m.post("install", {"version": "1.10.0"})
        self.assertNotIn("Private filename", self.wait(m, "error")["error"])
        self.install.side_effect = update_feed.Problem("Quit your other window first.")
        m.post("install", {"version": "1.10.0"})
        self.assertEqual(self.wait(m, "error")["error"], "Quit your other window first.")

    def test_check_failure_keeps_last_success_and_retries(self):
        m = self.available()
        last = self.clock()
        self.clock.return_value += 86400
        self.latest.side_effect = RuntimeError("Sensitive URL")
        m.start()
        result = self.wait(m, "error")
        self.assertEqual(result["latest"], "1.10.0")
        self.assertEqual(result["checked"], last)
        self.assertNotIn("Sensitive URL", result["error"])
        self.assertEqual(self.latest.call_count, 2)
        self.latest.side_effect = None
        self.clock.return_value += 3600
        with m._lock:
            m._lock.notify_all()
        self.assertIsNone(self.wait(m, "available")["error"])
        self.assertEqual(self.latest.call_count, 3)

    def test_opt_out_during_a_check_is_preserved(self):
        entered, proceed = Event(), Event()
        self.addCleanup(proceed.set)

        def latest():
            entered.set()
            proceed.wait(3)
            return "1.4.0"

        self.latest.side_effect = latest
        m = self.manager()
        m.start()
        self.assertTrue(entered.wait(3))
        with self.assertRaises(update_manager.Problem):
            m.post("check", {})
        self.assertFalse(m.post("settings", {"automatic": False})["automatic"])
        proceed.set()
        self.assertFalse(self.wait(m, "available")["automatic"])
        self.assertFalse(self.manager().status()["automatic"])
        self.latest.assert_called_once_with()

    def test_restart_error_reported_by_callback_is_not_overwritten(self):
        m = self.available()
        self.install.side_effect = lambda *_: m.failed("Rolled back.")
        m.post("install", {"version": "1.10.0"})
        self.assertEqual(self.wait(m, "error")["error"], "Rolled back.")

    def test_close_during_download_cancels_install(self):
        m = self.available()
        entered, proceed = Event(), Event()
        self.addCleanup(proceed.set)

        def download(version):
            entered.set()
            proceed.wait(3)
            return b"verified"

        self.download.side_effect = download
        m.post("install", {"version": "1.10.0"})
        self.assertTrue(entered.wait(3))
        m.close()
        proceed.set()
        with m._lock:
            self.assertTrue(m._lock.wait_for(lambda: not m._working, timeout=3))
        self.install.assert_not_called()
        with self.assertRaises(update_manager.Problem):
            m.post("check", {})

    def test_missing_or_linked_parent_is_never_created_or_followed(self):
        self.data.rmdir()
        m = self.manager()
        with self.assertRaises(update_manager.Problem):
            m.post("settings", {"automatic": False})
        self.assertFalse(self.data.exists())
        other = self.root / "other"
        other.mkdir()
        self.data.symlink_to(other)
        m = self.manager()
        with self.assertRaises(update_manager.Problem):
            m.post("settings", {"automatic": False})
        self.assertFalse(list(other.iterdir()))

    def test_refuse_foreign_settings_even_after_init(self):
        before = self.manager()
        self.file.write_text('{"automatic":false}')
        self.file.chmod(0o600)
        for manager in (before, self.manager()):
            with self.assertRaises(update_manager.Problem):
                manager.post("settings", {"automatic": True})
        self.assertEqual(self.file.read_text(), '{"automatic":false}')
        self.assertEqual(list(self.data.iterdir()), [self.file])

    def test_refuse_settings_symlinks_hardlinks_and_public_files(self):
        self.available().close()
        target = self.root / "private"
        self.file.rename(target)
        saved = target.read_bytes()
        for kind in ("symlink", "hardlink", "public"):
            if kind == "symlink":
                self.file.symlink_to(target)
            elif kind == "hardlink":
                os.link(target, self.file)
            else:
                self.file.write_bytes(saved)
                self.file.chmod(0o644)
            m = self.manager()
            self.assertFalse(m.status()["automatic"])
            self.assertIsNone(m.status()["latest"])
            with self.assertRaises(update_manager.Problem):
                m.post("settings", {"automatic": True})
            self.assertEqual(self.file.read_bytes(), saved)
            self.file.unlink()
            self.assertEqual(target.read_bytes(), saved)
