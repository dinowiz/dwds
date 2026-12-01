import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import urlsplit

# Everything the app needs lives in this folder so it can be copied anywhere.
ROOT = Path(__file__).resolve().parent
BIN = ROOT / "bin"
LOGS = ROOT / "logs"
PRESETS = ROOT / "presets.json"
SETTINGS = ROOT / "settings.json"
QUEUE = ROOT / "queue.json"
RECENT = ROOT / "recent.json"
HISTORY = ROOT / "history.json"
STATUS = ROOT / "status.json"
QUICK_ARCHIVE = ROOT / "quick-archive.txt"  # links Quick download has fetched, when "Skip links downloaded before" is on
DATA_FILES = (PRESETS, SETTINGS, QUEUE, RECENT, HISTORY, STATUS, QUICK_ARCHIVE)  # what a backup contains
HISTORY_LIMIT = 100
APP_NAME = "DWiz Download Studio"
SHORT_NAME = "DWDS"
DEFAULT = ("--ignore-errors --format bestaudio --extract-audio --audio-format mp3 --audio-quality 320K "
           "--yes-playlist --hls-prefer-native --embed-thumbnail --add-metadata")
BROWSERS = ("", "firefox", "chrome", "edge", "brave", "opera", "vivaldi")
SCHEDULES = ("daily", "weekly", "off")
# Crops cover art to a centred square before it is embedded. yt-dlp only runs the
# converter when the thumbnail changes format, so already-square jpg covers are left alone.
SQUARE_ART = ["--convert-thumbnails", "jpg", "--ppa",
              "ThumbnailsConvertor:-qmin 1 -q:v 1 -vf crop=\"'if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'\""]
# Drops "(Official Video)", "[Lyrics]", "(HD)" and similar from titles, then splits
# "Artist - Song" into separate artist and title tags. The filename keeps the artist.
TITLE_JUNK = (r"(?i)\s*[\(\[][^\)\]]*\b(?:official|lyrics?|audio|video|visuali[sz]er|music\s*video|hd|hq|4k|mv|m/v)"
              r"\b[^\)\]]*[\)\]]")
CLEAN_TAGS = ["--replace-in-metadata", "title", TITLE_JUNK, "",
              "--parse-metadata", "title:%(meta_artist)s - %(meta_title)s"]
ALBUM_TAG = ["--parse-metadata", "%(playlist_title|)s:%(meta_album)s"]
SPONSORBLOCK = ["--sponsorblock-remove", "music_offtopic"]
# Single-pass EBU R128 levelling; -ar keeps 44.1 kHz (loudnorm would otherwise upsample).
NORMALIZE = ["--ppa", "ExtractAudio+ffmpeg_o:-af loudnorm=I=-14:TP=-1.5:LRA=11 -ar 44100"]
MEDIA = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac", ".mp4", ".mkv", ".webm", ".mov"}


def js_runtime():
    """yt-dlp needs a JavaScript runtime for full YouTube support; use the bundled Deno when present."""
    deno = BIN / "deno.exe"
    return ["--js-runtimes", f"deno:{deno}"] if deno.exists() else []


def tokens(line):
    # Options use Windows double-quoted paths. Preserve their backslashes.
    import ctypes
    from ctypes import wintypes
    split = ctypes.windll.shell32.CommandLineToArgvW
    split.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    pointer = split("program " + line, ctypes.byref(count))
    if not pointer:
        raise ctypes.WinError()
    try:
        return pointer[1:count.value]
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(pointer, ctypes.c_void_p))


def is_url(text):
    url = urlsplit(text)
    return url.scheme in ("http", "https") and bool(url.hostname) and not any(c.isspace() for c in text)


