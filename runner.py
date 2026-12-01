import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from profiles import write_m3u

PROGRESS = "@@p "
TEMPLATE = ("download:" + PROGRESS + "%(progress.downloaded_bytes)s "
            "%(progress.total_bytes,progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s")
ITEM = re.compile(r"\[download\] Downloading (?:item|video) (\d+) of (\d+)")
ARCHIVED = "has already been recorded in the archive"
EXISTS = re.compile(r"^\[download\] (.+) has already been downloaded$")  # file already in the folder
STOPPED_AT_EXISTING = 101  # yt-dlp exit code for --break-on-existing
HIDDEN = ("[info] Writing '%(filepath)s'", "[info] Encountered a video that is already in the archive",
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


def run(profile, log, progress=lambda **_: None, started=lambda proc: None, extra=()):
    """Runs one preset. log gets display lines, progress gets live status, started gets the process."""
    folder = profile.where()
    result = Result(profile.label, folder=str(folder))
    log(f"Preset: {profile.name}" if profile.name else f"Link: {profile.url}")
    log(f"Destination: {folder}")
    if folder.drive and not Path(folder.anchor).exists():
        raise OSError(f"Drive {folder.drive} isn't connected. Plug it in or choose another destination.")
    folder.mkdir(parents=True, exist_ok=True)
    handle, listing = tempfile.mkstemp(prefix="download-studio-", suffix=".txt")
    os.close(handle)
    try:
        cmd = profile.command(["--progress-template", TEMPLATE, "--print-to-file", "after_move:filepath", listing,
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
                    result.archived += 1
                    continue
                if match := EXISTS.match(line):
                    existing.add(Path(match[1]).name.casefold())
                    result.archived += 1
                    continue
                if line.startswith(HIDDEN):
                    continue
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
        text = Path(listing).read_text(encoding="utf-8", errors="replace")
        # Files that were already there still pass through after_move, so leave them out of "new".
        result.new = [line for line in text.splitlines()
                      if line.strip() and Path(line).name.casefold() not in existing]
    finally:
        os.unlink(listing)
    if profile.m3u and profile.name:
        try:
            if path := write_m3u(profile):
                log(f"Updated playlist file {path.name}")
        except OSError as exc:
            log(f"WARNING: Couldn't write the playlist file: {exc}")
    return result


def run_with_retry(profile, log, progress=lambda **_: None, started=lambda proc: None, extra=(),
                   retry=True, stopped=lambda: False):
    """run(), then one more attempt after a short wait if anything failed (network blips are common).
    The archive and existing files mean the second attempt only fetches what's still missing."""
    first = run(profile, log, progress, started, extra)
    if not retry or first.ok or stopped():
        return first
    log(f"Some items failed. Trying again in {RETRY_WAIT} seconds…")
    for _ in range(RETRY_WAIT * 10):
        if stopped():
            return first
        time.sleep(0.1)
    # Fast sync would stop at the first track the first attempt just saved, before reaching the
    # failed ones, so the retry goes through the whole list (the archive keeps that quick).
    second = run(replace(profile, fast_sync=False), log, progress, started, extra)
    second.new = first.new + [f for f in second.new if f not in first.new]
    second.archived = max(0, second.archived - len(first.new))
    second.hints = list(dict.fromkeys(first.hints + second.hints))
    second.unavailable = max(first.unavailable, second.unavailable)
    return second
