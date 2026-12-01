"""Match empty media to playlist items without altering yt-dlp's download archive."""
import json
import os
import shutil
import sqlite3
import subprocess
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from profiles import BIN, MEDIA

INDEX = ".dwds-media.sqlite3"
MEDIA_EXTENSIONS = MEDIA | {".aif", ".aiff", ".avi", ".m4v", ".mka", ".mpg", ".mpeg", ".ts", ".wma", ".wmv"}
OUTPUT = "after_move:%(.{id,extractor_key,filepath,webpage_url})j"
FLAT = "%(.{id,ie_key,extractor_key,playlist_index,filename,url})j"


def records(path):
    rows = []
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                rows.append(json.loads(line))
            except ValueError:
                if line.endswith("\n"):
                    raise
                # A stopped downloader can leave the final record incomplete.
    return rows


def source(row):
    return str(row.get("ie_key") or row.get("extractor_key") or "").lower(), str(row.get("id") or "")


def url_key(url):
    return "url", (url or "").split("#__youtubedl_smuggle=", 1)[0]


def remember(folder, rows, log):
    entries = []
    for row in rows:
        path = folder / row["filepath"]
        if path.is_relative_to(folder):
            entries.append((str(path.relative_to(folder)).casefold(), *source(row)))
    if entries:
        try:
            with closing(sqlite3.connect(folder / INDEX, timeout=15)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS media (path TEXT PRIMARY KEY, site TEXT, id TEXT)")
                db.executemany("INSERT OR REPLACE INTO media VALUES (?, ?, ?)", entries)
        except sqlite3.Error as exc:
            log(f"WARNING: Couldn't save file details for future repairs: {exc}")


def empty_files(folder, template):
    empty = {}
    for directory, dirs, files in folder.walk():
        if "/" in template or "\\" in template:
            dirs[:] = [d for d in dirs if not d.startswith(".dwds-repair-") and not (directory / d).is_junction()]
        else:
            dirs.clear()
        for name in files:
            path = directory / name
            if path.suffix.lower() not in MEDIA_EXTENSIONS or path.is_symlink():
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            if stat.st_size == 0 and path.is_file():
                empty[path] = stat
    return empty


def match_items(folder, empty, rows, log):
    """Prefer the recorded ID. For older files use the preset's rendered filename."""
    known = {}
    if (folder / INDEX).is_file():
        try:
            with closing(sqlite3.connect(folder / INDEX)) as db:
                for path in empty:
                    key = str(path.relative_to(folder)).casefold()
                    row = db.execute("SELECT site, id FROM media WHERE path = ?", (key,)).fetchone()
                    if row:
                        known[path] = row
        except sqlite3.Error as exc:
            log(f"WARNING: Couldn't read the saved file details: {exc}")
    by_stem = defaultdict(list)
    by_source = defaultdict(list)
    for row in rows:
        by_source[source(row)].append(row)
        if row.get("filename"):
            by_stem[(folder / row["filename"]).with_suffix("")].append(row)
    matches = {}
    for path in empty:
        candidates = by_source.get(known.get(path)) or by_stem[path.with_suffix("")]
        keys = {source(r) if r.get("id") else url_key(r.get("url")) for r in candidates}
        if len(keys) == 1:
            key = keys.pop()
            if key[1] and (path not in known or known[path] == key or key[0] == "url"):
                matches[path] = (known.get(path, key), candidates[0].get("playlist_index"))
    return matches


def install(staged, target, original, keep_staged=False):
    """Replace only the original empty regular file. Another run may have repaired it."""
    if staged.suffix.lower() != target.suffix.lower() or not staged.stat().st_size:
        return False
    if target.is_symlink() or target.resolve() != target:
        return False
    probe = subprocess.run([BIN / "ffprobe.exe", "-v", "error", "-show_entries", "stream=codec_type",
                            "-of", "csv=p=0", staged], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if probe.returncode or not {b"audio", b"video"}.intersection(probe.stdout.splitlines()):
        return False
    replacement = staged
    if keep_staged:
        replacement = staged.with_suffix(".dwds-copy")
        shutil.copyfile(staged, replacement)
    try:
        current = target.stat()
        if current.st_size or (current.st_ino, current.st_mtime_ns) != (original.st_ino, original.st_mtime_ns):
            return False
        os.replace(replacement, target)
        return True
    except FileNotFoundError:
        return False
    finally:
        if keep_staged:
            replacement.unlink(missing_ok=True)
