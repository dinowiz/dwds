"""Offline release checker and Tools tab tests."""
import hashlib
import io
import queue
import tempfile
import zipfile
import runpy
import tkinter as tk
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import ttk
from unittest.mock import Mock, patch

import app_update
import updates

Studio = runpy.run_path(str(Path(__file__).with_name("studio.pyw")))["Studio"]


class ReleaseTests(unittest.TestCase):
    def test_stable_windows_package(self):
        asset = {"name": "DWDS-v2.0.0-win64.zip", "state": "uploaded"}
        release = {"tag_name": "v2.0.0", "assets": [asset]}
        with patch.object(updates, "release", return_value=release) as fetch:
            self.assertEqual(updates.latest_dwds(), "v2.0.0")
            fetch.assert_called_once_with("dinowiz/dwds")
            for change in ({"draft": True}, {"prerelease": True}, {"assets": []},
                           {"assets": [dict(asset, state="open")]}, {"tag_name": "v2.0.0/../"}):
                fetch.return_value = dict(release, **change)
                with self.assertRaises(ValueError):
                    updates.latest_dwds()

    def test_daily_delay(self):
        now = datetime.now()
        self.assertGreater(updates.check_delay(now.isoformat()), 86_390)
        for value in (None, 123, "broken", (now + timedelta(days=1)).isoformat(),
                      (now - timedelta(days=1)).isoformat()):
            self.assertEqual(updates.check_delay(value), 0)
        self.assertTrue(updates.newer("v1.10.0", "v1.9.0"))


class ToolsTests(unittest.TestCase):
    def setUp(self):
        app = self.app = Studio.__new__(Studio)
        root = app.root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app.settings = {}
        app.store_settings = app.settings.update
        app.events = queue.Queue()
        app.write = Mock()
        app.installed_ytdlp = app.installed_deno = None
        app.notebook = ttk.Notebook(root)
        app.tools = ttk.Frame(app.notebook)
        app.notebook.add(app.tools, text="Tools")
        app.mono = ("Consolas", 10)
        app.build_tools(app.tools)

    def tearDown(self):
        if self.app.dwds_timer:
            self.app.root.after_cancel(self.app.dwds_timer)

    def check(self, result):
        app = self.app
        with patch.dict(Studio.check_dwds.__globals__, latest_dwds=Mock(side_effect=[result])):
            app.check_dwds()
            app.check_dwds()
            kind, tag = app.events.get(timeout=3)
            self.assertEqual(kind, "latest_dwds")
            app.dwds_checked(tag)
            self.assertTrue(app.events.empty())

    def test_cached_notice_and_offline_retry(self):
        app = self.app
        self.check(OSError())
        self.assertIn("Try again", app.dwds_status["text"])
        self.assertFalse(app.dwds_available())
        self.check("v999.0.0")
        self.check("v999.0.0")
        self.check(OSError())
        app.write.assert_called_once()
        self.assertTrue(app.dwds_available())
        self.assertIn("•", app.notebook.tab(app.tools, "text"))
        with patch("webbrowser.open", return_value=True) as browser:
            app.dwds_release.invoke()
            browser.assert_called_once_with("https://github.com/dinowiz/dwds/releases/tag/v999.0.0")
        self.check(updates.DWDS_VERSION)
        self.assertFalse(app.dwds_release.winfo_manager())
        self.assertEqual(app.notebook.tab(app.tools, "text"), "Tools")

    def test_fresh_cache_skips_request(self):
        app = self.app
        app.settings.update(latest_dwds=updates.DWDS_VERSION, dwds_checked=datetime.now().isoformat())
        app.schedule_dwds_check()
        self.assertFalse(app.dwds_checking)
        self.assertIsNotNone(app.dwds_timer)
        self.assertEqual(app.dwds_status["text"], "Up to date")


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in app_update.REQUIRED:
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"old")
        (self.root / "updates.py").write_text(f'DWDS_VERSION = "{updates.DWDS_VERSION}"')
        (self.root / "settings.json").write_bytes(b"personal")
        self.new = "v999.0.0"
        self.payload = self.package()
        filename = f"DWDS-{self.new}-win64.zip"
        self.item = dict(name=filename, size=len(self.payload), state="uploaded",
                         digest="sha256:" + hashlib.sha256(self.payload).hexdigest(),
                         browser_download_url=f"https://github.com/dinowiz/dwds/releases/download/{self.new}/{filename}")
        self.enterContext(patch("updates.release", return_value={"tag_name": self.new, "assets": [self.item]}))
        self.enterContext(patch("updates.fetch", side_effect=lambda _: io.BytesIO(self.payload)))

    def package(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as bundle:
            for name in app_update.REQUIRED | {"added_module.py"}:
                content = f'DWDS_VERSION = "{self.new}"' if name == "updates.py" else "new"
                bundle.writestr("DWDS/" + name, content)
        return data.getvalue()

    def prepare(self, rollback=False):
        return app_update.prepare(self.root, rollback, lambda _: None)

    def check_original(self):
        self.assertEqual((self.root / "studio.pyw").read_bytes(), b"old")
        self.assertEqual((self.root / "runtime/pythonw.exe").read_bytes(), b"old")
        self.assertFalse((self.root / "added_module.py").exists())
        self.assertEqual((self.root / "settings.json").read_bytes(), b"personal")

    def test_install_and_manual_rollback(self):
        work = self.prepare()
        with patch("app_update.launch_and_wait"):
            app_update.apply_update(self.root, work)
            self.assertEqual((self.root / "studio.pyw").read_bytes(), b"new")
            (self.root / "settings.json").write_bytes(b"changed")
            with patch.object(updates, "DWDS_VERSION", self.new):
                app_update.apply_update(self.root, self.prepare(True))
        self.assertEqual((self.root / "settings.json").read_bytes(), b"changed")
        self.assertFalse((self.root / "added_module.py").exists())
        self.assertEqual((self.root / "studio.pyw").read_bytes(), b"old")

    def test_automatic_rollback(self):
        work = self.prepare()
        with patch("app_update.launch_and_wait", side_effect=RuntimeError("startup failed")):
            with self.assertRaises(RuntimeError):
                app_update.apply_update(self.root, work)
        self.check_original()

    def test_locked_file_undoes_partial_install(self):
        work = self.prepare()
        rename = Path.rename

        def locked(path, dest):
            if path == self.root / "studio.pyw" and dest.parent.name == "original":
                raise PermissionError("locked")
            return rename(path, dest)

        with patch.object(Path, "rename", locked), self.assertRaises(PermissionError):
            app_update.apply_update(self.root, work)
        self.check_original()

    def test_corrupt_archive_and_tampered_stage(self):
        digest = self.item["digest"]
        self.item["digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            self.prepare()
        self.item["digest"] = digest
        work = self.prepare()
        (work / "incoming/studio.pyw").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            app_update.apply_update(self.root, work)
        self.check_original()

    def test_reject_unexpected_paths(self):
        for name in ("../bad", "DWDS/settings.json", "DWDS/bin/tool.exe", "DWDS/runtime/../../bad"):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as bundle:
                bundle.writestr(name, "bad")
            with self.assertRaises(ValueError):
                app_update.unpack(data, self.root / "unpacked")
