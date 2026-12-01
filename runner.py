import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

import media_repair
from procutil import kill_tree
from profiles import ROOT, is_youtube_url, write_m3u

PROGRESS = "@@p "
TEMPLATE = ("download:" + PROGRESS + "%(progress.downloaded_bytes)s "
            "%(progress.total_bytes,progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s")
ITEM = re.compile(r"\[download\] Downloading (?:item|video) (\d+) of (\d+)")
ARCHIVED = "has already been recorded in the archive"
EXISTS = re.compile(r"^\[download\] (.+) has already been downloaded$")  # file already in the folder
STOPPED_AT_EXISTING = 101  # yt-dlp exit code for --break-on-existing
HIDDEN = ("[info] Writing '%(.{id,", "[info] Encountered a video that is already in the archive",
          "Aborting remaining downloads",
          # Tag clean-up steps that simply didn't apply to this title.
          "[MetadataParser] Did not find", "[MetadataParser] Could not interpret")
HINTS = (
    ("Sign in to confirm", "This site wants a signed-in session. Choose your browser under Browser cookies, then try again."),
    ("cookie database", "Couldn't read that browser's cookies. Close the browser or pick another one (Firefox works best)."),
    ("Failed to decrypt", "Couldn't read that browser's cookies. Close the browser or pick another one (Firefox works best)."),
    ("HTTP Error 403", "The site refused the download. Updating yt-dlp on the Tools tab usually fixes this."),
    ("Unable to extract", "The site has changed. Updating yt-dlp on the Tools tab usually fixes this."),
    ("No supported JavaScript runtime", "YouTube may offer fewer formats. Choose Install or update Deno on the Tools tab."),
    ("nsig extraction failed", "The site has changed. Updating yt-dlp on the Tools tab usually fixes this."),
)
# Items the site has taken down for good: retrying can't help, so they're counted, not treated as failures.
GONE = ("Video unavailable", "Private video", "This video has been removed", "account associated with this video has been terminated",
        "removed for violating", "copyright claim", "copyright removal", "is not available in your country", "DRM protected")
RETRY_WAIT = 15  # seconds before retrying a run that had failures
YOUTUBE_LIMIT_STAMP = ROOT / "youtube-rate-limit.stamp"
YOUTUBE_COOLDOWN = 3600
_youtube_retry_after = 0.0  # Also respect the cooldown if the app folder can't be written.


def youtube_retry_after():
    try:
        return max(_youtube_retry_after, YOUTUBE_LIMIT_STAMP.stat().st_mtime + YOUTUBE_COOLDOWN)
    except OSError:
        return _youtube_retry_after


def start_youtube_cooldown(log):
    global _youtube_retry_after
    _youtube_retry_after = time.time() + YOUTUBE_COOLDOWN
    try:
        YOUTUBE_LIMIT_STAMP.touch()
    except OSError as exc:
        log(f"WARNING: Couldn't save the YouTube cooldown for the next app launch: {exc}")
    return _youtube_retry_after


def report_youtube_limit(result, retry_after, log):
    result.rate_limited = True
    when = time.strftime("%H:%M:%S", time.localtime(retry_after))
    hint = f"YouTube has limited downloads. Try again after {when}."
    result.errors.append(hint)
    log(f"ERROR: {hint}")


@dataclass
class Result:
    name: str
    new: list = field(default_factory=list)
    archived: int = 0
    errors: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    code: int = 0
    stopped: bool = False
    folder: str = ""
    unavailable: int = 0
    rate_limited: bool = False
    repaired_ids: set = field(default_factory=set)

    @property
    def ok(self):
        return not self.errors and self.code == 0 and not self.stopped

    def summary(self):
        parts = [f"{len(self.new)} new", f"{self.archived} already downloaded"]
        if self.unavailable:
            parts.append(f"{self.unavailable} no longer available")
        if self.errors or self.code:
            parts.append(f"{len(self.errors) or 1} failed")
        return ", ".join(parts)


def number(text):
    try:
        return float(text)
    except ValueError:
        return None


