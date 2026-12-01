"""Plays Deezer's 30-second track previews with Windows' built-in MP3 player (MCI), so no extra tools."""
import ctypes
import os
import tempfile
import urllib.request
from pathlib import Path

ALIAS = "dwdspreview"
winmm = ctypes.windll.winmm


def mci(command):
    reply = ctypes.create_unicode_buffer(256)
    error = winmm.mciSendStringW(command, reply, 255, None)
    if error:
        text = ctypes.create_unicode_buffer(256)
        winmm.mciGetErrorStringW(error, text, 255)
        raise OSError(text.value or f"Windows couldn't play the preview (error {error}).")
    return reply.value


def fetch(url):
    """Downloads a preview clip to a temporary file and returns its path. Runs on a worker thread."""
    if not url.startswith("https://") or ".dzcdn.net/" not in url:
        raise ValueError("This item has no preview.")
    request = urllib.request.Request(url, headers={"User-Agent": "DownloadStudio/2"})
    with urllib.request.urlopen(request, timeout=15) as response:
        data = response.read(5 * 1024 * 1024)  # previews are ~0.5 MB
    handle, name = tempfile.mkstemp(prefix="dwds-preview-", suffix=".mp3")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    return Path(name)


class Player:
    def __init__(self):
        self.path = None

    def play(self, path):
        self.stop()
        self.path = path
        mci(f'open "{path}" type mpegvideo alias {ALIAS}')
        mci(f"set {ALIAS} time format milliseconds")
        mci(f"play {ALIAS}")

    def state(self):
        """(mode, seconds in, total seconds); mode is "playing", "paused" or "stopped"."""
        if not self.path:
            return "stopped", 0, 0
        try:
            mode = mci(f"status {ALIAS} mode")
            at = int(mci(f"status {ALIAS} position") or 0) // 1000
            total = int(mci(f"status {ALIAS} length") or 0) // 1000
            return (mode if mode in ("playing", "paused") else "stopped"), at, total
        except (OSError, ValueError):
            return "stopped", 0, 0

    def pause(self):
        if self.path:
            mci(f"pause {ALIAS}")

    def resume(self):
        if self.path:
            mci(f"resume {ALIAS}")

    def stop(self):
        if self.path:
            try:
                mci(f"close {ALIAS}")
            except OSError:
                pass
            self.path.unlink(missing_ok=True)
            self.path = None
