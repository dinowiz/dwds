"""Unattended "sync every preset" run, used by the nightly Task Scheduler entry."""
import re
import subprocess
from dataclasses import replace
from datetime import datetime

from notify import notify
from profiles import LOGS, ROOT, SHORT_NAME, load, load_settings, save_recent, save_status
from run_log import RunLog
import runner

TASK = "DWDS nightly sync"
LAUNCHER = ROOT / "DWDS.exe"


def nightly(profiles, today=None):
    """The presets tonight's sync should run, with Fast sync turned off on Sundays (weekly full check)."""
    sunday = (today or datetime.now()).weekday() == 6
    chosen = []
    for profile in profiles:
        if profile.schedule == "off" or (profile.schedule == "weekly" and not sunday):
            continue
        chosen.append(replace(profile, fast_sync=False) if sunday else profile)
    return chosen, sunday


def sync_all():
    log = RunLog(LOGS)
    log.start("sync")
    results = []
    settings = load_settings()
    extra = runner.global_args(settings)
    try:
        profiles, full = nightly(load().values())
        log.record("Nightly sync" + (" (weekly full check)" if full else ""))
        for profile in profiles:
            try:
                result = runner.run_with_retry(profile, log.record, extra=extra, retry=settings.get("retry", True))
            except Exception as exc:
                log.record(f"ERROR: {exc}")
                result = runner.Result(profile.name, errors=[str(exc)])
            log.record(f"{result.name} • {result.summary()}")
            for hint in result.hints:
                log.record(hint)
            results.append(result)
            try:
                save_status(profile.name, result, datetime.now().isoformat(timespec="seconds"))
            except OSError:
                pass
        failed = [r.name for r in results if not r.ok]
        new = sum(len(r.new) for r in results)
        text = f"{new} new files from {len(results)} presets."
        if failed:
            text += f" {len(failed)} had errors: " + ", ".join(failed)
        log.record(text)
        save_recent([f for r in results for f in r.new], datetime.now().isoformat(timespec="seconds"))
    finally:
        log.close()
    # Clicking the notification opens the folder when all the new files landed in one place.
    folders = {r.folder for r in results if r.new}
    notify(f"{SHORT_NAME} sync finished", text, folders.pop() if len(folders) == 1 else None)
    return 1 if failed else 0


def schtasks(*args):
    return subprocess.run(["schtasks.exe", *args], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def decode(raw):
    return raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("mbcs", errors="replace")


def schedule(at):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
        raise ValueError("Enter the time as HH:MM, for example 03:00.")
    if not LAUNCHER.exists():
        raise ValueError("DWDS.exe is missing from the app folder.")
    run = schtasks("/Create", "/F", "/SC", "DAILY", "/ST", at, "/TN", TASK, "/TR", f'"{LAUNCHER}" --sync-all')
    if run.returncode:
        raise OSError(decode(run.stderr or run.stdout).strip())


def unschedule():
    run = schtasks("/Delete", "/F", "/TN", TASK)
    if run.returncode and status() is not None:
        raise OSError(decode(run.stderr or run.stdout).strip())


def status():
    """None when no task exists, otherwise (start time HH:MM, whether it points at this folder)."""
    run = schtasks("/Query", "/TN", TASK, "/XML")
    if run.returncode:
        return None
    xml = decode(run.stdout)
    start = re.search(r"<StartBoundary>[^<]*T(\d\d:\d\d)", xml)
    command = re.search(r"<Command>([^<]*)</Command>", xml)
    here = bool(command) and command[1].strip('"').lower() == str(LAUNCHER).lower()
    return (start[1] if start else "?", here)