def global_args(settings):
    """yt-dlp options from Settings › Downloads that apply to every run."""
    args = []
    limit = str(settings.get("speed_limit") or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?[KMG]?", limit, re.I):
        args += ["--limit-rate", limit]
    if settings.get("fragments", True):
        args += ["--concurrent-fragments", "4"]
    if settings.get("overwrite"):
        args += ["--force-overwrites"]  # replace files that already exist instead of skipping them
    return args


def _download(profile, log, progress, started, extra, outputs=None, repaired_ids=(), repaired_paths=()):
    """Runs one preset. log gets display lines, progress gets live status, started gets the process."""
    folder = profile.where()
    result = Result(profile.label, folder=str(folder))
    log(f"Preset: {profile.name}" if profile.name else f"Link: {profile.url}")
    log(f"Destination: {folder}")
    youtube = is_youtube_url(profile.url)
    if youtube and (retry_after := youtube_retry_after()) > time.time():
        report_youtube_limit(result, retry_after, log)
        return result
    if folder.drive and not Path(folder.anchor).exists():
        raise OSError(f"Drive {folder.drive} isn't connected. Plug it in or choose another destination.")
    folder.mkdir(parents=True, exist_ok=True)
    handle, listing = tempfile.mkstemp(prefix="download-studio-", suffix=".txt")
    os.close(handle)
    try:
        cmd = profile.command(["--progress-template", TEMPLATE, "--print-to-file", media_repair.OUTPUT, listing,
                               *extra])
        item = count = None
        existing = set()
        warned = set()
        with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            started(proc)
            for line in proc.stdout:
                line = line.rstrip()
                if line.startswith(PROGRESS):
                    done, total, speed, eta = (line[len(PROGRESS):].split() + ["NA"] * 4)[:4]
                    done, total = number(done), number(total)
                    progress(item=item, count=count, fraction=done / total if done is not None and total else None,
                             speed=number(speed), eta=number(eta))
                    continue
                if match := ITEM.search(line):
                    item, count = int(match[1]), int(match[2])
                    progress(item=item, count=count, fraction=None, speed=None, eta=None)
                if ARCHIVED in line:
                    if line.removeprefix("[download] ").partition(":")[0] not in repaired_ids:
                        result.archived += 1
                    continue
                if match := EXISTS.match(line):
                    existing.add(Path(match[1]).name.casefold())
                    if folder / match[1] not in repaired_paths:
                        result.archived += 1
                    continue
                if line.startswith(HIDDEN):
                    continue
                if (line.startswith(("WARNING:", "ERROR:", "[download] Got error:")) and
                        ("rate-limited by youtube" in line.lower() or
                         (youtube and "HTTP Error 429" in line and "sponsorblock" not in line.lower()))):
                    log(line)
                    kill_tree(proc)
                    report_youtube_limit(result, start_youtube_cooldown(log), log)
                    break
                if line.startswith("WARNING:"):
                    key = re.sub(r"\[(\w+)\] [\w-]+: ", r"[\g<1>] ", line)  # same warning for each item
                    if key in warned:
                        continue
                    warned.add(key)
                if line.startswith("ERROR:"):
                    if any(g in line for g in GONE):
                        result.unavailable += 1
                        log(line.replace("ERROR:", "Skipped:", 1))
                        continue
                    result.errors.append(line)
                for needle, hint in HINTS:
                    if needle in line and hint not in result.hints:
                        result.hints.append(hint)
                log(line)
            result.code = proc.wait()
        if result.code == STOPPED_AT_EXISTING and profile.fast_sync:
            result.code = 0
        if result.code == 1 and not result.errors and result.unavailable:
            result.code = 0  # yt-dlp exits 1 when anything was skipped; nothing actually failed
        rows = [row for row in media_repair.records(listing) if row.get("filepath")]
        if outputs is not None:
            outputs.extend(rows)
        else:
            media_repair.remember(folder, rows, log)
        # Files that were already there still pass through after_move, so leave them out of "new".
        for row in rows:
            path = folder / row["filepath"]
            if not path.is_file() or not path.stat().st_size:
                message = f"Empty or missing output: {path}"
                result.errors.append(message)
                log(f"ERROR: {message}")
            elif path.name.casefold() not in existing:
                result.new.append(str(path))
    finally:
        os.unlink(listing)
    if profile.m3u and profile.name:
        try:
            if path := write_m3u(profile):
                log(f"Updated playlist file {path.name}")
        except OSError as exc:
            log(f"WARNING: Couldn't write the playlist file: {exc}")
    return result


def repair_empty(profile, empty, log, progress, started, extra, stopped):
    folder = profile.where().resolve()
    probe = replace(profile, archive="", fast_sync=False, m3u=False)
    log(f"Checking {len(empty)} empty media file(s) against this download.")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".dwds-repair-") as tmp:
        stage = Path(tmp)
        listing = stage / "items.jsonl"
        listing.touch()
        shared = [*extra, "--no-download-archive", "--no-break-on-existing"]
        checked = _download(probe, log, progress, started, [
            *shared, "--flat-playlist", "--simulate", "--print-to-file", media_repair.FLAT,
            str(listing).replace("%", "%%")], outputs=[])
        if checked.rate_limited or stopped():
            return checked
        rows = media_repair.records(listing)
        matches = media_repair.match_items(folder, empty, rows, log)
        if not matches:
            log("No empty files matched an item in this download.")
            return checked
        indices = {int(i) for _, i in matches.values() if i is not None}
        if indices:
            shared += ["--playlist-items", ",".join(map(str, sorted(indices)))]
        elif len(rows) > 1:
            checked.errors.append("Couldn't determine the playlist positions of the empty files.")
            log(f"ERROR: {checked.errors[-1]}")
            return checked
        # Keep the original playlist context (tags and selected items), but write only to staging.
        template = str(stage).replace("%", "%%") + "/%(extractor_key)s-%(id)s.%(ext)s"
        staged = replace(probe, folder=tmp, template=template)
        outputs = []
        repaired = _download(staged, log, progress, started, [*shared, "--no-abort-on-error"], outputs)
        repaired.new.clear()
        files = {}
        for row in outputs:
            files[media_repair.source(row)] = row
            if row.get("webpage_url"):
                files[media_repair.url_key(row["webpage_url"])] = row
        uses = Counter(files[key]["filepath"] for key, _ in matches.values() if key in files)
        index_rows = []
        for path, (key, _) in matches.items():
            row = files.get(key)
            candidate = stage / row["filepath"] if row else None
            if row:
                uses[row["filepath"]] -= 1
            try:
                installed = (candidate and candidate.is_file() and candidate.resolve().parent == stage
                             and media_repair.install(candidate, path, empty[path],
                                                      keep_staged=uses[row["filepath"]] > 0))
            except OSError as exc:
                message = f"Couldn't repair {path}: {exc}"
                repaired.errors.append(message)
                log(f"ERROR: {message}")
                continue
            if installed:
                log(f"Repaired empty file: {path}")
                repaired.new.append(str(path))
                index_rows.append({**row, "filepath": str(path)})
            elif path.is_file() and not path.stat().st_size:
                message = f"Still empty: {path}"
                repaired.errors.append(message)
                log(f"ERROR: {message}")
        media_repair.remember(folder, index_rows, log)
        repaired.repaired_ids = {row["id"] for row in index_rows}
        return repaired


