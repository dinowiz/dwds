"""Portable DWDS updates. The apply process runs from the backup, outside the live runtime."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

STORE = ".dwds-updates"
FILES = {"DWDS.exe", "studio.pyw", "icon.ico", "logo.png", "README.md", "LICENSE", "runtime"}
MODULES = {"album_grid", "app_update", "deezer_account", "deezer_tab", "dragdrop", "integration",
           "lookup", "media_repair", "notify", "preview", "procutil", "profiles", "queue_tab",
           "run_log", "runner", "sidebar", "sync", "theme", "tray", "updates"}
REQUIRED = {"DWDS.exe", "studio.pyw", "updates.py", "app_update.py", "runtime/pythonw.exe",
            "runtime/python.exe", "profiles.py", "deezer_tab.py", "theme.py"}
TOKEN = "DWDS_UPDATE_ID"


def program_name(name):
    return name in FILES or bool(re.fullmatch(r"[a-z][a-z0-9_]*\.py", name) and not name.startswith("test_"))


def unpack(archive, target):
    """Only allow the portable Windows layout. Never extract user data or tool folders."""
    with zipfile.ZipFile(archive) as bundle:
        seen = set()
        total = 0
        for item in bundle.infolist():
            parts = item.filename.split("/")
            if item.is_dir():
                continue
            total += item.file_size
            if (total > 256 * 1024**2 or len(seen) >= 15000 or len(parts) < 2 or parts[0] != "DWDS"
                    or not program_name(parts[1]) or (len(parts) > 2) != (parts[1] == "runtime")
                    or any(not part or part.endswith((" ", ".")) or "\\" in part or ":" in part
                           or re.match(r"(?i)^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", part) for part in parts)
                    or item.filename.casefold() in seen):
                raise ValueError("Invalid Windows release layout.")
            seen.add(item.filename.casefold())
            path = target.joinpath(*parts[1:])
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)


def validate(folder, version):
    if not all((folder / name).is_file() for name in REQUIRED):
        raise ValueError("Incomplete DWDS application.")
    code = (folder / "updates.py").read_text(encoding="utf-8")
    if not re.search(r'^DWDS_VERSION = "' + re.escape(version) + r'"$', code, re.M):
        raise ValueError("Unexpected application version.")


def fingerprint(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Unexpected link in application files.")
        if path.is_file():
            digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def last_backup(root, current):
    from updates import stable_tag
    try:
        info = json.loads((root / STORE / "last.json").read_text(encoding="utf-8"))
        if (isinstance(info, dict) and info.get("installed") == current and stable_tag(info.get("previous"))
                and re.fullmatch("[0-9a-f]{32}", info["id"])
                and (root / STORE / info["id"] / "previous" / "studio.pyw").is_file()):
            return info
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def copy_program(source, target, names):
    target.mkdir()
    for name in sorted(names):
        path = source / name
        if not program_name(name) or path.is_symlink() or path.is_junction():
            raise ValueError("Invalid application file.")
        if name == "runtime":
            shutil.copytree(path, target / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(path, target / name)


def prepare(root, rollback, progress):
    from updates import DWDS_VERSION, download_dwds

    store = root / STORE
    store.mkdir(exist_ok=True)
    if store.is_symlink() or store.is_junction():
        raise ValueError("Invalid backup location.")
    work = store / uuid.uuid4().hex
    work.mkdir()
    try:
        incoming = work / "incoming"
        existing = last_backup(root, DWDS_VERSION)
        if rollback:
            if not existing:
                raise ValueError("No previous installation.")
            version = existing["previous"]
            source = store / existing["id"] / "previous"
            progress("Checking backup…")
            if fingerprint(source) != existing["digest"]:
                raise ValueError("Backup has changed.")
            copy_program(source, incoming, {p.name for p in source.iterdir()})
            if fingerprint(incoming) != existing["digest"]:
                raise ValueError("Backup copy failed.")
        else:
            archive, version = download_dwds(work, progress)
            progress("Verifying update…")
            unpack(archive, incoming)
            archive.unlink()
        validate(incoming, version)
        validate(root, DWDS_VERSION)
        progress("Backing up DWDS…")
        names = {p.name for p in incoming.iterdir()}
        if rollback and existing:
            names.update(existing["added"])
        elif any((root / n).exists() and n not in FILES and Path(n).stem not in MODULES for n in names):
            raise ValueError("Update conflicts with a local file.")
        names.update(f"{mod}.py" for mod in MODULES if (root / f"{mod}.py").is_file())
        previous = work / "previous"
        if not all(program_name(n) for n in names):
            raise ValueError("Invalid application files.")
        original = {name for name in names if (root / name).exists()}
        copy_program(root, previous, original)
        validate(previous, DWDS_VERSION)
        record = dict(id=work.name, previous=DWDS_VERSION, installed=version,
                      added=sorted(names - original), digest=fingerprint(previous), package=fingerprint(incoming))
        (work / "record.json").write_text(json.dumps(record), encoding="utf-8")
        return work
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def start_helper(work):
    backup = work / "previous"
    return subprocess.Popen([backup / "runtime/pythonw.exe", "-B", backup / "app_update.py", str(os.getpid())],
                            cwd=backup)


def start_app(root, token=None):
    env = os.environ.copy()
    if token:
        env[TOKEN] = token
    return subprocess.Popen([root / "runtime/pythonw.exe", "-B", root / "studio.pyw"], cwd=root, env=env)


def confirm_start(root, token, version):
    if token and re.fullmatch("[0-9a-f]{32}", token):
        work = root / STORE / token
        record = json.loads((work / "record.json").read_text(encoding="utf-8"))
        if record["installed"] != version:
            raise ValueError("Unexpected startup version.")
        (work / "ready").touch(exist_ok=False)


def launch_and_wait(root, work):
    child = start_app(root, work.name)
    deadline = time.monotonic() + 60
    while child.poll() is None:
        if (work / "ready").exists():
            return
        if time.monotonic() >= deadline:
            child.terminate()
            child.wait(timeout=10)
            break
        time.sleep(0.2)
    raise RuntimeError("Updated application failed to start.")


def apply_update(root, work):
    """Move originals aside on the same volume. Undo only changes this run made."""
    incoming, previous, original = work / "incoming", work / "previous", work / "original"
    record = json.loads((work / "record.json").read_text(encoding="utf-8"))
    pointer = work.parent / "last.json"
    names = sorted({p.name for folder in (previous, incoming) for p in folder.iterdir()})
    if (not all(program_name(name) for name in names) or fingerprint(previous) != record["digest"]
            or fingerprint(incoming) != record["package"]):
        raise ValueError("Backup verification failed.")
    validate(incoming, record["installed"])
    original.mkdir()
    saved, installed = [], []
    try:
        for name in names:
            if (previous / name).exists():
                (root / name).rename(original / name)
                saved.append(name)
            if (incoming / name).exists():
                (incoming / name).rename(root / name)
                installed.append(name)
        if pointer.exists():
            pointer.rename(work / "prior.json")
        shutil.copy2(work / "record.json", work / "pending.json")
        (work / "pending.json").replace(pointer)
        launch_and_wait(root, work)
    except Exception:
        for name in reversed(installed):
            (root / name).rename(incoming / name)
        for name in reversed(saved):
            (original / name).rename(root / name)
        if (work / "prior.json").exists():
            (work / "prior.json").replace(pointer)
        elif pointer.exists() and json.loads(pointer.read_text(encoding="utf-8")).get("id") == work.name:
            pointer.unlink()
        raise
    shutil.rmtree(original, ignore_errors=True)


def wait_for_exit(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        return kernel.GetLastError() == 87  # already exited
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 60000) == 0
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def main():
    work = Path(__file__).resolve().parent.parent
    if work.parent.name != STORE or not re.fullmatch("[0-9a-f]{32}", work.name):
        return 1
    root = work.parent.parent
    if not wait_for_exit(int(sys.argv[1])):
        return 1
    # Hold the normal application mutex until the new window takes over.
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\DWDS")
    if not mutex or kernel.GetLastError() == 183:
        return 1
    try:
        apply_update(root, work)
    except Exception as exc:
        kernel.CloseHandle(ctypes.c_void_p(mutex))
        try:
            (work / "failure.txt").write_text(str(exc), encoding="utf-8")
        except OSError:
            pass
        message = f"DWDS could not finish the update. Your backup is in:\n{work / 'previous'}"
        try:
            start_app(root)
        except OSError:
            pass
        ctypes.windll.user32.MessageBoxW(None, message, "DWDS update", 0x10)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
