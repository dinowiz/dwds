"""Reads what a link is before downloading: the Quick download preview and the playlist picker."""
import hashlib
import json
import re
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from profiles import BIN, js_runtime


def run_json(url, extra, cookies, timeout):
    cmd = [str(BIN / "yt-dlp.exe"), "--ignore-config", "--dump-single-json", "--flat-playlist",
           "--no-warnings", "--socket-timeout", "15", *js_runtime(), *extra]
    if cookies:
        cmd += ["--cookies-from-browser", cookies]
    try:
        run = subprocess.run(cmd + ["--", url], capture_output=True, encoding="utf-8", errors="replace",
                             timeout=timeout, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        info = json.loads(run.stdout) if run.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        info = None
    return info if isinstance(info, dict) else None


def first_thumb(info):
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = [t for t in info.get("thumbnails") or [] if isinstance(t, dict) and t.get("url")]
    return thumbs[-1]["url"] if thumbs else None


def size_of(info, kbps):
    """Estimated download size in bytes: from the bitrate when converting, else the chosen formats."""
    duration = info.get("duration")
    if kbps and isinstance(duration, (int, float)):
        return duration * kbps * 125
    total = 0
    for fmt in info.get("requested_formats") or [info]:
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if not size:
            return None
        total += size
    return total or None


def lookup(url, playlist, cookies="", selector="", kbps=None):
    """Returns a small dict describing the link, or None if yt-dlp couldn't read it."""
    base = ["--playlist-end", "1", "--yes-playlist" if playlist else "--no-playlist"]
    info = run_json(url, base + (["--format", selector] if selector else []), cookies, 60)
    if info is None and selector:
        info = run_json(url, base, cookies, 60)  # e.g. a video format asked of an audio-only site
        kbps = None
    if info is None:
        return None
    by = info.get("uploader") or info.get("channel") or info.get("artist") or ""
    if info.get("_type") == "playlist":
        return {"kind": "playlist", "title": info.get("title") or "Untitled playlist", "by": by,
                "count": info.get("playlist_count"), "thumb": first_thumb(info)}
    return {"kind": "item", "title": info.get("title") or "Untitled", "by": by, "duration": info.get("duration"),
            "bytes": size_of(info, kbps), "thumb": first_thumb(info)}


THUMBS = Path(tempfile.gettempdir()) / "dwds-thumbs"


def thumbnail(url, height=40):
    """Downloads a cover/thumbnail and converts it to a small PNG Tk can show, using the bundled FFmpeg."""
    if not url:
        return None
    THUMBS.mkdir(exist_ok=True)
    target = THUMBS / (hashlib.sha1(f"{url}|{height}".encode()).hexdigest() + ".png")
    if target.exists():
        return str(target)
    source = target.with_suffix(".src")
    try:
        # Fetch the image ourselves (FFmpeg can't always probe images served over https), capped at 10 MB.
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 DWDS"})
        with urllib.request.urlopen(request, timeout=15) as response:
            source.write_bytes(response.read(10 * 1024 * 1024))
        subprocess.run([str(BIN / "ffmpeg.exe"), "-y", "-loglevel", "error", "-i", str(source),
                        "-vf", f"scale=-2:{height}", "-frames:v", "1", str(target)],
                       capture_output=True, timeout=45, stdin=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    finally:
        source.unlink(missing_ok=True)
    return str(target) if target.exists() else None


def human_size(size):
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{size / 1e6:.0f} MB" if size >= 1e7 else f"{size / 1e6:.1f} MB"


def parse_ranges(text):
    """'1-3,7' -> {1, 2, 3, 7}; None for forms the picker can't show (open or negative ranges)."""
    if not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", text or ""):
        return None
    chosen = set()
    for part in text.split(","):
        a, _, b = part.partition("-")
        chosen.update(range(int(a), int(b or a) + 1))
    return chosen


def entries(url, cookies=""):
    """Lists a playlist's items as (title, [{index, title, duration}]), or None."""
    info = run_json(url, ["--yes-playlist"], cookies, 240)
    if info is None or info.get("_type") != "playlist":
        return None
    return info.get("title") or "Playlist", flatten(info.get("entries"))


def flatten(raw):
    items = []
    for i, entry in enumerate(raw or [], 1):
        if isinstance(entry, dict):
            thumbs = [t for t in entry.get("thumbnails") or [] if isinstance(t, dict) and t.get("url")]
            items.append({"index": i, "title": entry.get("title") or entry.get("url") or f"Item {i}",
                          "duration": entry.get("duration"), "url": entry.get("url") or entry.get("webpage_url"),
                          "by": entry.get("channel") or entry.get("uploader") or "",
                          "thumb": entry.get("thumbnail") or (thumbs[0]["url"] if thumbs else None)})
    return items


SEARCH_SOURCES = (("YouTube", "ytsearch"), ("SoundCloud", "scsearch"))


def search(query, source, count=20):
    """Search results as a list of items (url, title, by, duration, thumb), or None."""
    info = run_json(f"{source}{count}:{query}", [], "", 90)
    if info is None:
        return None
    items = flatten(info.get("entries"))
    for item in items:  # YouTube flat results give bare ids for some entries
        if item["url"] and not item["url"].startswith("http") and source == "ytsearch":
            item["url"] = f"https://www.youtube.com/watch?v={item['url']}"
    return [item for item in items if item["url"]]


def clean_thumbs(days=30):
    """Deletes cached thumbnails older than `days`."""
    if not THUMBS.is_dir():
        return 0
    limit = time.time() - days * 86400
    removed = 0
    for f in THUMBS.iterdir():
        try:
            if f.stat().st_mtime < limit:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def length(duration):
    if not isinstance(duration, (int, float)) or duration <= 0:
        return ""
    minutes, seconds = divmod(int(duration), 60)
    return f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}" if minutes >= 60 else f"{minutes}:{seconds:02d}"


def ranges(indices):
    """[1, 2, 3, 7, 9, 10] -> '1-3,7,9-10' for --playlist-items."""
    parts, ordered = [], sorted(set(indices))
    start = prev = None
    for i in ordered + [None]:
        if start is None:
            start = prev = i
        elif i is not None and i == prev + 1:
            prev = i
        else:
            parts.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = i
    return ",".join(parts)


def describe(info):
    if info is None:
        return "Preview unavailable. The download may still work."
    by = f" — {info['by']}" if info.get("by") and info["by"] not in info["title"] else ""
    if info["kind"] == "playlist":
        count = f" · {info['count']} items" if info.get("count") else ""
        return f"Playlist: {info['title']}{by}{count}"
    duration = length(info.get("duration"))
    size = f" · about {human_size(info['bytes'])}" if info.get("bytes") else ""
    return f"{info['title']}{by}{' · ' + duration if duration else ''}{size}"
