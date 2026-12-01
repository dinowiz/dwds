import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from profiles import BIN

# ffplay is a media player, not needed for downloading, so the portable folder leaves it out.
TOOLS = ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe")
DENO = "deno.exe"  # optional: JavaScript runtime yt-dlp uses for YouTube


def version(path):
    flag = "--version" if path.name in (TOOLS[0], DENO) else "-version"
    run = subprocess.run([str(path), flag], capture_output=True, encoding="utf-8",
                         errors="replace", timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return run.stdout.splitlines()[0].split(" Copyright")[0]


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "DownloadStudio/2"}), timeout=60)


def release(repo):
    with fetch(f"https://api.github.com/repos/{repo}/releases/latest") as response:
        return json.load(response)


def newer(latest, installed):
    """True when the yt-dlp release tag is newer than the installed version (both like 2026.11.23)."""
    def key(text):
        return tuple(int(part) for part in re.findall(r"\d+", text))
    return bool(key(latest)) and key(latest) > key(installed)


def latest_ytdlp():
    return release("yt-dlp/yt-dlp")["tag_name"]


def latest_deno():
    return release("denoland/deno")["tag_name"]  # like "v2.9.8"


def asset(repo, filename, folder, log):
    assets = release(repo)["assets"]
    item = next((a for a in assets if a["name"] == filename), None)
    if not item or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", item.get("digest") or ""):
        raise ValueError(f"No verified release is available for {filename}.")
    target = folder / filename
    digest = hashlib.sha256()
    downloaded = 0
    last = -1
    with fetch(item["browser_download_url"]) as response, target.open("wb") as out:
        while chunk := response.read(1024 * 1024):
            out.write(chunk)
            digest.update(chunk)
            downloaded += len(chunk)
            step = 10 * (10 * downloaded // item["size"])
            if step != last:
                log(f"{filename}   {step}%")
                last = step
    if downloaded != item["size"] or "sha256:" + digest.hexdigest() != item["digest"].lower():
        raise ValueError(f"Integrity check failed for {filename}. Please retry.")
    return target


def deezer_tool(log, root=BIN):
    name = "d-fi.exe"
    tool = root / name
    if tool.is_file():
        return tool
    repo = "d-fi/releases"
    log("Installing the Deezer downloader…")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".deezer-", dir=root) as temp:
        stage = Path(temp)
        archive = asset(repo, "d-fi-win.zip", stage, log)
        try:
            with zipfile.ZipFile(archive) as bundle:
                entries = [p for p in bundle.namelist() if Path(p).name.lower() == name]
                if len(entries) != 1:
                    raise ValueError("The downloader is missing from the release.")
                with bundle.open(entries[0]) as src, (stage / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
        except zipfile.BadZipFile as exc:
            raise ValueError("The downloader archive could not be read.") from exc
        os.replace(stage / name, tool)
    return tool


def install(stage, names, root):
    backup = Path(tempfile.mkdtemp(prefix=".studio-backup-", dir=root))
    replaced = []
    try:
        for name in names:
            current = root / name
            if current.exists():
                shutil.copy2(current, backup / name)
            os.replace(stage / name, current)
            replaced.append(name)
    except Exception:
        for name in reversed(replaced):
            if (backup / name).exists():
                os.replace(backup / name, root / name)
            else:
                (root / name).unlink()
        raise
    else:
        shutil.rmtree(backup)


def update(names, log, root=BIN):
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-update-", dir=root) as temp:
        stage = Path(temp)
        if TOOLS[0] in names:
            asset("yt-dlp/yt-dlp", TOOLS[0], stage, log)
        if TOOLS[1] in names:
            archive = asset("BtbN/FFmpeg-Builds", "ffmpeg-master-latest-win64-gpl.zip", stage, log)
            with zipfile.ZipFile(archive) as bundle:
                for name in TOOLS[1:]:
                    entries = [p for p in bundle.namelist() if p.endswith("/bin/" + name)]
                    if len(entries) != 1:
                        raise ValueError(f"The release is missing a unique copy of {name}.")
                    with bundle.open(entries[0]) as src, (stage / name).open("wb") as dst:
                        shutil.copyfileobj(src, dst)
        if DENO in names:
            archive = asset("denoland/deno", "deno-x86_64-pc-windows-msvc.zip", stage, log)
            with zipfile.ZipFile(archive) as bundle, bundle.open(DENO) as src, (stage / DENO).open("wb") as dst:
                shutil.copyfileobj(src, dst)
        for name in names:
            log(f"Verified {name}   {version(stage / name)}")
        install(stage, names, root)
        log("Installation complete.")