def is_youtube_url(url):
    try:
        host = (urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        return False  # The download worker reports invalid URLs from saved queue entries.
    return any(host == domain or host.endswith("." + domain)
               for domain in ("youtube.com", "youtu.be", "youtube-nocookie.com"))


def resolve(path):
    """Turns a stored folder into a full path. Folders may omit the drive letter ('\\Music'),
    meaning the drive DWDS runs from, or be relative to the DWDS folder, so copies stay portable."""
    if not path:
        return None
    p = Path(path)
    if p.is_absolute():
        return p
    if path.startswith(("\\", "/")) and not path.startswith(("\\\\", "//")):
        return Path(ROOT.drive + path)
    return (ROOT / p).resolve()


def portable(path):
    """The form resolve() reads back: drops the drive letter when it's the DWDS drive."""
    p = Path(path)
    if p.is_absolute() and p.drive.lower() == ROOT.drive.lower() and not str(p).startswith("\\\\"):
        return str(p)[len(p.drive):]
    return path


@dataclass
class Profile:
    name: str
    url: str
    folder: str
    template: str
    archive: str
    options: str
    cookies: str = ""
    square_art: bool = False
    fast_sync: bool = False
    clean_tags: bool = False
    album_tag: bool = False
    sponsorblock: bool = False
    normalize: bool = False
    m3u: bool = False
    group: str = ""
    schedule: str = "daily"
    speed_limit: str = ""

    @property
    def label(self):
        """Display name: the preset name, or a short form of the link for one-off downloads."""
        if self.name:
            return self.name
        url = urlsplit(self.url)
        short = (url.hostname or "").removeprefix("www.") + url.path + (f"?{url.query}" if url.query else "")
        return "One-off • " + (short[:60] + "…" if len(short) > 61 else short)

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def where(self):
        return resolve(self.folder)

    def converts_to_mp3(self):
        args = tokens(self.options)
        return any(args[i:i + 2] == ["--audio-format", "mp3"] for i in range(len(args)))

    def command(self, extra=()):
        if not is_url(self.url):
            raise ValueError("Enter a complete http or https media URL.")
        if not self.folder or not self.where().is_absolute():
            raise ValueError("Choose a full destination folder.")
        if not self.template:
            raise ValueError("Enter a filename template.")
        if self.cookies not in BROWSERS:
            raise ValueError("Choose a browser from the cookies list.")
        if self.speed_limit and not valid_rate(self.speed_limit):
            raise ValueError("Enter the speed limit as a number with K or M after it, like 500K or 2M.")
        args = [str(BIN / "yt-dlp.exe"), "--ignore-config", "--newline", "--encoding", "utf-8",
                "--ffmpeg-location", str(BIN), *js_runtime()]
        if is_youtube_url(self.url):
            args += ["-t", "sleep"]
        args += tokens(self.options)
        if self.cookies:
            args += ["--cookies-from-browser", self.cookies]
        if self.square_art:
            args += SQUARE_ART
        if self.clean_tags:
            args += CLEAN_TAGS
        if self.album_tag:
            args += ALBUM_TAG
        if self.sponsorblock:
            args += SPONSORBLOCK
        if self.normalize and self.converts_to_mp3():
            args += NORMALIZE
        if self.fast_sync:
            # Stops at the first archived item: quick on newest-first pages such as SoundCloud likes.
            args += ["--break-on-existing"]
        args += [*extra, "--output", self.template]
        if self.speed_limit:
            args += ["--limit-rate", self.speed_limit]  # after extra, so it beats the overall limit
        if self.archive:
            archive = self.archive
            if archive.startswith(("\\", "/")) and not archive.startswith(("\\\\", "//")):
                archive = ROOT.drive + archive
            args += ["--download-archive", archive]
        return args + ["--", self.url]


def valid_rate(text):
    return bool(re.fullmatch(r"\d+(\.\d+)?[KMG]?", text or "", re.I))


def safe_name(text):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text).strip(" .") or "playlist"


def write_m3u(profile):
    """Writes '<preset>.m3u8' in the preset folder listing its media, newest first. Returns the path."""
    folder = profile.where()
    if not folder or not folder.is_dir():
        return None
    files = [f for f in folder.rglob("*") if f.suffix.lower() in MEDIA and f.is_file()]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    target = folder / f"{safe_name(profile.name)}.m3u8"
    lines = ["#EXTM3U"] + [f.relative_to(folder).as_posix() for f in files]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_dict(path):
    try:
        data = read_json(path, {})
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def load():
    return {p.name: p for p in map(Profile.from_dict, read_json(PRESETS, []))}


def save(profiles):
    write_json(PRESETS, [asdict(p) for p in profiles.values()])


def load_settings():
    return read_dict(SETTINGS)


def save_settings(settings):
    write_json(SETTINGS, settings)


def save_recent(files, when):
    """Remembers the files the last finished run added, for the What's new list."""
    write_json(RECENT, {"when": when, "files": files})


def load_recent():
    return read_dict(RECENT)


def load_history():
    try:
        data = read_json(HISTORY, [])
    except ValueError:
        data = []
    return [item for item in data if isinstance(item, dict) and isinstance(item.get("url"), str)]


def save_history(items):
    write_json(HISTORY, items[:HISTORY_LIMIT])


def load_status():
    """Per-preset result of the last run: {name: {when, new, archived, failed, ok}}."""
    return read_dict(STATUS)


def save_status(name, result, when):
    status = load_status()
    before = status.get(name) if isinstance(status.get(name), dict) else {}
    streak = 0 if result.ok else int(before.get("streak") or 0) + 1  # failed runs in a row
    status[name] = {"streak": streak, "when": when, "new": len(result.new), "archived": result.archived,
                    "failed": len(result.errors) or (1 if result.code else 0), "ok": result.ok,
                    "files": result.new[:500]}  # for What's new › one preset
    write_json(STATUS, status)