def run(profile, log, progress=lambda **_: None, started=lambda proc: None, extra=(), stopped=lambda: False):
    folder = profile.where()
    empty = media_repair.empty_files(folder.resolve(), profile.template) if folder.is_dir() else {}
    if not empty:
        return _download(profile, log, progress, started, extra)
    repair = repair_empty(profile, empty, log, progress, started, extra, stopped)
    if repair.rate_limited or stopped():
        return repair
    result = _download(profile, log, progress, started, extra, repaired_ids=repair.repaired_ids,
                       repaired_paths={Path(p) for p in repair.new})
    result.new = list(dict.fromkeys(repair.new + result.new))
    result.errors = list(dict.fromkeys(repair.errors + result.errors))
    result.hints = list(dict.fromkeys(repair.hints + result.hints))
    result.code = result.code or repair.code
    return result


def run_with_retry(profile, log, progress=lambda **_: None, started=lambda proc: None, extra=(),
                   retry=True, stopped=lambda: False):
    """run(), then one more attempt after a short wait if anything failed (network blips are common).
    The archive and existing files mean the second attempt only fetches what's still missing."""
    first = run(profile, log, progress, started, extra, stopped)
    if not retry or first.ok or first.rate_limited or stopped():
        return first
    log(f"Some items failed. Trying again in {RETRY_WAIT} seconds…")
    for _ in range(RETRY_WAIT * 10):
        if stopped():
            return first
        time.sleep(0.1)
    # Fast sync would stop at the first track the first attempt just saved, before reaching the
    # failed ones, so the retry goes through the whole list (the archive keeps that quick).
    second = run(replace(profile, fast_sync=False), log, progress, started, extra, stopped)
    second.new = first.new + [f for f in second.new if f not in first.new]
    second.archived = max(0, second.archived - len(first.new))
    second.hints = list(dict.fromkeys(first.hints + second.hints))
    second.unavailable = max(first.unavailable, second.unavailable)
    return second
