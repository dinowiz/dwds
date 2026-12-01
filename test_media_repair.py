"""Run with installed Python: python -m unittest test_media_repair."""
import subprocess
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from media_repair import INDEX, install
from profiles import BIN, Profile
from runner import run


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class MediaRepairTests(unittest.TestCase):
    def test_archived_blank_behind_fast_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "downloads"
            server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=tmp))
            self.addCleanup(server.server_close)
            Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"
            subprocess.run([BIN / "ffmpeg.exe", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.2",
                            root / "first.mp3"], check=True)
            (root / "second.mp3").write_bytes((root / "first.mp3").read_bytes())
            entries = "".join(f'<item><title>{name}</title><link>{base}/{name}.mp3</link>'
                              f'<enclosure url="{base}/{name}.mp3" type="audio/mpeg"/></item>'
                              for name in ("first", "second"))
            (root / "mix.rss").write_text(f'<rss version="2.0"><channel><title>Mix</title>{entries}</channel></rss>')
            p = Profile("Mix", base + "/mix.rss", str(folder), "music/%(title)s.%(ext)s", "archive.txt",
                        "--yes-playlist --extract-audio --audio-format mp3")
            log = []
            self.assertTrue(run(p, log.append).ok, log)
            archive = folder / p.archive
            original_archive = archive.read_bytes()
            first, second = (folder / "music" / name for name in ("first.mp3", "second.mp3"))
            healthy = first.stat()
            for legacy in (True, False):
                with self.subTest(legacy=legacy):
                    if legacy:
                        (folder / INDEX).unlink()
                    second.write_bytes(b"")
                    result = run(replace(p, fast_sync=True), log.append)
                    self.assertTrue(result.ok, log)
                    self.assertEqual(result.new, [str(second)])
                    self.assertGreater(second.stat().st_size, 0)
                    self.assertEqual(first.stat().st_mtime_ns, healthy.st_mtime_ns)
                    self.assertEqual(archive.read_bytes(), original_archive)

    def test_reject_invalid_or_changed_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            target, staged = (Path(tmp) / n for n in ("track.mp3", "staged.mp3"))
            target.touch()
            original = target.stat()
            staged.write_bytes(b"invalid audio")
            self.assertFalse(install(staged, target, original))
            self.assertEqual(target.stat().st_size, 0)
            subprocess.run([BIN / "ffmpeg.exe", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "sine=duration=0.2", staged], check=True)
            target.write_bytes(b"changed elsewhere")
            self.assertFalse(install(staged, target, original))
            self.assertEqual(target.read_bytes(), b"changed elsewhere")
