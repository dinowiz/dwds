import ctypes
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
import zipfile
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from dataclasses import asdict, replace
from tkinter import colorchooser, filedialog, font as tkfont, messagebox, simpledialog, ttk

import app_update
import dragdrop
import integration
import lookup
import procutil
import runner
import sidebar
import sync
import theme
import tray
from deezer_tab import DeezerTab
from notify import notify
from profiles import (APP_NAME, BIN, BROWSERS, DATA_FILES, DEFAULT, LOGS, QUICK_ARCHIVE, ROOT, SCHEDULES, SHORT_NAME,
                      Profile, is_url, is_youtube_url, load, load_history, load_recent, load_settings, load_status,
                      portable, read_json, resolve,
                      save_history, save, save_recent, save_settings, save_status, tokens, write_json)
from queue_tab import QueueTab, ago
from run_log import RunLog
from updates import (DENO, DWDS_REPO, DWDS_VERSION, TOOLS, check_delay, latest_deno, latest_dwds,
                     latest_ytdlp, newer, stable_tag, update, version)

FORMATS = ("Custom options", "MP3 • 320 kbps", "MP3 • 160 kbps", "MP3 • V0 (best VBR)",
           "Original audio (no re-encode)", "Best video + audio")
MP3 = ["--format", "bestaudio", "--extract-audio", "--audio-format", "mp3", "--audio-quality"]
FORMAT_ARGS = {1: MP3 + ["320K"], 2: MP3 + ["160K"], 3: MP3 + ["0"],
               4: ["--format", "bestaudio", "--extract-audio", "--audio-format", "best"],
               5: ["--format", "bv*+ba/b"]}
VALUE_FLAGS = {"--format": "--format", "-f": "--format", "--audio-format": "--audio-format",
               "--audio-quality": "--audio-quality"}
BROWSER_NAMES = ("None", "Firefox", "Chrome", "Edge", "Brave", "Opera", "Vivaldi")
AUDIO_TAGS = ["--embed-thumbnail", "--add-metadata"]


def mp4_video(limit=None):
    cap = f"[height<={limit}]" if limit else ""
    return ["--format", f"bv*{cap}[ext=mp4]+ba[ext=m4a]/b{cap}[ext=mp4]/bv*{cap}+ba/b{cap}/b",
            "--merge-output-format", "mp4", "--embed-metadata"]


# One-off downloads: a short list of common choices instead of raw yt-dlp options.
QUICK_FORMATS = (
    # (label, yt-dlp arguments, is audio, typical kbps for playlist size estimates)
    ("Audio • MP3 320 kbps", MP3 + ["320K"] + AUDIO_TAGS, True, 320),
    ("Audio • Original quality (no re-encode)", FORMAT_ARGS[4] + AUDIO_TAGS, True, 140),
    ("Video • Best quality (MP4)", mp4_video(), False, None),
    ("Video • Up to 1080p (MP4)", mp4_video(1080), False, None),
    ("Video • Up to 720p (MP4)", mp4_video(720), False, None),
)
# Header subtitle: a different one each launch; click it for another.
TAGLINES = ("your music, hoarded responsibly", "because the Wi-Fi won't follow you", "the internet, to go",
            "ctrl+c, ctrl+vibes", "saving songs from the cloud, one by one", "buffering is a choice",
            "now with 100% fewer browser tabs", "works on my machine (yours too)", "fetch. tag. repeat.",
            "playlists in, playlists out", "offline mode: activated", "it's not hoarding if it's tagged")
SCHEDULE_NAMES = ("Every night", "Sundays only", "Not included")
TEXT_SIZES = (("Normal", 100), ("Large", 115), ("Larger", 130))
SHORTCUTS = (("Ctrl+Enter", "Start the download on this page"), ("Ctrl+V", "Add copied links"),
             ("Ctrl+L", "Go to the Links box"), ("Ctrl+F", "Focus Deezer search or open Quick search"),
             ("Ctrl+P", "Pause or resume"), ("Ctrl+1 … 6", "Switch pages"))
TEXT_CLASSES = {"Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox"}
HINT_TEXTS = {hint for _, hint in runner.HINTS}
GOOD = ("Done •", "Queue finished", "Update complete", "Installation complete", "Saved preset", "Verified ")
BAD = ("Finished with errors", "Stopped", "Queue stopped", "Failed", "Skipped:")


def format_signature(args):
    signature, items = set(), iter(args)
    for arg in items:
        if arg in VALUE_FLAGS:
            signature.add((VALUE_FLAGS[arg], next(items, "")))
        elif arg in ("--extract-audio", "-x"):
            signature.add(("--extract-audio",))
    return signature


def human_speed(speed):
    return f"{speed / 1048576:.1f} MB/s" if speed >= 1048576 else f"{speed / 1024:.0f} KB/s"


def log_tag(line):
    if line.startswith("ERROR"):
        return "error"
    if line.startswith(("WARNING", *BAD)):
        return "warn"
    if line.startswith(GOOD):
        return "ok"
    if line in HINT_TEXTS or line.startswith("yt-dlp ") and "available" in line:
        return "hint"
    if line.startswith("[ExtractAudio] Destination:") or line.startswith("[Merger] Merging formats into"):
        return "file"
    if line.startswith(("[", "Deleting original")):
        return "dim"
    return None


def file_in(line):
    """The file a log line names, for lines tagged 'file'."""
    if "Destination: " in line:
        return line.split("Destination: ", 1)[1].strip()
    match = re.search(r'Merging formats into "(.+)"', line)
    return match[1] if match else None


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
              x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **kw)


class Studio:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.deezer_account_state = None
        self.profiles = load()
        self.run_log = RunLog(LOGS)
        self.events = queue.Queue()
        self.tasks = {}             # task id -> {"profile", "proc", "progress"}; profile is None for updates
        self.task_ids = 0
        self.paused = False
        self.pill_state = "idle"
        self.tray = None
        self.quitting = False
        self.batch_after = []       # queue items set aside while a tray or nightly sync runs
        self.folder_sizes = {}      # folder -> (bytes, files), None while counting
        self.thumb_paths = {}       # thumbnail url -> small png path, None while loading or failed
        self.thumb_jobs = queue.Queue()
        self.search = None
        self.log_paths = {}
        self.cancelled = False
        self.closing = False
        self.installed_ytdlp = None
        self.installed_deno = None
        self.latest_ytdlp = self.settings.get("latest_ytdlp")
        self.last_clip = None
        self.recent_window = None
        self.mini = None
        self.stops = []
        self.pauses = []
        self.previews = {}          # (url, whole playlist) -> lookup result, None while pending
        self.preview_jobs = queue.Queue()
        self.preview_after = None
        self.quick_meta = {}        # url -> format label, for the recent-links list
        self.drop_target = None
        self.picked = {}            # playlist url -> chosen item numbers
        self.playlists = {}         # (url, cookies) -> (title, entries), None while loading
        self.picker = None
        self.thumbs = {}            # png path -> PhotoImage (kept alive while shown)
        self.style = ttk.Style()
        self.p = theme.palette(self.settings.get("theme", "system"), self.accent())
        theme.style(root, self.style, self.p)
        root.title(APP_NAME)
        scale = self.text_scale_value() / 100
        if scale != 1:
            root.tk.call("tk", "scaling", float(root.tk.call("tk", "scaling")) * scale)
            theme.style(root, self.style, self.p)
        width = min(int(1190 * scale), root.winfo_screenwidth() - 40)  # room for the sidebar
        height = min(int(960 * scale), root.winfo_screenheight() - 80)
        root.geometry(f"{width}x{height}")
        root.minsize(min(960, width), min(720, height))
        try:
            root.iconbitmap(default=str(ROOT / "icon.ico"))
        except tk.TclError:
            pass
        families = set(tkfont.families(root))
        self.mono = ("Cascadia Mono" if "Cascadia Mono" in families else "Consolas", 10)
        self.build_header(root)
        body = ttk.Frame(root, padding=(22, 12, 22, 16), style="Bg.TFrame")
        body.pack(fill="both", expand=True)
        self.notebook = ttk.Notebook(body, style="Pages.TNotebook")
        self.quick_tab = ttk.Frame(self.notebook, padding=(20, 14))
        self.preset_tab = form = ttk.Frame(self.notebook, padding=(20, 18))
        self.tools = ttk.Frame(self.notebook, padding=(20, 18))
        prefs = ttk.Frame(self.notebook, padding=(20, 18))
        self.notebook.add(self.quick_tab, text="Quick download")
        self.notebook.add(form, text="Presets")
        self.batch = QueueTab(self.notebook, self.start_batch, self.cancel, self.sync_all, self.write)
        self.batch.refresh(self.profiles, load_status())
        self.batch.on_failing = self.open_failing
        self.notebook.add(self.batch, text="Queue")
        self.notebook.add(self.tools, text="Tools")
        self.notebook.add(prefs, text="Settings")
        self.deezer = DeezerTab(self.notebook, player_parent=body, settings=self.settings, store=self.store_settings,
                                log=self.write, finished=self.deezer_finished, on_account=self.deezer_account)
        self.notebook.insert(0, self.deezer, text="Deezer")  # first tab, open on start
        self.notebook.select(self.deezer)
        self.build_quick(self.quick_tab)
        self.build_form(form)
        self.build_tools(self.tools)
        self.build_settings(prefs)
        self.build_activity(body)
        self.sidebar = sidebar.Sidebar(body, self.notebook, (
            (self.deezer, "deezer", "Deezer"), (self.quick_tab, "quick", "Quick download"),
            (form, "presets", "Presets"), (self.batch, "queue", "Queue"), (self.tools, "tools", "Tools"),
            (prefs, "settings", "Settings")), footer="Ctrl+1 … 6 to switch pages",
            on_account=self.deezer.manage_account)
        if self.deezer_account_state:
            self.deezer_account(*self.deezer_account_state)
        self.sidebar.pack(side="left", fill="y", pady=(0, 12))
        # Packed after the activity area so a small window trims the page area, not the log.
        self.notebook.pack(side="top", fill="both", expand=True)
        if self.profiles:
            self.fill(next(iter(self.profiles.values())))
        else:
            self.new()
        self.apply_theme()
        self.enable_drop()
        self.enable_tray()
        self.bind_shortcuts()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<FocusIn>", self.on_focus, add="+")
        self.root.after(50, self.poll)
        threading.Thread(target=self.preview_worker, daemon=True).start()
        threading.Thread(target=self.thumb_worker, daemon=True).start()
        # Background checks start once the window is on screen so opening feels instant.
        self.root.after(400, self.start_checks)

    def start_checks(self):
        self.schedule_dwds_check()
        for task in (self.read_versions, self.read_schedule, self.check_for_update, lookup.clean_thumbs):
            threading.Thread(target=task, daemon=True).start()

    # Layout -----------------------------------------------------------------

    def build_header(self, root):
        self.header = tk.Frame(root, padx=22, pady=10)
        self.header.pack(fill="x")
        self.logo = tk.Canvas(self.header, width=44, height=44, highlightthickness=0, bd=0)
        self.logo.pack(side="left")
        names = tk.Frame(self.header)
        names.pack(side="left", padx=(14, 0))
        self.title_label = tk.Label(names, text=APP_NAME, font=("Segoe UI Semibold", 19))
        self.title_label.pack(anchor="w")
        self.short_label = tk.Label(names, text=SHORT_NAME + "  ·  " + random.choice(TAGLINES), font=("Segoe UI", 9),
                                    cursor="hand2")
        self.short_label.pack(anchor="w")
        self.short_label.bind("<Button-1>", lambda e: self.short_label.configure(
            text=SHORT_NAME + "  ·  " + random.choice([t for t in TAGLINES if t not in self.short_label.cget("text")])))
        self.mode_button = tk.Label(self.header, font=("Segoe UI Symbol", 15), padx=10, pady=2, cursor="hand2")
        self.mode_button.pack(side="right")
        self.mode_button.bind("<Button-1>", lambda e: self.toggle_dark())
        self.mode_button.bind("<Enter>", lambda e: self.mode_button.configure(bg=self.p["pill"]))
        self.mode_button.bind("<Leave>", lambda e: self.mode_button.configure(bg=self.p["header"]))
        self.mini_button = tk.Label(self.header, text="Mini", font=("Segoe UI Semibold", 9), padx=10, pady=5,
                                    cursor="hand2")
        self.mini_button.pack(side="right", padx=(0, 8))
        self.mini_button.bind("<Button-1>", lambda e: self.enter_mini())
        self.status = tk.StringVar(value="Ready")
        self.status_pill = tk.Label(self.header, textvariable=self.status, font=("Segoe UI Semibold", 9),
                                    padx=14, pady=5)
        self.status_pill.pack(side="right", padx=(0, 12))
        self.header_parts = [self.header, names]

    def build_form(self, form):
        form.columnconfigure(1, weight=1)
        self.fields = {}
        labels = ["Preset", "Media URL", "Destination", "Filename template", "Download archive"]
        for i, (key, label) in enumerate(zip(("name", "url", "folder", "template", "archive"), labels)):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w", padx=(0, 16))
            var = self.fields[key] = tk.StringVar()
            if key == "name":
                widget = self.presets = ttk.Combobox(form, textvariable=var, values=list(self.profiles))
                widget.bind("<<ComboboxSelected>>", lambda e: self.fill(self.profiles[self.fields["name"].get()]))
            else:
                widget = ttk.Entry(form, textvariable=var)
                if key == "url":
                    self.url_entry = widget
            widget.grid(row=i, column=1, sticky="ew", pady=4)
        preset_buttons = ttk.Frame(form)
        preset_buttons.grid(row=0, column=2, padx=(8, 0), sticky="w")
        ttk.Button(preset_buttons, text="New preset", command=self.new).pack(side="left")
        ttk.Button(preset_buttons, text="Delete", command=self.delete).pack(side="left", padx=(6, 0))
        ttk.Button(form, text="Choose items…", command=self.preset_picker).grid(row=1, column=2, padx=(8, 0), sticky="w")
        folder_buttons = ttk.Frame(form)
        folder_buttons.grid(row=2, column=2, padx=(8, 0), sticky="w")
        ttk.Button(folder_buttons, text="Browse…", command=self.browse).pack(side="left")
        ttk.Button(folder_buttons, text="Open", command=self.open_destination).pack(side="left", padx=(6, 0))
        ttk.Separator(form).grid(row=5, column=0, columnspan=3, sticky="ew", pady=12)
        ttk.Label(form, text="Format").grid(row=6, column=0, sticky="w")
        self.format = ttk.Combobox(form, state="readonly", values=FORMATS)
        self.format.grid(row=6, column=1, sticky="ew", pady=4)
        self.format.bind("<<ComboboxSelected>>", self.change_format)
        ttk.Label(form, text="Browser cookies").grid(row=7, column=0, sticky="w")
        cookie_row = ttk.Frame(form)
        cookie_row.grid(row=7, column=1, columnspan=2, sticky="ew", pady=4)
        self.cookies = ttk.Combobox(cookie_row, state="readonly", values=BROWSER_NAMES, width=14)
        self.cookies.pack(side="left")
        ttk.Label(cookie_row, text="For private or age-restricted media", style="Muted.TLabel").pack(side="left", padx=10)
        ttk.Label(form, text="Extras").grid(row=8, column=0, sticky="w")
        extras = ttk.Frame(form)
        extras.grid(row=8, column=1, columnspan=2, sticky="ew", pady=4)
        self.square_art = tk.BooleanVar()
        self.fast_sync = tk.BooleanVar()
        ttk.Checkbutton(extras, text="Square cover art", variable=self.square_art).pack(side="left")
        ttk.Checkbutton(extras, text="Fast sync", variable=self.fast_sync).pack(side="left", padx=(18, 0))
        ttk.Label(extras, text="Speed limit").pack(side="left", padx=(28, 6))
        self.preset_limit = tk.StringVar()
        ttk.Entry(extras, textvariable=self.preset_limit, width=8).pack(side="left")
        ttk.Label(extras, text="like 2M, empty uses Settings", style="Muted.TLabel").pack(side="left", padx=8)
        ttk.Label(form, text="Fast sync stops at the first track already downloaded. Use it for newest-first pages "
                             "like SoundCloud likes and tracks.", style="Muted.TLabel",
                  wraplength=620).grid(row=9, column=1, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Label(form, text="Tags and audio").grid(row=10, column=0, sticky="w")
        tags = ttk.Frame(form)
        tags.grid(row=10, column=1, columnspan=2, sticky="ew", pady=4)
        self.preset_flags = {}
        for key, text in (("clean_tags", "Clean up titles"), ("album_tag", "Album = playlist name"),
                          ("normalize", "Even out loudness (MP3)"), ("sponsorblock", "Skip non-music parts")):
            var = self.preset_flags[key] = tk.BooleanVar()
            ttk.Checkbutton(tags, text=text, variable=var).pack(side="left", padx=(0, 18))
        ttk.Label(form, text="Library").grid(row=11, column=0, sticky="w")
        library = ttk.Frame(form)
        library.grid(row=11, column=1, columnspan=2, sticky="ew", pady=4)
        var = self.preset_flags["m3u"] = tk.BooleanVar()
        ttk.Checkbutton(library, text="Keep a playlist file (.m3u8)", variable=var).pack(side="left")
        ttk.Label(library, text="Group").pack(side="left", padx=(22, 6))
        self.group = tk.StringVar()
        self.group_box = ttk.Combobox(library, textvariable=self.group, width=14)
        self.group_box.pack(side="left")
        ttk.Label(library, text="Nightly sync").pack(side="left", padx=(22, 6))
        self.schedule_box = ttk.Combobox(library, state="readonly", values=SCHEDULE_NAMES, width=13)
        self.schedule_box.current(0)
        self.schedule_box.pack(side="left")
        ttk.Label(form, text="yt-dlp options").grid(row=12, column=0, sticky="nw", pady=8)
        self.options = tk.Text(form, wrap="word", height=3, font=self.mono, padx=8, pady=6, undo=True)
        self.options.grid(row=12, column=1, columnspan=2, sticky="ew", pady=6)
        self.options.bind("<<Modified>>", self.sync_format)
        actions = ttk.Frame(form)
        actions.grid(row=13, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.start = ttk.Button(actions, text="▶  Start download", style="Accent.TButton", command=self.download)
        self.start.pack(side="left")
        self.save_button = ttk.Button(actions, text="Save preset", command=self.persist)
        self.save_button.pack(side="left", padx=6)
        ttk.Button(actions, text="Duplicate", command=self.duplicate).pack(side="left")
        self.repair_button = ttk.Button(actions, text="Repair missing files", command=self.repair)
        self.repair_button.pack(side="left", padx=6)
        ttk.Button(actions, text="Preview command", command=self.preview).pack(side="left")
        self.add_stop_pause(actions)
        self.preset_status = tk.StringVar()
        status_row = ttk.Frame(form)
        status_row.grid(row=14, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Label(status_row, textvariable=self.preset_status, style="Muted.TLabel").pack(side="left")
        self.fix_button = ttk.Button(status_row, text="Fix link…", command=self.fix_link)

    def add_stop_pause(self, parent):
        stop = ttk.Button(parent, text="■  Stop", state="disabled", command=self.cancel)
        stop.pack(side="right")
        pause = ttk.Button(parent, text="❚❚  Pause", state="disabled", command=self.toggle_pause)
        pause.pack(side="right", padx=6)
        self.stops.append(stop)
        self.pauses.append(pause)

    def build_quick(self, tab):
        tab.columnconfigure(1, weight=1)
        heading = ttk.Frame(tab)
        heading.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(heading, text="Download a link", style="Section.TLabel").pack(side="left")
        ttk.Label(heading, text="No preset needed. Paste or drag in one or more links, one per line.",
                  style="Muted.TLabel").pack(side="left", padx=(12, 0), pady=(3, 0))
        ttk.Label(tab, text="Links").grid(row=2, column=0, sticky="nw", padx=(0, 16), pady=6)
        self.quick_links = tk.Text(tab, wrap="none", height=4, font=self.mono, padx=8, pady=6, undo=True)
        self.quick_links.grid(row=2, column=1, sticky="ew", pady=4)
        self.quick_links.bind("<<Modified>>", self.links_changed)
        self.quick_preview = tk.StringVar()  # plain-text copy of the preview, handy for tests and logs
        self.preview_box = ttk.Frame(tab)
        self.preview_box.grid(row=3, column=1, columnspan=2, sticky="w", pady=(0, 6))
        side = ttk.Frame(tab)
        side.grid(row=2, column=2, sticky="nw", padx=(8, 0), pady=4)
        paste_row = ttk.Frame(side)
        paste_row.pack(anchor="w")
        ttk.Button(paste_row, text="Paste", command=self.paste_link).pack(side="left")
        ttk.Button(paste_row, text="Search…", command=self.open_search).pack(side="left", padx=(6, 0))
        self.clipboard = tk.BooleanVar(value=bool(self.settings.get("clipboard")))
        ttk.Checkbutton(side, text="Auto-paste copied links", variable=self.clipboard,
                        command=self.toggle_clipboard).pack(anchor="w", pady=(8, 0))
        self.pick_button = ttk.Button(side, text="Choose playlist items…", command=self.open_picker,
                                      state="disabled")
        self.pick_button.pack(anchor="w", pady=(8, 0))
        ttk.Label(tab, text="Save to").grid(row=4, column=0, sticky="w", padx=(0, 16))
        default = self.settings.get("quick_folder") or str(Path.home() / "Downloads")
        self.quick_folder = tk.StringVar(value=default)
        ttk.Entry(tab, textvariable=self.quick_folder).grid(row=4, column=1, sticky="ew", pady=4)
        folder_buttons = ttk.Frame(tab)
        folder_buttons.grid(row=4, column=2, padx=(8, 0), sticky="w")
        ttk.Button(folder_buttons, text="Browse…", command=lambda: self.browse(self.quick_folder)).pack(side="left")
        ttk.Button(folder_buttons, text="Open",
                   command=lambda: self.open_destination(self.quick_folder)).pack(side="left", padx=(6, 0))
        ttk.Label(tab, text="Format").grid(row=5, column=0, sticky="w", padx=(0, 16))
        self.quick_format = ttk.Combobox(tab, state="readonly", values=[f[0] for f in QUICK_FORMATS])
        self.quick_format.grid(row=5, column=1, sticky="ew", pady=4)
        choice = self.settings.get("quick_format", 0)
        self.quick_format.current(choice if isinstance(choice, int) and 0 <= choice < len(QUICK_FORMATS) else 0)
        self.quick_format.bind("<<ComboboxSelected>>", lambda e: self.quick_format_changed())
        ttk.Label(tab, text="Browser cookies").grid(row=6, column=0, sticky="w", padx=(0, 16))
        cookie_row = ttk.Frame(tab)
        cookie_row.grid(row=6, column=1, columnspan=2, sticky="ew", pady=4)
        self.quick_cookies = ttk.Combobox(cookie_row, state="readonly", values=BROWSER_NAMES, width=14)
        self.quick_cookies.current(0)
        self.quick_cookies.bind("<<ComboboxSelected>>", lambda e: self.refresh_preview())
        self.quick_cookies.pack(side="left")
        ttk.Label(cookie_row, text="For private or age-restricted media", style="Muted.TLabel").pack(side="left", padx=10)
        ttk.Label(tab, text="Extras").grid(row=7, column=0, sticky="w", padx=(0, 16))
        extras = ttk.Frame(tab)
        extras.grid(row=7, column=1, columnspan=2, sticky="ew", pady=4)
        self.quick_playlist = tk.BooleanVar(value=bool(self.settings.get("quick_playlist")))
        self.quick_square = tk.BooleanVar(value=True)
        ttk.Checkbutton(extras, text="Whole playlist (into its own folder)", variable=self.quick_playlist,
                        command=self.refresh_preview).pack(side="left")
        self.quick_square_box = ttk.Checkbutton(extras, text="Square cover art", variable=self.quick_square)
        self.quick_square_box.pack(side="left", padx=(18, 0))
        self.quick_archive = tk.BooleanVar(value=bool(self.settings.get("quick_archive")))
        ttk.Checkbutton(extras, text="Skip links downloaded before", variable=self.quick_archive,
                        command=lambda: self.store_settings(quick_archive=self.quick_archive.get())
                        ).pack(side="left", padx=(18, 0))
        ttk.Label(tab, text="Tidy up").grid(row=8, column=0, sticky="w", padx=(0, 16))
        tidy = ttk.Frame(tab)
        tidy.grid(row=8, column=1, columnspan=2, sticky="ew", pady=4)
        self.quick_flags = {}
        for key, text in (("clean_tags", "Clean up titles"), ("normalize", "Even out loudness"),
                          ("sponsorblock", "Skip non-music parts")):
            var = self.quick_flags[key] = tk.BooleanVar(value=bool(self.settings.get("quick_" + key)))
            box = ttk.Checkbutton(tidy, text=text, variable=var,
                                  command=lambda k=key: self.store_settings(**{"quick_" + k: self.quick_flags[k].get()}))
            box.pack(side="left", padx=(0, 18))
            if key == "normalize":
                self.quick_normalize_box = box
        actions = ttk.Frame(tab)
        actions.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        self.quick_start = ttk.Button(actions, text="▶  Download", style="Accent.TButton", command=self.quick_download)
        self.quick_start.pack(side="left")
        ttk.Button(actions, text="Add to queue", command=self.quick_queue).pack(side="left", padx=6)
        ttk.Button(actions, text="Save as preset…", command=self.quick_preset).pack(side="left")
        self.add_stop_pause(actions)
        self.quick_format_changed()
        recent = ttk.Frame(tab)
        recent.grid(row=10, column=0, columnspan=3, sticky="nsew", pady=(16, 0))
        tab.rowconfigure(10, weight=1)
        top = ttk.Frame(recent)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Recent links", style="Section.TLabel").pack(side="left")
        self.history_filter = tk.StringVar()
        search = ttk.Entry(top, textvariable=self.history_filter, width=26)
        search.pack(side="left", padx=(14, 0))
        ttk.Label(top, text="Search", style="Muted.TLabel").pack(side="left", padx=(6, 0))
        self.history_filter.trace_add("write", lambda *_: self.show_history())
        ttk.Button(top, text="Clear", command=self.clear_history).pack(side="right")
        ttk.Button(top, text="Save as preset…", command=lambda: self.history_action(preset=True)).pack(side="right", padx=6)
        ttk.Button(top, text="Download again", command=self.history_action).pack(side="right")
        table = ttk.Frame(recent)
        table.pack(fill="both", expand=True)
        self.history = ttk.Treeview(table, columns=("when", "title", "format"), show="headings", height=3,
                                    selectmode="browse")
        for key, title, width, stretch in (("when", "When", 120, False), ("title", "Link", 420, True),
                                           ("format", "Format", 220, False)):
            self.history.heading(key, text=title, anchor="w")
            self.history.column(key, width=width, anchor="w", stretch=stretch)
        scroll = ttk.Scrollbar(table, command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.history.pack(fill="both", expand=True)
        self.history.bind("<Double-Button-1>", lambda e: self.history_action())
        self.show_history()

    def build_tools(self, tools):
        self.dwds_timer = None
        self.dwds_checking = False
        self.dwds_installing = False
        app = ttk.Frame(tools, style="Card.TFrame", padding=(8, 4))
        app.pack(fill="x", pady=(0, 6))
        ttk.Label(app, text=f"DWDS {DWDS_VERSION}", style="CardTitle.TLabel").pack(side="left")
        self.dwds_check = ttk.Button(app, text="Check for updates", command=self.check_dwds)
        self.dwds_check.pack(side="right")
        self.dwds_release = ttk.Button(app, text="View release", width=0, style="Link.TButton", command=self.open_dwds_release)
        self.dwds_install = ttk.Button(app, text="Install & restart", width=0, style="Accent.TButton",
                                       command=self.install_dwds)
        self.dwds_rollback = ttk.Button(app, text="Roll back", width=0, command=lambda: self.install_dwds(True))
        if app_update.last_backup(ROOT, DWDS_VERSION):
            self.dwds_rollback.pack(side="right", padx=(0, 6))
        self.dwds_status = ttk.Label(app, style="CardSmall.TLabel")
        self.dwds_status.pack(side="left", padx=10)
        ttk.Label(tools, text="Installed tools", style="Section.TLabel").pack(anchor="w")
        self.versions = tk.StringVar(value="Reading installed versions…")
        ttk.Label(tools, textvariable=self.versions, justify="left", font=self.mono).pack(anchor="w", pady=(8, 2))
        self.update_note = tk.StringVar()
        ttk.Label(tools, textvariable=self.update_note, style="Accent.TLabel").pack(anchor="w")
        ttk.Label(tools, text="Install Deno for full YouTube format support.",
                  style="Muted.TLabel").pack(anchor="w", pady=3)
        bar = ttk.Frame(tools)
        bar.pack(anchor="w")
        self.update_buttons = []
        for label, names in (("Update yt-dlp", TOOLS[:1]), ("Update FFmpeg", TOOLS[1:]), ("Update both", TOOLS),
                             ("Install or update Deno", (DENO,))):
            button = ttk.Button(bar, text=label, command=lambda n=names: self.begin_update(n))
            button.pack(side="left", padx=(0, 6))
            self.update_buttons.append(button)
        ttk.Separator(tools).pack(fill="x", pady=6)
        ttk.Label(tools, text="Nightly sync", style="Section.TLabel").pack(anchor="w")
        ttk.Label(tools, text="Runs every saved preset once a day while you're signed in to Windows, "
                              "then shows a notification.", wraplength=640, style="Muted.TLabel").pack(anchor="w", pady=6)
        row = ttk.Frame(tools)
        row.pack(anchor="w")
        ttk.Label(row, text="Time (24-hour)").pack(side="left")
        self.sync_time = tk.StringVar(value=self.settings.get("sync_time", "03:00"))
        ttk.Entry(row, textvariable=self.sync_time, width=7).pack(side="left", padx=8)
        ttk.Button(row, text="Turn on", command=self.enable_schedule).pack(side="left")
        ttk.Button(row, text="Turn off", command=self.disable_schedule).pack(side="left", padx=6)
        self.schedule_text = tk.StringVar(value="Checking…")
        ttk.Label(tools, textvariable=self.schedule_text, style="Accent.TLabel").pack(anchor="w", pady=4)

    def build_settings(self, prefs):
        prefs.columnconfigure((0, 1), weight=1, uniform="prefs")
        left = ttk.Frame(prefs)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 24))
        right = ttk.Frame(prefs)
        right.grid(row=0, column=1, sticky="nsew")
        ttk.Label(left, text="Appearance", style="Section.TLabel").pack(anchor="w")
        modes = ttk.Frame(left)
        modes.pack(anchor="w", pady=(10, 0))
        self.mode = tk.StringVar(value=self.settings.get("theme", "system"))
        for label, value in theme.MODES:
            ttk.Radiobutton(modes, text=label, value=value, variable=self.mode,
                            command=lambda: self.set_theme(mode=self.mode.get())).pack(side="left", padx=(0, 18))
        ttk.Label(left, text="Accent colour", style="Muted.TLabel").pack(anchor="w", pady=(14, 6))
        swatches = ttk.Frame(left)
        swatches.pack(anchor="w")
        self.swatches = []
        for name, color in theme.ACCENTS.items():
            cell = ttk.Frame(swatches)
            cell.pack(side="left", padx=(0, 6))
            canvas = tk.Canvas(cell, width=36, height=36, highlightthickness=0, bd=0, cursor="hand2")
            canvas.pack()
            canvas.bind("<Button-1>", lambda e, c=color: self.set_theme(accent=c))
            ttk.Label(cell, text=name, style="Muted.TLabel", font=("Segoe UI", 8)).pack()
            self.swatches.append((canvas, color))
        custom = ttk.Frame(swatches)
        custom.pack(side="left", padx=(4, 0))
        self.custom_swatch = tk.Canvas(custom, width=36, height=36, highlightthickness=0, bd=0, cursor="hand2")
        self.custom_swatch.pack()
        self.custom_swatch.bind("<Button-1>", lambda e: self.pick_accent())
        ttk.Label(custom, text="Custom…", style="Muted.TLabel", font=("Segoe UI", 8)).pack()
        ttk.Label(left, text="Text size", style="Muted.TLabel").pack(anchor="w", pady=(14, 4))
        sizes = ttk.Frame(left)
        sizes.pack(anchor="w")
        self.text_scale = tk.IntVar(value=self.text_scale_value())
        for label, value in TEXT_SIZES:
            ttk.Radiobutton(sizes, text=label, value=value, variable=self.text_scale,
                            command=self.change_text_size).pack(side="left", padx=(0, 18))
        ttk.Separator(left).pack(fill="x", pady=14)
        ttk.Label(left, text="Downloads", style="Section.TLabel").pack(anchor="w")
        grid = ttk.Frame(left)
        grid.pack(anchor="w", pady=(8, 0))
        ttk.Label(grid, text="Queue runs").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=3)
        self.parallel_box = ttk.Combobox(grid, state="readonly", width=12,
                                         values=("1 at a time", "2 at a time", "3 at a time"))
        self.parallel_box.current(self.parallel() - 1)
        self.parallel_box.bind("<<ComboboxSelected>>",
                               lambda e: self.store_settings(parallel=self.parallel_box.current() + 1))
        self.parallel_box.grid(row=0, column=1, sticky="w", pady=3)
        ttk.Label(grid, text="Speed limit").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=3)
        limit_row = ttk.Frame(grid)
        limit_row.grid(row=1, column=1, sticky="w", pady=3)
        self.speed_limit = tk.StringVar(value=self.settings.get("speed_limit", ""))
        limit = ttk.Entry(limit_row, textvariable=self.speed_limit, width=8)
        limit.pack(side="left")
        limit.bind("<FocusOut>", lambda e: self.save_speed_limit())
        limit.bind("<Return>", lambda e: self.save_speed_limit())
        ttk.Label(limit_row, text="like 2M or 500K, empty for none", style="Muted.TLabel").pack(side="left", padx=8)
        self.fragments = tk.BooleanVar(value=self.settings.get("fragments", True))
        ttk.Checkbutton(left, text="Faster downloads (fetch several pieces at once)", variable=self.fragments,
                        command=lambda: self.store_settings(fragments=self.fragments.get())).pack(anchor="w", pady=(8, 0))
        self.retry = tk.BooleanVar(value=self.settings.get("retry", True))
        ttk.Checkbutton(left, text="Try failed items once more after a short wait", variable=self.retry,
                        command=lambda: self.store_settings(retry=self.retry.get())).pack(anchor="w", pady=(6, 0))
        exists = ttk.Frame(left)
        exists.pack(anchor="w", pady=(10, 0))
        ttk.Label(exists, text="If a file already exists").pack(side="left", padx=(0, 12))
        self.overwrite_box = ttk.Combobox(exists, state="readonly", width=12, values=("Skip it", "Replace it"))
        self.overwrite_box.current(1 if self.settings.get("overwrite") else 0)
        self.overwrite_box.bind("<<ComboboxSelected>>",
                                lambda e: self.store_settings(overwrite=self.overwrite_box.current() == 1))
        self.overwrite_box.pack(side="left")
        ttk.Button(left, text="Forget links Quick download skips…", command=self.forget_quick_archive).pack(
            anchor="w", pady=(10, 0))

        ttk.Label(right, text="Windows", style="Section.TLabel").pack(anchor="w")
        self.close_to_tray = tk.BooleanVar(value=bool(self.settings.get("close_to_tray")))
        ttk.Checkbutton(right, text="Keep running in the tray when closed", variable=self.close_to_tray,
                        command=self.toggle_tray_setting).pack(anchor="w", pady=(10, 0))
        self.startup = tk.BooleanVar(value=integration.startup_state() == "here")
        ttk.Checkbutton(right, text="Start with Windows (in the tray)", variable=self.startup,
                        command=self.toggle_startup).pack(anchor="w", pady=(6, 0))
        browser = ttk.Frame(right)
        browser.pack(anchor="w", pady=(12, 0))
        ttk.Button(browser, text="Set up browser button…", command=self.setup_browser).pack(side="left")
        self.browser_note = tk.StringVar()
        ttk.Label(browser, textvariable=self.browser_note, style="Muted.TLabel").pack(side="left", padx=10)
        self.show_integration()
        self.deezer_signin_button = ttk.Button(right, text="Deezer sign-in…", command=self.deezer.manage_account)
        self.deezer_signin_button.pack(anchor="w", pady=(8, 0))
        ttk.Separator(right).pack(fill="x", pady=14)
        ttk.Label(right, text="Presets and backup", style="Section.TLabel").pack(anchor="w")
        ttk.Label(right, text="Copy presets to another DWDS folder or computer, or keep a backup of everything.",
                  style="Muted.TLabel", wraplength=420).pack(anchor="w", pady=(6, 8))
        row = ttk.Frame(right)
        row.pack(anchor="w")
        ttk.Button(row, text="Export presets…", command=self.export_presets).pack(side="left")
        ttk.Button(row, text="Import presets…", command=self.import_presets).pack(side="left", padx=6)
        row = ttk.Frame(right)
        row.pack(anchor="w", pady=(6, 0))
        ttk.Button(row, text="Back up everything…", command=self.backup).pack(side="left")
        ttk.Button(row, text="Restore…", command=self.restore).pack(side="left", padx=6)
        ttk.Button(right, text="Make preset folders portable…", command=self.make_portable).pack(anchor="w", pady=(6, 0))
        ttk.Separator(right).pack(fill="x", pady=14)
        ttk.Label(right, text="Keyboard shortcuts", style="Section.TLabel").pack(anchor="w")
        keys = ttk.Frame(right)
        keys.pack(anchor="w", pady=(6, 0))
        for i, (key, text) in enumerate(SHORTCUTS):
            ttk.Label(keys, text=key, font=("Segoe UI Semibold", 9)).grid(row=i, column=0, sticky="w", padx=(0, 14))
            ttk.Label(keys, text=text, style="Muted.TLabel").grid(row=i, column=1, sticky="w")

    def build_activity(self, body):
        holder = tk.Frame(body, bd=0, highlightthickness=1)
        self.activity_meter = meter = ttk.Frame(body, style="Bg.TFrame")
        meter.pack(side="bottom", fill="x", pady=(2, 6))
        activity = ttk.Frame(body, style="Bg.TFrame")
        activity.pack(side="bottom", fill="x", pady=(12, 4))
        self.activity_toggle = ttk.Button(activity, command=self.toggle_activity)
        self.activity_toggle.pack(side="left")
        for text, command in (("Clear", self.clear_log), ("Logs folder", lambda: self.open_log(folder=True))):
            ttk.Button(activity, text=text, command=command).pack(side="right", padx=(6, 0))
        self.open_log_button = ttk.Button(activity, text="Open run log", state="disabled", command=self.open_log)
        self.open_log_button.pack(side="right", padx=(6, 0))
        ttk.Button(activity, text="What's new", command=self.show_recent).pack(side="right")
        self.errors_only = tk.BooleanVar()
        ttk.Checkbutton(activity, text="Errors only", variable=self.errors_only, style="Bg.TCheckbutton",
                        command=self.filter_log).pack(side="left", padx=(16, 0))
        self.bar = ttk.Progressbar(meter, style="Accent.Horizontal.TProgressbar", maximum=1.0)
        self.bar.pack(side="left", fill="x", expand=True)
        self.progress_text = tk.StringVar()
        ttk.Label(meter, textvariable=self.progress_text, width=44, anchor="e",
                  style="BgMuted.TLabel").pack(side="right", padx=(12, 0))
        self.log_holder = holder
        self.log = tk.Text(holder, height=5, wrap="word", font=self.mono, padx=14, pady=10, state="disabled",
                           relief="flat", bd=0, highlightthickness=0)
        scroll = ttk.Scrollbar(holder, command=self.log.yview, style="Log.Vertical.TScrollbar")
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("link", underline=True)
        self.log.tag_bind("link", "<Button-1>", self.open_log_link)
        self.log.tag_bind("link", "<Enter>", lambda e: self.log.configure(cursor="hand2"))
        self.log.tag_bind("link", "<Leave>", lambda e: self.log.configure(cursor=""))

        self.show_activity(self.settings.get("activity_visible", True))
        body.bind("<Configure>", self.fit_activity, add="+")

    def fit_activity(self, event):
        lines = 2 if event.height < 700 else 5
        if int(self.log.cget("height")) != lines:
            self.log.configure(height=lines)

    def show_activity(self, visible):
        if visible:
            self.log_holder.pack(side="bottom", fill="x", before=self.activity_meter)
            self.log.see("end")
        else:
            self.log_holder.pack_forget()
        self.activity_toggle.configure(text="Hide activity" if visible else "Show activity")

    def toggle_activity(self):
        visible = not self.log_holder.winfo_manager()
        self.show_activity(visible)
        self.store_settings(activity_visible=visible)

    # Theme ------------------------------------------------------------------

    def accent(self):
        value = self.settings.get("accent", theme.ACCENTS["Teal"])
        try:
            theme.mix(value, value, 0)
            return value if len(value) == 7 else theme.ACCENTS["Teal"]
        except (ValueError, TypeError):
            return theme.ACCENTS["Teal"]

    def set_theme(self, mode=None, accent=None):
        changes = {}
        if mode:
            changes["theme"] = mode
            self.mode.set(mode)
        if accent:
            changes["accent"] = accent
        self.store_settings(**changes)
        self.apply_theme()

    def toggle_dark(self):
        self.set_theme(mode="light" if self.p["dark"] else "dark")

    def pick_accent(self):
        _, chosen = colorchooser.askcolor(color=self.accent(), parent=self.root, title="Accent colour")
        if chosen:
            self.set_theme(accent=chosen.lower())

    def apply_theme(self):
        p = self.p = theme.palette(self.settings.get("theme", "system"), self.accent())
        theme.style(self.root, self.style, p)
        if hasattr(self, "sidebar"):
            self.sidebar.recolor(p)
        if hasattr(self, "deezer"):
            self.deezer.recolor(p)
        for part in self.header_parts:
            part.configure(bg=p["header"])
        self.title_label.configure(bg=p["header"], fg=p["header_fg"])
        self.short_label.configure(bg=p["header"], fg=p["header_muted"])
        self.set_status(self.status.get(), self.pill_state)
        self.mode_button.configure(text="☀" if p["dark"] else "☾", bg=p["header"], fg=p["header_fg"])
        self.logo.configure(bg=p["header"])
        self.logo.delete("all")
        if getattr(self, "logo_image", None) is None:
            try:
                self.logo_image = tk.PhotoImage(file=str(ROOT / "logo.png"))  # the app icon at 44 px
            except tk.TclError:
                self.logo_image = False
        if self.logo_image:
            self.logo.create_image(22, 22, image=self.logo_image)
        else:  # logo.png missing: draw the old arrow in the accent colour
            round_rect(self.logo, 2, 2, 42, 42, 12, fill=p["accent"], outline=theme.mix(p["accent"], "#ffffff", 0.25))
            ink = p["accent_ink"]
            self.logo.create_rectangle(19, 9, 25, 23, fill=ink, outline="")
            self.logo.create_polygon(12, 21, 32, 21, 22, 31, fill=ink, outline=ink)
            self.logo.create_rectangle(12, 34, 32, 37, fill=ink, outline="")
        for box in self.batch.lists:
            theme.listbox(box, p)
        theme.text(self.options, p)
        theme.text(self.quick_links, p)
        self.mini_button.configure(bg=p["pill"], fg=p["header_fg"])
        for tag, color in (("ok", p["success"]), ("error", p["danger"]), ("warn", p["warning"])):
            self.batch.summary.tag_configure(tag, foreground=color)
        self.history.tag_configure("error", foreground=p["danger"])
        if self.mini and self.mini.winfo_exists():
            self.mini.configure(bg=p["surface"])
            theme.title_bar(self.mini, p)
        self.log_holder.configure(bg=p["log_bg"], highlightbackground=p["border"])
        self.log.configure(bg=p["log_bg"], fg=p["log_fg"], insertbackground=p["log_fg"],
                           selectbackground=p["accent"], selectforeground=p["accent_ink"])
        for tag, color in (("error", p["log_error"]), ("warn", p["log_warn"]), ("ok", p["log_ok"]),
                           ("hint", p["log_hint"]), ("dim", p["log_dim"]), ("file", p["log_fg"])):
            self.log.tag_configure(tag, foreground=color)
        self.log.tag_configure("file", font=(self.mono[0], self.mono[1], "bold"))
        self.log.tag_configure("pre", foreground=p["accent_text"])
        self.log.tag_raise("pre")
        self.log.tag_raise("link")
        accent = self.accent().lower()
        for canvas, color in self.swatches:
            self.draw_swatch(canvas, color, color.lower() == accent)
        is_custom = accent not in {c.lower() for c in theme.ACCENTS.values()}
        self.draw_swatch(self.custom_swatch, accent if is_custom else None, is_custom)
        if self.recent_window and self.recent_window.winfo_exists():
            self.theme_recent()
        for window in (self.picker, self.search):
            if window and window["win"].winfo_exists():
                window["win"].configure(bg=p["surface"])
                theme.title_bar(window["win"], p)
        theme.popdowns(self.root, p)
        theme.title_bar(self.root, p)

    def draw_swatch(self, canvas, color, selected):
        p = self.p
        canvas.configure(bg=p["surface"])
        canvas.delete("all")
        if selected:
            canvas.create_oval(1, 1, 35, 35, outline=p["ink"], width=2)
        if color:
            canvas.create_oval(6, 6, 30, 30, fill=color, outline="")
        else:
            canvas.create_oval(6, 6, 30, 30, fill=p["raised"], outline=p["border"])
            canvas.create_text(18, 18, text="+", fill=p["muted"], font=("Segoe UI Semibold", 12))

    def on_focus(self, event=None):
        if self.settings.get("theme", "system") == "system" and theme.windows_dark() != self.p["dark"]:
            self.apply_theme()
        self.check_clipboard()

    # Settings and background checks -----------------------------------------

    def store_settings(self, **changes):
        self.settings.update(changes)
        try:
            save_settings(self.settings)
        except OSError as exc:
            self.write(f"Couldn't save settings: {exc}")

    def read_versions(self):
        results, ytdlp, deno = [], None, None
        for name in (*TOOLS, DENO):
            if name == DENO and not (BIN / DENO).exists():
                results.append(f"{name:<12} not installed")
                continue
            try:
                value = version(BIN / name)
                if name == TOOLS[0]:
                    ytdlp = value
                elif name == DENO:
                    deno = value.split()[1] if len(value.split()) > 1 else None
            except (OSError, subprocess.SubprocessError, IndexError) as exc:
                value = "missing" if isinstance(exc, FileNotFoundError) else str(exc)
            results.append(f"{name:<12} {value}")
        self.events.put(("versions", ("\n".join(results), ytdlp, deno)))

    def schedule_dwds_check(self):
        if self.dwds_checking or self.dwds_timer is not None:
            return
        delay = check_delay(self.settings.get("dwds_checked")) if stable_tag(self.settings.get("latest_dwds")) else 0
        if delay:
            self.show_dwds_status()
            self.dwds_timer = self.root.after(delay * 1000, self.check_dwds)
        else:
            self.check_dwds()

    def check_dwds(self):
        if self.dwds_checking or self.dwds_installing:
            return
        if self.dwds_timer is not None:
            self.root.after_cancel(self.dwds_timer)
            self.dwds_timer = None
        self.dwds_checking = True
        self.dwds_check.state(["disabled"])
        self.dwds_install.state(["disabled"])
        self.dwds_rollback.state(["disabled"])
        self.dwds_status.configure(text="Checking for updates…")

        def fetch():
            try:
                tag = latest_dwds()
            except (OSError, HTTPException, ValueError):
                tag = None
            self.events.put(("latest_dwds", tag))

        threading.Thread(target=fetch, daemon=True).start()

    def dwds_available(self):
        tag = self.settings.get("latest_dwds")
        return stable_tag(tag) and newer(tag, DWDS_VERSION)

    def show_dwds_status(self, failed=False):
        if self.dwds_available():
            status = f"{self.settings['latest_dwds']} available"
            if failed:
                status += " · Check failed"
            self.dwds_release.pack(side="right", before=self.dwds_check, padx=(0, 6))
            self.dwds_install.pack(side="right", before=self.dwds_release, padx=(0, 6))
        else:
            self.dwds_release.pack_forget()
            self.dwds_install.pack_forget()
            status = "Couldn’t check. Try again later." if failed else "Up to date"
        self.dwds_status.configure(text=status)
        self.show_update()

    def dwds_checked(self, tag):
        self.dwds_checking = False
        self.dwds_check.state(["!disabled"])
        self.dwds_install.state(["!disabled"])
        self.dwds_rollback.state(["!disabled"])
        if tag:
            if newer(tag, DWDS_VERSION) and tag != self.settings.get("latest_dwds"):
                self.write(f"DWDS {tag} is available. Open Tools to view the release.")
            self.store_settings(latest_dwds=tag, dwds_checked=datetime.now().isoformat(timespec="seconds"))
        self.show_dwds_status(failed=not tag)
        self.dwds_timer = self.root.after(86_400_000, self.check_dwds)

    def install_dwds(self, rollback=False):
        if self.dwds_installing or self.dwds_checking or (not rollback and not self.dwds_available()):
            return
        if self.busy or self.batch.running or self.deezer.downloading:
            messagebox.showinfo(APP_NAME, "Wait for downloads and tool updates to finish first.", parent=self.root)
            return
        if rollback:
            backup = app_update.last_backup(ROOT, DWDS_VERSION)
            if not backup:
                messagebox.showerror(APP_NAME, "The previous DWDS backup is unavailable.", parent=self.root)
                return
            if not messagebox.askyesno("Roll back DWDS", f"Restore DWDS {backup['previous']} and restart? "
                                       "Your current settings and downloads will stay in place.", parent=self.root):
                return
        self.dwds_installing = True
        for button in (self.dwds_check, self.dwds_install, self.dwds_rollback):
            button.state(["disabled"])
        self.dwds_status.configure(text="Preparing…")

        def prepare():
            try:
                work = app_update.prepare(ROOT, rollback, lambda text: self.events.put(("dwds_progress", text)))
            except Exception as exc:
                self.events.put(("dwds_failed", str(exc)))
            else:
                self.events.put(("dwds_ready", work))

        threading.Thread(target=prepare, daemon=True).start()

    def dwds_failed(self, reason):
        self.dwds_installing = False
        for button in (self.dwds_check, self.dwds_install, self.dwds_rollback):
            button.state(["!disabled"])
        self.show_dwds_status()
        self.write(f"DWDS update stopped: {reason}")
        messagebox.showerror(APP_NAME, "DWDS was not changed. Check Activity for details and try again.", parent=self.root)

    def open_dwds_release(self):
        if not self.dwds_available():
            return
        url = f"https://github.com/{DWDS_REPO}/releases/tag/{self.settings['latest_dwds']}"
        try:
            if webbrowser.open(url):
                return
        except (OSError, webbrowser.Error):
            pass
        messagebox.showinfo(APP_NAME, f"Open this release in your browser:\n{url}", parent=self.root)

    def check_for_update(self):
        if check_delay(self.settings.get("update_checked")):
            return
        if (BIN / DENO).exists():
            try:
                self.events.put(("latest_deno", latest_deno()))
            except Exception:
                pass
        try:
            self.events.put(("latest", latest_ytdlp()))
        except Exception:
            pass  # Offline or rate limited: try again next start.

    def show_update(self):
        available = bool(self.installed_ytdlp and self.latest_ytdlp and newer(self.latest_ytdlp, self.installed_ytdlp))
        latest_deno = self.settings.get("latest_deno")
        notes = [f"yt-dlp {self.latest_ytdlp} is available."] if available else []
        if self.installed_deno and isinstance(latest_deno, str) and newer(latest_deno, self.installed_deno):
            notes.append(f"Deno {latest_deno.lstrip('v')} is available.")
        self.update_note.set("  ".join(notes))
        self.notebook.tab(self.tools, text="Tools  •" if notes or self.dwds_available() else "Tools")
        if hasattr(self, "sidebar"):
            self.sidebar.refresh()
        return available

    def read_schedule(self):
        try:
            self.events.put(("schedule", sync.status()))
        except OSError:
            self.events.put(("schedule", None))

    def show_schedule(self, state):
        if state is None:
            self.schedule_text.set("Off")
        elif state[1]:
            self.schedule_text.set(f"On • every day at {state[0]}")
        else:
            self.schedule_text.set(f"On for a different copy of {SHORT_NAME}. Choose Turn on to use this one.")

    def enable_schedule(self):
        try:
            sync.schedule(self.sync_time.get().strip())
        except (OSError, ValueError) as exc:
            messagebox.showerror("Nightly sync", str(exc))
            return
        self.store_settings(sync_time=self.sync_time.get().strip())
        self.show_schedule((self.sync_time.get().strip(), True))

    def disable_schedule(self):
        try:
            sync.unschedule()
        except OSError as exc:
            messagebox.showerror("Nightly sync", str(exc))
            return
        self.show_schedule(None)

    def toggle_clipboard(self):
        self.store_settings(clipboard=self.clipboard.get())
        if self.clipboard.get():
            self.last_clip = None
            self.check_clipboard()

    def check_clipboard(self):
        if not self.clipboard.get():
            return
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        if text == self.last_clip:
            return
        self.last_clip = text
        if is_url(text) and self.add_link(text):
            self.notebook.select(self.quick_tab)
            self.write("Pasted link from clipboard")

    # Form -------------------------------------------------------------------

    def profile(self):
        return Profile(**{k: v.get().strip() for k, v in self.fields.items()},
                       options=self.options.get("1.0", "end").strip(),
                       cookies=BROWSERS[max(self.cookies.current(), 0)], square_art=self.square_art.get(),
                       fast_sync=self.fast_sync.get(), group=self.group.get().strip(),
                       speed_limit=self.preset_limit.get().strip().upper().removesuffix("B"),
                       schedule=SCHEDULES[max(self.schedule_box.current(), 0)],
                       **{k: v.get() for k, v in self.preset_flags.items()})

    def fill(self, profile):
        for key, var in self.fields.items():
            var.set(getattr(profile, key))
        self.options.delete("1.0", "end")
        self.options.insert("1.0", profile.options)
        self.cookies.current(BROWSERS.index(profile.cookies) if profile.cookies in BROWSERS else 0)
        self.square_art.set(profile.square_art)
        self.fast_sync.set(profile.fast_sync)
        for key, var in self.preset_flags.items():
            var.set(bool(getattr(profile, key)))
        self.group.set(profile.group)
        self.preset_limit.set(profile.speed_limit)
        self.schedule_box.current(SCHEDULES.index(profile.schedule) if profile.schedule in SCHEDULES else 0)
        self.show_preset_status(count=True)

    def sync_format(self, event=None):
        if event and not self.options.edit_modified():
            return
        signature = format_signature(tokens(self.options.get("1.0", "end").strip()))
        self.format.current(next((i for i, args in FORMAT_ARGS.items() if format_signature(args) == signature), 0))
        self.options.edit_modified(False)

    def change_format(self, event=None):
        choice = self.format.current()
        if choice == 0:
            self.options.focus_set()
            return
        existing = iter(tokens(self.options.get("1.0", "end").strip()))
        kept = []
        for arg in existing:
            if arg in VALUE_FLAGS:
                next(existing, None)
            elif arg not in ("--extract-audio", "-x"):
                kept.append(arg)
        self.options.delete("1.0", "end")
        self.options.insert("1.0", subprocess.list2cmdline(kept + FORMAT_ARGS[choice]))

    def new(self):
        self.fill(Profile("", "", str(ROOT.parent), "%(title)s.%(ext)s", "downloaded.txt", DEFAULT))

    def browse(self, var=None):
        var = var or self.fields["folder"]
        chosen = filedialog.askdirectory(initialdir=resolve(var.get().strip()) or ROOT.parent)
        if chosen:
            var.set(os.path.normpath(chosen))

    def open_destination(self, var=None):
        folder = resolve((var or self.fields["folder"]).get().strip())
        if not folder or not folder.is_dir():
            messagebox.showinfo("Open destination", "That folder doesn't exist yet.")
            return
        os.startfile(folder)

    def refresh_presets(self):
        self.batch.refresh(self.profiles, load_status())
        self.presets.configure(values=list(self.profiles))
        self.group_box.configure(values=sorted({p.group for p in self.profiles.values() if p.group}, key=str.casefold))

    def show_preset_status(self, count=False):
        """'Last run yesterday • 3 new  ·  Folder: 2.1 GB in 340 files' under the preset form."""
        name = self.fields["name"].get().strip()
        parts = []
        failing = False
        info = load_status().get(name) if name in self.profiles else None
        if isinstance(info, dict) and info.get("when"):
            text = f"Last run {ago(info['when'])} • {info.get('new', 0)} new"
            if info.get("failed"):
                text += f", {info['failed']} failed"
            if (info.get("streak") or 0) >= 3:
                text += f"  ⚠ Failed the last {info['streak']} runs. Check the link and destination."
                failing = True
            parts.append(text)
        folder = resolve(self.fields["folder"].get().strip())
        key = str(folder) if folder else None
        if key and count and key not in self.folder_sizes and folder.is_dir():
            self.folder_sizes[key] = None
            threading.Thread(target=self.count_folder, args=(key,), daemon=True).start()
        size = self.folder_sizes.get(key) if key else None
        if key in self.folder_sizes and size is None:
            parts.append("Folder: counting…")
        elif size and size[1]:
            parts.append(f"Folder: {lookup.human_size(size[0])} in {size[1]} files")
        elif size:
            parts.append("Folder: empty")
        self.preset_status.set("   ·   ".join(parts))
        if failing:
            self.fix_button.pack(side="left", padx=(12, 0))
        else:
            self.fix_button.pack_forget()

    def fix_link(self):
        """Selects the preset's link so a new one can be pasted over it."""
        self.notebook.select(self.preset_tab)
        self.url_entry.focus_set()
        self.url_entry.select_range(0, "end")
        self.url_entry.icursor("end")
        self.write("Paste the new link, then choose Save preset.")

    def open_failing(self, name):
        if name in self.profiles:
            self.fill(self.profiles[name])
            self.fix_link()

    def count_folder(self, key):
        total = files = 0
        pending = [key]
        while pending:
            try:
                with os.scandir(pending.pop()) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                pending.append(entry.path)
                            elif entry.is_file(follow_symlinks=False):
                                total += entry.stat().st_size
                                files += 1
                        except OSError:
                            pass
            except OSError:
                pass
        self.events.put(("folder_size", (key, (total, files))))

    def duplicate(self):
        p = self.profile()
        if not p.name:
            messagebox.showinfo("Duplicate preset", "Choose a preset first.")
            return
        name, n = f"{p.name} copy", 2
        while name in self.profiles:
            name, n = f"{p.name} copy {n}", n + 1
        p.name = name
        self.fill(p)
        self.write(f"Duplicated as “{name}”. Change what you need, then choose Save preset.")

    def repair(self):
        p = self.profile()
        if p.name not in self.profiles:
            messagebox.showinfo("Repair missing files", "Save the preset first.")
            return
        if not messagebox.askyesno("Repair missing files",
                                   f"Check every item of “{p.name}” and download any missing or empty files? "
                                   "This takes longer than a normal sync."):
            return
        # Keep existing files even when Settings says to replace them: repair only fills gaps.
        self.download(replace(p, archive="", fast_sync=False), "Repairing", ["--no-force-overwrites"])

    def persist(self):
        p = self.profile()
        try:
            if not p.name:
                raise ValueError("Enter a preset name.")
            p.command()
        except ValueError as exc:
            messagebox.showerror("Save preset", str(exc))
            return
        existing = self.profiles.get(p.name)
        if existing and existing != p and not messagebox.askyesno(
                "Save preset", f"Replace the saved preset “{p.name}”?"):
            return
        if existing and (existing.url, existing.cookies) == (p.url, p.cookies):
            self.store_preset(p)  # same link as before: nothing new to check
            return
        # A new or changed link: make sure it opens before saving, so a typo or dead link shows up now.
        self.save_button.configure(state="disabled", text="Checking link…")
        threading.Thread(target=lambda: self.events.put(
            ("link_check", (p, lookup.lookup(p.url, True, p.cookies)))), daemon=True).start()

    def link_checked(self, p, info):
        self.save_button.configure(state="normal", text="Save preset")
        if info is None and not messagebox.askyesno(
                "Save preset", "That link couldn't be opened. It may be mistyped, private or removed.\n\n"
                               "Save the preset anyway?"):
            self.url_entry.focus_set()
            self.url_entry.select_range(0, "end")
            return
        self.store_preset(p)
        if info:
            what = f"{info['count']} items" if info["kind"] == "playlist" and info.get("count") else info["title"]
            self.write(f"Link works • {what}")

    def store_preset(self, p):
        try:
            changes = dict(self.profiles, **{p.name: p})
            save(changes)
        except OSError as exc:
            messagebox.showerror("Save preset", str(exc))
            return
        self.profiles = changes
        self.refresh_presets()
        self.write(f"Saved preset • {p.name}")

    def delete(self):
        name = self.fields["name"].get().strip()
        if name not in self.profiles:
            messagebox.showinfo("Delete preset", "Choose a saved preset to delete.")
            return
        if not messagebox.askyesno("Delete preset", f"Delete the preset “{name}”? Downloaded files stay where they are."):
            return
        remaining = {k: v for k, v in self.profiles.items() if k != name}
        try:
            save(remaining)
        except OSError as exc:
            messagebox.showerror("Delete preset", str(exc))
            return
        self.profiles = remaining
        self.refresh_presets()
        if remaining:
            self.fill(next(iter(remaining.values())))
        else:
            self.new()
        self.write(f"Deleted preset • {name}")

    def preview(self):
        p = self.profile()
        try:
            self.write(f"Working folder • {p.folder}\n{subprocess.list2cmdline(p.command())}")
        except ValueError as exc:
            messagebox.showerror("Command preview", str(exc))

    # Quick download ---------------------------------------------------------

    def add_link(self, url):
        links = self.quick_links.get("1.0", "end").split()
        if url in links:
            return False
        self.quick_links.insert("end", ("\n" if links else "") + url)
        self.quick_links.see("end")
        self.quick_links.xview_moveto(0)  # keep the start of each link visible
        return True

    def paste_link(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        links = [u for u in text.split() if is_url(u)]
        if not links:
            messagebox.showinfo("Paste", "There's no link on the clipboard.")
        for url in links:
            self.add_link(url)

    def enable_drop(self):
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            self.drop_target = dragdrop.DropTarget(hwnd, lambda text: self.events.put(("drop", text)))
        except Exception as exc:  # The rest of the app works without it.
            self.drop_target = None
            print(f"Drag and drop unavailable: {exc}", file=sys.stderr)

    def dropped(self, text):
        links = [u for u in text.split() if is_url(u)]
        added = [u for u in links if self.add_link(u)]
        if links:
            if self.mini:
                self.exit_mini()
            self.notebook.select(self.quick_tab)
        if added:
            self.write(f"Added {len(added)} dropped link{'s' if len(added) != 1 else ''}")

    def links_changed(self, event=None):
        if not self.quick_links.edit_modified():
            return
        self.quick_links.edit_modified(False)
        if self.preview_after:
            self.root.after_cancel(self.preview_after)
        self.preview_after = self.root.after(700, self.refresh_preview)

    def preview_key(self, url):
        return (url, self.quick_playlist.get(), self.quick_cookie_value(), self.quick_format.current())

    def refresh_preview(self):
        self.preview_after = None
        links = [u for u in self.quick_links.get("1.0", "end").split() if is_url(u)]
        has_playlist = False
        for url in links:
            value = self.previews.get(self.preview_key(url))
            if value and value.get("info") and (value["info"]["kind"] == "playlist" or url in self.picked):
                has_playlist = True
        self.pick_button.configure(state="normal" if has_playlist else "disabled")
        rows = []
        for url in links[:4]:
            key = self.preview_key(url)
            if key not in self.previews:
                self.previews[key] = None
                self.preview_jobs.put(key)
            value = self.previews[key]
            if value is None:
                rows.append((None, "Looking up…"))
                continue
            info = value.get("info")
            line = lookup.describe(info)
            if info and info["kind"] == "playlist":
                line += self.playlist_extra(url)
            rows.append((value.get("thumb"), line))
        if len(links) > 4:
            rows.append((None, f"…and {len(links) - 4} more"))
        for child in self.preview_box.winfo_children():
            child.destroy()
        numbered = len(links) > 1
        for i, (thumb, line) in enumerate(rows, 1):
            row = ttk.Frame(self.preview_box)
            row.pack(anchor="w", pady=1)
            image = self.thumb_image(thumb)
            if image:
                ttk.Label(row, image=image).pack(side="left", padx=(0, 8))
            text = f"{i}. {line}" if numbered and not line.startswith("…and") else line
            ttk.Label(row, text=text, style="Accent.TLabel", wraplength=560, justify="left").pack(side="left")
        self.quick_preview.set("\n".join(line for _, line in rows))

    def thumb_image(self, path):
        if not path:
            return None
        if path not in self.thumbs:
            try:
                self.thumbs[path] = tk.PhotoImage(file=path)
            except tk.TclError:
                self.thumbs[path] = None
        return self.thumbs[path]

    def playlist_extra(self, url):
        """'· 4 chosen · about 38 MB' once the playlist has been listed."""
        extra = f" · {len(self.picked[url])} chosen" if url in self.picked else ""
        size = self.playlist_bytes(url)
        return extra + (f" · about {lookup.human_size(size)}" if size else "")

    def playlist_bytes(self, url):
        loaded = self.playlists.get((url, self.quick_cookie_value()))
        rate = QUICK_FORMATS[self.quick_format.current()][3]
        if not loaded or not rate:
            return None
        chosen = set(self.picked.get(url) or [])
        seconds = [i["duration"] for i in loaded[1] if (not chosen or i["index"] in chosen)
                   and isinstance(i.get("duration"), (int, float))]
        return sum(seconds) * rate * 125 if seconds else None

    def preview_worker(self):
        while True:
            key = self.preview_jobs.get()
            url, playlist, cookies, choice = key
            _, args, _, kbps = QUICK_FORMATS[choice]
            selector = args[args.index("--format") + 1] if "--format" in args else ""
            info = lookup.lookup(url, playlist, cookies, selector, kbps if choice == 0 else None)
            thumb = lookup.thumbnail(info.get("thumb")) if info else None
            self.events.put(("preview", (key, {"info": info, "thumb": thumb})))

    def preview_title(self, url):
        for (link, *_), value in self.previews.items():
            if link == url and value and value.get("info"):
                return value["info"]["title"]
        return None

    def show_history(self):
        self.history.delete(*self.history.get_children())
        query = self.history_filter.get().strip().casefold()
        for i, item in enumerate(load_history()):
            text = " ".join(str(item.get(k, "")) for k in ("title", "url", "format")).casefold()
            if query and query not in text:
                continue
            try:
                when = datetime.fromisoformat(item.get("when", "")).strftime("%d %b, %H:%M")
            except ValueError:
                when = ""
            title = item.get("title") or item["url"]
            fmt = item.get("format", "")
            if isinstance(item.get("items"), list) and item["items"]:
                fmt += f" • {len(item['items'])} items"
            elif item.get("playlist"):
                fmt += " • whole playlist"
            self.history.insert("", "end", iid=str(i), values=(when, title, fmt),
                                tags=("ok" if item.get("ok", True) else "error",))

    def remember_link(self, profile, ok):
        items = [i for i in load_history() if i["url"] != profile.url]
        meta = self.quick_meta.get(profile.url) or {}
        items.insert(0, {"url": profile.url, "title": self.preview_title(profile.url) or "",
                         "format": meta.get("format", ""), "choice": meta.get("choice"),
                         "playlist": meta.get("playlist", False), "items": meta.get("items"), "ok": ok,
                         "when": datetime.now().isoformat(timespec="seconds")})
        try:
            save_history(items)
        except OSError as exc:
            self.write(f"Couldn't save recent links: {exc}")
        self.show_history()

    def history_action(self, preset=False):
        selection = self.history.selection()
        items = load_history()
        if not selection or int(selection[0]) >= len(items):
            messagebox.showinfo("Recent links", "Choose a link in the list first.")
            return
        item = items[int(selection[0])]
        url = item["url"]
        if preset:
            self.quick_links.delete("1.0", "end")
            self.add_link(url)
            self.quick_preset()
            return
        # Bring back the format and playlist choices used last time.
        choice = item.get("choice")
        if isinstance(choice, int) and 0 <= choice < len(QUICK_FORMATS):
            self.quick_format.current(choice)
            self.quick_format_changed()
        if "playlist" in item:
            self.quick_playlist.set(bool(item["playlist"]))
        picks = item.get("items")
        if isinstance(picks, list) and picks and all(isinstance(i, int) for i in picks):
            self.picked[url] = picks
        if self.add_link(url):
            self.write("Added link from Recent links")
        self.refresh_preview()

    def clear_history(self):
        if load_history() and messagebox.askyesno("Recent links", "Clear the list of recent links?"):
            try:
                save_history([])
            except OSError as exc:
                messagebox.showerror("Recent links", str(exc))
            self.show_history()

    def quick_cookie_value(self):
        return BROWSERS[max(self.quick_cookies.current(), 0)]

    def consume_links(self, profiles):
        """Empties the links box after they're handed off, forgetting their playlist choices."""
        for profile in profiles:
            self.picked.pop(profile.url, None)
        self.quick_links.delete("1.0", "end")

    # Playlist picker ----------------------------------------------------------

    def picker_links(self):
        cookies = self.quick_cookie_value()
        result = []
        for url in [u for u in self.quick_links.get("1.0", "end").split() if is_url(u)]:
            for (link, _, jar, *_), value in self.previews.items():
                if link == url and jar == cookies and value and value.get("info") and value["info"]["kind"] == "playlist":
                    result.append((url, value["info"]["title"]))
                    break
        return result

    def apply_quick_pick(self, url, chosen):
        if chosen is None:
            self.picked.pop(url, None)
        else:
            self.picked[url] = chosen
        self.refresh_preview()

    def preset_picker(self):
        url = self.fields["url"].get().strip()
        if not is_url(url):
            messagebox.showinfo("Choose items", "Enter the preset's playlist link first.")
            return
        current = None
        args = tokens(self.options.get("1.0", "end").strip())
        for flag in ("--playlist-items", "-I"):
            if flag in args and args.index(flag) + 1 < len(args):
                current = lookup.parse_ranges(args[args.index(flag) + 1])

        def apply(link, chosen):
            items = iter(tokens(self.options.get("1.0", "end").strip()))
            kept = [a for a in items if not (a in ("--playlist-items", "-I") and next(items, None) is not None)]
            if chosen:
                kept += ["--playlist-items", lookup.ranges(chosen)]
            self.options.delete("1.0", "end")
            self.options.insert("1.0", subprocess.list2cmdline(kept))
            self.write("Updated the preset's playlist items. Choose Save preset to keep the change."
                       if chosen else "The preset will download every item. Choose Save preset to keep the change.")
        name = self.fields["name"].get().strip() or url
        self.open_picker([(url, name)], BROWSERS[max(self.cookies.current(), 0)],
                         lambda link: sorted(current) if current else None, apply)

    def open_picker(self, links=None, cookies=None, chosen=None, apply=None):
        if links is None:
            links, cookies = self.picker_links(), self.quick_cookie_value()
            chosen, apply = (lambda url: self.picked.get(url)), self.apply_quick_pick
        if not links:
            messagebox.showinfo("Choose playlist items", "Paste a playlist link first.")
            return
        if self.picker and self.picker["win"].winfo_exists():
            self.picker["win"].destroy()
        win = tk.Toplevel(self.root)
        win.title("Choose playlist items")
        win.geometry("720x600")
        win.transient(self.root)
        win.configure(bg=self.p["surface"])
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        ttk.Label(top, text="Playlist", style="Section.TLabel").pack(side="left")
        chooser = ttk.Combobox(top, state="readonly", values=[f"{title}  —  {url}" for url, title in links])
        chooser.pack(side="left", fill="x", expand=True, padx=(12, 0))
        chooser.current(0)
        search_row = ttk.Frame(frame)
        search_row.pack(fill="x", pady=(10, 0))
        ttk.Label(search_row, text="Search").pack(side="left")
        query = tk.StringVar()
        search = ttk.Entry(search_row, textvariable=query)
        search.pack(side="left", fill="x", expand=True, padx=(10, 0))
        status = tk.StringVar(value="Loading the playlist…")
        ttk.Label(frame, textvariable=status, style="Muted.TLabel").pack(anchor="w", pady=(8, 8))
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        tree = ttk.Treeview(table, columns=("pick", "no", "title", "length"), show="tree headings",
                            selectmode="browse", style="Thumbs.Treeview")
        tree.column("#0", width=72, stretch=False)
        for key, title, width, anchor, stretch in (("pick", "", 36, "center", False), ("no", "#", 50, "e", False),
                                                   ("title", "Title", 400, "w", True), ("length", "Length", 70, "e", False)):
            tree.heading(key, text=title, anchor=anchor)
            tree.column(key, width=width, anchor=anchor, stretch=stretch)
        scroll = ttk.Scrollbar(table, command=tree.yview)

        def scrolled(first, last):
            scroll.set(first, last)
            self.root.after_idle(self.picker_thumbs)
        tree.configure(yscrollcommand=scrolled)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(12, 0))
        self.picker = {"win": win, "tree": tree, "status": status, "links": links, "chooser": chooser,
                       "checked": set(), "items": [], "query": query, "anchor": None,
                       "cookies": cookies or "", "chosen": chosen, "apply": apply}
        self.select_all_button = ttk.Button(bar, text="Select all", command=lambda: self.picker_mark(True))
        self.select_all_button.pack(side="left")
        self.select_none_button = ttk.Button(bar, text="Select none", command=lambda: self.picker_mark(False))
        self.select_none_button.pack(side="left", padx=6)
        ttk.Button(bar, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(bar, text="Use selection", style="Accent.TButton", command=self.picker_apply).pack(side="right", padx=6)
        tree.bind("<Button-1>", self.picker_click)
        tree.bind("<Shift-Button-1>", self.picker_shift_click)
        tree.bind("<space>", lambda e: self.picker_toggle(tree.focus()))
        chooser.bind("<<ComboboxSelected>>", lambda e: self.picker_load())
        query.trace_add("write", lambda *_: self.picker_render())
        theme.title_bar(win, self.p)
        self.picker_load()
        search.focus_set()

    def picker_url(self):
        return self.picker["links"][self.picker["chooser"].current()][0]

    def picker_load(self):
        url, cookies = self.picker_url(), self.picker["cookies"]
        key = (url, cookies)
        self.picker["items"] = []
        self.picker["anchor"] = None
        if self.playlists.get(key) is None:
            self.picker_render()
            self.picker["status"].set("Loading the playlist…")
            if key not in self.playlists:
                self.playlists[key] = None
                threading.Thread(target=lambda: self.events.put(("entries", (key, lookup.entries(url, cookies)))),
                                 daemon=True).start()
            return
        loaded = self.playlists[key]
        if loaded is False:
            self.picker_render()
            self.picker["status"].set("This link couldn't be listed as a playlist. You can still download all of it.")
            return
        self.picker["items"] = loaded[1]
        chosen = self.picker["chosen"](url)
        self.picker["checked"] = set(chosen) if chosen else {item["index"] for item in loaded[1]}
        self.picker_render()

    def picker_visible(self):
        query = self.picker["query"].get().strip().casefold()
        return [i for i in self.picker["items"] if not query or query in i["title"].casefold()]

    def picker_render(self):
        tree = self.picker["tree"]
        tree.delete(*tree.get_children())
        checked = self.picker["checked"]
        for item in self.picker_visible():
            tree.insert("", "end", iid=str(item["index"]), values=(
                "☑" if item["index"] in checked else "☐", item["index"], item["title"], lookup.length(item["duration"])))
        self.root.after_idle(self.picker_thumbs)
        filtered = bool(self.picker["query"].get().strip())
        self.select_all_button.configure(text="Tick shown" if filtered else "Select all")
        self.select_none_button.configure(text="Untick shown" if filtered else "Select none")
        self.picker_count()

    def picker_thumbs(self):
        """Loads thumbnails for the rows on screen only, so long playlists stay quick."""
        if not self.picker or not self.picker["win"].winfo_exists():
            return
        tree = self.picker["tree"]
        by_index = {str(i["index"]): i for i in self.picker["items"]}
        seen = set()
        for y in range(0, max(tree.winfo_height(), 1), 12):
            iid = tree.identify_row(y)
            if not iid or iid in seen:
                continue
            seen.add(iid)
            item = by_index.get(iid)
            image = self.small_thumb(item.get("thumb")) if item else None
            if image:
                tree.item(iid, image=image)

    def small_thumb(self, url):
        """A cached 32-pixel-high thumbnail, or None while it loads in the background."""
        if not url:
            return None
        if url not in self.thumb_paths:
            self.thumb_paths[url] = None
            self.thumb_jobs.put(url)
            return None
        return self.thumb_image(self.thumb_paths[url])

    def thumb_worker(self):
        while True:
            url = self.thumb_jobs.get()
            self.events.put(("thumb", (url, lookup.thumbnail(url, 32))))

    def thumb_loaded(self, url, path):
        self.thumb_paths[url] = path
        image = self.thumb_image(path)
        if not image:
            return
        for window, key in ((self.picker, "index"), (self.search, "iid")):
            if not window or not window["win"].winfo_exists():
                continue
            for item in window["items"] if key == "index" else window["items"].values():
                iid = str(item[key])
                if item.get("thumb") == url and window["tree"].exists(iid):
                    window["tree"].item(iid, image=image)

    # Search -----------------------------------------------------------------

    def open_search(self):
        if self.search and self.search["win"].winfo_exists():
            self.search["win"].lift()
            self.search["entry"].focus_set()
            return
        win = tk.Toplevel(self.root)
        win.title("Search")
        win.geometry("780x560")
        win.transient(self.root)
        win.configure(bg=self.p["surface"])
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        query = tk.StringVar()
        entry = ttk.Entry(top, textvariable=query)
        entry.pack(side="left", fill="x", expand=True)
        source = ttk.Combobox(top, state="readonly", width=12, values=[name for name, _ in lookup.SEARCH_SOURCES])
        source.current(min(self.settings.get("search_source", 0), len(lookup.SEARCH_SOURCES) - 1))
        source.pack(side="left", padx=8)
        ttk.Button(top, text="Search", style="Accent.TButton", command=self.run_search).pack(side="left")
        status = tk.StringVar(value="Type what you're looking for, then press Enter.")
        ttk.Label(frame, textvariable=status, style="Muted.TLabel").pack(anchor="w", pady=(8, 8))
        table = ttk.Frame(frame)
        table.pack(fill="both", expand=True)
        tree = ttk.Treeview(table, columns=("title", "by", "length"), show="tree headings", selectmode="extended",
                            style="Thumbs.Treeview")
        tree.column("#0", width=72, stretch=False)
        for key, title, width, anchor, stretch in (("title", "Title", 400, "w", True), ("by", "By", 160, "w", False),
                                                   ("length", "Length", 70, "e", False)):
            tree.heading(key, text=title, anchor=anchor)
            tree.column(key, width=width, anchor=anchor, stretch=stretch)
        scroll = ttk.Scrollbar(table, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="Add to links", style="Accent.TButton", command=self.search_add).pack(side="left")
        ttk.Label(bar, text="Double-click a result to add it. Ctrl-click to pick several.",
                  style="Muted.TLabel").pack(side="left", padx=10)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
        self.search = {"win": win, "tree": tree, "status": status, "query": query, "source": source,
                       "entry": entry, "items": {}, "token": 0}
        entry.bind("<Return>", lambda e: self.run_search())
        tree.bind("<Double-Button-1>", lambda e: self.search_add())
        theme.title_bar(win, self.p)
        entry.focus_set()

    def run_search(self):
        text = self.search["query"].get().strip()
        if not text:
            return
        self.search["token"] += 1
        token = self.search["token"]
        choice = self.search["source"].current()
        self.store_settings(search_source=choice)
        name, source = lookup.SEARCH_SOURCES[choice]
        self.search["status"].set(f"Searching {name}…")
        tree = self.search["tree"]
        tree.delete(*tree.get_children())
        self.search["items"] = {}
        threading.Thread(target=lambda: self.events.put(("search", (token, lookup.search(text, source)))),
                         daemon=True).start()

    def search_results(self, token, items):
        if not self.search or not self.search["win"].winfo_exists() or token != self.search["token"]:
            return
        tree = self.search["tree"]
        self.search["items"] = {}
        if not items:
            self.search["status"].set("Nothing found. Try other words or the other site." if items is not None
                                      else "Search isn't working right now. Check your connection and try again.")
            return
        for i, item in enumerate(items):
            item["iid"] = str(i)
            self.search["items"][str(i)] = item
            tree.insert("", "end", iid=str(i), image=self.small_thumb(item.get("thumb")) or "",
                        values=(item["title"], item.get("by", ""), lookup.length(item.get("duration"))))
        self.search["status"].set(f"{len(items)} results")

    def search_add(self):
        chosen = [self.search["items"][iid] for iid in self.search["tree"].selection() if iid in self.search["items"]]
        added = [item for item in chosen if self.add_link(item["url"])]
        if added:
            self.notebook.select(self.quick_tab)
            self.search["status"].set(f"Added {len(added)} to the Links box.")

    def picker_count(self):
        if not self.picker["items"]:
            return
        total, chosen = len(self.picker["items"]), len(self.picker["checked"])
        shown = len(self.picker["tree"].get_children())
        note = f" Showing {shown}." if shown != total else ""
        self.picker["status"].set(f"{chosen} of {total} items chosen.{note} "
                                  "Click to tick or untick, Shift-click to do a range.")

    def picker_set(self, index, on):
        checked = self.picker["checked"]
        (checked.add if on else checked.discard)(index)
        if self.picker["tree"].exists(str(index)):
            self.picker["tree"].set(str(index), "pick", "☑" if on else "☐")

    def picker_toggle(self, iid):
        if not iid:
            return
        index = int(iid)
        self.picker_set(index, index not in self.picker["checked"])
        self.picker["anchor"] = index
        self.picker_count()

    def picker_click(self, event):
        tree = self.picker["tree"]
        if tree.identify_region(event.x, event.y) in ("cell", "tree"):
            self.picker_toggle(tree.identify_row(event.y))

    def picker_shift_click(self, event):
        tree = self.picker["tree"]
        row = tree.identify_row(event.y)
        anchor = self.picker["anchor"]
        if not row or anchor is None or not tree.exists(str(anchor)):
            self.picker_click(event)
            return "break"
        rows = list(tree.get_children())
        a, b = sorted((rows.index(str(anchor)), rows.index(row)))
        on = anchor in self.picker["checked"]  # the range copies the last clicked row's state
        for iid in rows[a:b + 1]:
            self.picker_set(int(iid), on)
        self.picker_count()
        return "break"

    def picker_mark(self, on):
        for item in self.picker_visible():
            self.picker_set(item["index"], on)
        self.picker_count()

    def picker_apply(self):
        items, checked = self.picker["items"], self.picker["checked"]
        url = self.picker_url()
        if items and not checked:
            messagebox.showinfo("Choose playlist items", "Tick at least one item.", parent=self.picker["win"])
            return
        everything = not items or len(checked) == len(items)
        apply = self.picker["apply"]
        self.picker["win"].destroy()
        apply(url, None if everything else sorted(checked))

    def quick_format_changed(self):
        audio = QUICK_FORMATS[self.quick_format.current()][2]
        self.quick_square_box.configure(state="normal" if audio else "disabled")
        if hasattr(self, "quick_normalize_box"):
            self.quick_normalize_box.configure(state="normal" if self.quick_format.current() == 0 else "disabled")
        if hasattr(self, "preview_box"):
            self.refresh_preview()

    def quick_profiles(self):
        links = self.quick_links.get("1.0", "end").split()
        if not links:
            raise ValueError("Paste a link first.")
        bad = [u for u in links if not is_url(u)]
        if bad:
            raise ValueError(f"This isn't a complete http or https link:\n{bad[0]}")
        folder = self.quick_folder.get().strip()
        _, base, audio, _ = QUICK_FORMATS[self.quick_format.current()]
        playlist = self.quick_playlist.get()
        folder_template = "%(playlist_title,uploader)s/%(title)s.%(ext)s"
        profiles = []
        for url in links:
            if self.picked.get(url):
                # Only the items chosen in the playlist picker, in the playlist's folder.
                args = base + ["--yes-playlist", "--ignore-errors", "--playlist-items", lookup.ranges(self.picked[url])]
                template = folder_template
            elif playlist:
                args, template = base + ["--yes-playlist", "--ignore-errors"], folder_template
            else:
                args, template = base + ["--no-playlist"], "%(title)s.%(ext)s"
            flags = {k: v.get() for k, v in self.quick_flags.items()}
            archive = str(QUICK_ARCHIVE) if self.quick_archive.get() else ""
            profiles.append(Profile("", url, folder, template, archive, subprocess.list2cmdline(args),
                                    cookies=self.quick_cookie_value(), square_art=audio and self.quick_square.get(),
                                    album_tag=bool(self.picked.get(url)) or playlist, **flags))
        for profile in profiles:
            profile.command()
            # Remembered for Recent links, so Download again brings back the same choices.
            self.quick_meta[profile.url] = {"format": QUICK_FORMATS[self.quick_format.current()][0],
                                            "choice": self.quick_format.current(), "playlist": playlist,
                                            "items": self.picked.get(profile.url)}
        self.store_settings(quick_folder=folder, quick_format=self.quick_format.current(), quick_playlist=playlist)
        return profiles

    def quick_download(self):
        if self.busy:
            return
        try:
            profiles = self.quick_profiles()
        except ValueError as exc:
            messagebox.showerror("Quick download", str(exc))
            return
        if not self.enough_space(profiles):
            return
        self.consume_links(profiles)
        if len(profiles) == 1:
            self.start_log("download")
            self.run_profile(profiles[0], "Downloading")
            return
        # Several links run as a queue, ahead of anything already waiting there.
        self.batch.set_items(profiles + self.batch.items)
        self.start_batch()

    def estimate(self, url):
        """Expected download size in bytes for a link in the Links box, if the preview knows it."""
        value = self.previews.get(self.preview_key(url))
        info = value.get("info") if value else None
        if not info:
            return None
        if info["kind"] == "item":
            return info.get("bytes")
        return self.playlist_bytes(url)

    def enough_space(self, profiles):
        need = sum(self.estimate(p.url) or 0 for p in profiles)
        if not need:
            return True
        probe = profiles[0].where()
        while probe and not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            return True
        if need * 1.1 < free:
            return True
        return messagebox.askyesno("Not much space left",
                                   f"This needs about {lookup.human_size(need)}, but only "
                                   f"{lookup.human_size(free)} is free on that drive. Download anyway?")

    def quick_queue(self):
        if self.batch.running:
            messagebox.showinfo("Add to queue", "Wait for the queue to finish, then add more links.")
            return
        try:
            profiles = self.quick_profiles()
        except ValueError as exc:
            messagebox.showerror("Add to queue", str(exc))
            return
        self.consume_links(profiles)
        self.batch.add_items(profiles)
        self.write(f"Added {len(profiles)} link{'s' if len(profiles) != 1 else ''} to the queue")

    def quick_preset(self):
        try:
            profiles = self.quick_profiles()
        except ValueError as exc:
            messagebox.showerror("Save as preset", str(exc))
            return
        if len(profiles) != 1:
            messagebox.showinfo("Save as preset", "Keep just one link to save it as a preset.")
            return
        name = simpledialog.askstring("Save as preset", "Preset name", parent=self.root)
        if not name or not name.strip():
            return
        p = profiles[0]
        p.name, p.archive = name.strip(), "downloaded.txt"
        self.fill(p)
        self.notebook.select(self.preset_tab)
        self.persist()

    # Mini mode --------------------------------------------------------------

    def enter_mini(self):
        if self.mini and self.mini.winfo_exists():
            return
        win = self.mini = tk.Toplevel(self.root)
        win.title(SHORT_NAME)
        win.resizable(False, False)
        win.attributes("-topmost", True)
        width, height = 420, 132
        x = win.winfo_screenwidth() - width - 24
        y = win.winfo_screenheight() - height - 90
        win.geometry(f"{width}x{height}+{x}+{y}")
        frame = ttk.Frame(win, padding=(16, 12))
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        ttk.Label(top, textvariable=self.status, style="Mini.TLabel").pack(side="left")
        ttk.Button(top, text="Expand", command=self.exit_mini).pack(side="right")
        self.mini_bar = ttk.Progressbar(frame, style="Accent.Horizontal.TProgressbar", maximum=1.0)
        self.mini_bar.pack(fill="x", pady=(10, 6))
        self.mini_bar["value"] = self.bar["value"]
        bottom = ttk.Frame(frame)
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.progress_text, style="Muted.TLabel").pack(side="left")
        self.add_stop_pause(bottom)
        self.update_controls()
        win.protocol("WM_DELETE_WINDOW", self.exit_mini)
        win.configure(bg=self.p["surface"])
        theme.title_bar(win, self.p)
        self.root.withdraw()

    def exit_mini(self):
        if self.mini and self.mini.winfo_exists():
            self.stops = [b for b in self.stops if b.winfo_toplevel() is not self.mini]
            self.pauses = [b for b in self.pauses if b.winfo_toplevel() is not self.mini]
            self.mini.destroy()
        self.mini = None
        self.show_window()

    def set_bar(self, value):
        self.bar["value"] = value
        if self.mini and self.mini.winfo_exists():
            self.mini_bar["value"] = value

    def update_controls(self):
        """Stop and Pause follow whether a download process is running."""
        live = any(t["proc"] for t in self.tasks.values())
        for button in self.stops:
            if button.winfo_exists():
                button.configure(state="normal" if live and not self.cancelled else "disabled")
        for button in self.pauses:
            if button.winfo_exists():
                button.configure(state="normal" if live and not self.cancelled else "disabled",
                                 text="▶  Resume" if self.paused else "❚❚  Pause")

    def run_buttons(self):
        return [self.start, self.quick_start, *self.update_buttons]

    # Settings actions ---------------------------------------------------------

    def text_scale_value(self):
        value = self.settings.get("text_scale", 100)
        return value if value in {v for _, v in TEXT_SIZES} else 100

    def change_text_size(self):
        self.store_settings(text_scale=self.text_scale.get())
        if self.busy:
            self.write("The new text size is used the next time DWDS opens.")
        elif messagebox.askyesno("Text size", "Restart DWDS now to use the new text size?"):
            self.restart()

    def parallel(self):
        value = self.settings.get("parallel", 1)
        return value if value in (1, 2, 3) else 1

    def save_speed_limit(self):
        value = self.speed_limit.get().strip().upper().removesuffix("B")
        if value and not re.fullmatch(r"\d+(\.\d+)?[KMG]?", value):
            messagebox.showerror("Speed limit", "Enter a number with K or M after it, like 500K or 2M.")
            self.speed_limit.set(self.settings.get("speed_limit", ""))
            return
        self.speed_limit.set(value)
        if value != self.settings.get("speed_limit", ""):
            self.store_settings(speed_limit=value)

    def toggle_tray_setting(self):
        self.store_settings(close_to_tray=self.close_to_tray.get())
        if self.tray:
            self.tray.show_icon(self.close_to_tray.get() or not self.root.winfo_viewable())

    def toggle_startup(self):
        try:
            integration.set_startup(self.startup.get())
        except OSError as exc:
            messagebox.showerror("Start with Windows", str(exc))
            self.startup.set(integration.startup_state() == "here")

    def show_integration(self):
        state = integration.protocol_state()
        self.browser_note.set({"here": "Set up", "elsewhere": "Set up for another DWDS copy"}.get(state, ""))

    def setup_browser(self):
        try:
            integration.register_protocol()
        except OSError as exc:
            messagebox.showerror("Browser button", str(exc))
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(integration.BOOKMARKLET)
        self.last_clip = integration.BOOKMARKLET  # not a link to auto-paste
        self.show_integration()
        messagebox.showinfo("Browser button",
                            "The button is copied.\n\nIn your browser, add a new bookmark, paste into its address "
                            "(URL) box and name it “Send to DWDS”. Click it on any page to send that page here.\n\n"
                            "The first time, your browser asks to open DWDS. Allow it.")

    def forget_quick_archive(self):
        try:
            count = sum(1 for line in QUICK_ARCHIVE.read_text(encoding="utf-8").splitlines() if line.strip())
        except FileNotFoundError:
            count = 0
        if not count:
            messagebox.showinfo("Forget skipped links", "Quick download hasn't remembered any links yet.")
            return
        if not messagebox.askyesno("Forget skipped links",
                                   f"Forget the {count} item{'s' if count != 1 else ''} Quick download remembers? They'll download again "
                                   "next time, even with Skip links downloaded before turned on."):
            return
        try:
            QUICK_ARCHIVE.unlink()
        except OSError as exc:
            messagebox.showerror("Forget skipped links", str(exc))
            return
        self.write(f"Forgot {count} downloaded item{'s' if count != 1 else ''}")

    def make_portable(self):
        changed = {name: replace(p, folder=portable(p.folder)) for name, p in self.profiles.items()}
        count = sum(changed[name].folder != p.folder for name, p in self.profiles.items())
        if not count:
            messagebox.showinfo("Portable folders", f"Every preset folder on drive {ROOT.drive} is already portable.")
            return
        if not messagebox.askyesno("Portable folders",
                                   f"Store {count} preset folders without the drive letter {ROOT.drive}? They'll keep "
                                   "working if this drive gets a different letter on another computer."):
            return
        try:
            save(changed)
        except OSError as exc:
            messagebox.showerror("Portable folders", str(exc))
            return
        self.profiles = changed
        self.refresh_presets()
        name = self.fields["name"].get().strip()
        if name in changed:
            self.fill(changed[name])
        quick = portable(self.quick_folder.get().strip())
        self.quick_folder.set(quick)
        self.store_settings(quick_folder=quick)
        self.write(f"Made {count} preset folders portable")

    def backup(self):
        path = filedialog.asksaveasfilename(title="Back up everything", defaultextension=".zip",
                                            initialfile=f"dwds-backup-{datetime.now():%Y-%m-%d}.zip",
                                            filetypes=[("Backup", "*.zip")])
        if not path:
            return
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                for f in DATA_FILES:
                    if f.exists():
                        archive.write(f, f.name)
        except OSError as exc:
            messagebox.showerror("Back up everything", str(exc))
            return
        self.write(f"Backed up presets, settings, queue and history • {path}")

    def restore(self):
        if self.busy:
            messagebox.showinfo("Restore", "Wait for the current download to finish first.")
            return
        path = filedialog.askopenfilename(title="Restore a backup", filetypes=[("Backup", "*.zip")])
        if not path:
            return
        known = {f.name: f for f in DATA_FILES}
        try:
            with zipfile.ZipFile(path) as archive:
                contents = {n: archive.read(n) for n in archive.namelist() if n in known}
            for name, data in contents.items():
                if name.endswith(".json"):
                    json.loads(data.decode("utf-8"))
        except (OSError, zipfile.BadZipFile, ValueError) as exc:
            messagebox.showerror("Restore", f"That file isn't a DWDS backup.\n{exc}")
            return
        if not contents:
            messagebox.showerror("Restore", "That file isn't a DWDS backup.")
            return
        if not messagebox.askyesno("Restore", "Replace your presets, settings, queue and history with the backup?"):
            return
        try:
            for name, data in contents.items():
                temp = known[name].with_suffix(".restoring")
                temp.write_bytes(data)
                os.replace(temp, known[name])
        except OSError as exc:
            messagebox.showerror("Restore", str(exc))
            return
        self.settings = load_settings()
        self.profiles = load()
        self.refresh_presets()
        self.batch.restore()
        self.show_history()
        if self.profiles:
            self.fill(next(iter(self.profiles.values())))
        self.apply_theme()
        self.write(f"Restored from {Path(path).name}")
        if messagebox.askyesno("Restore", "Restart DWDS so every setting takes effect?"):
            self.restart()

    def restart(self):
        if self.dwds_installing:
            messagebox.showinfo(APP_NAME, "Wait for the DWDS update to finish.")
            return
        if self.deezer.downloading:
            messagebox.showinfo(APP_NAME, "Wait for the Deezer download to finish before restarting.")
            return
        try:
            subprocess.Popen([sys.executable, "-B", str(ROOT / "studio.pyw"), "--restart"], cwd=ROOT)
        except OSError as exc:
            messagebox.showerror(APP_NAME, str(exc))
            return
        self.shutdown()

    # Tray, browser links and shortcuts ------------------------------------------

    def enable_tray(self):
        try:
            self.tray = tray.MessageWindow(lambda text: self.events.put(("message", text)),
                                           lambda action: self.events.put(("tray", action)),
                                           ROOT / "icon.ico", APP_NAME)
        except Exception as exc:  # The app works without it.
            self.tray = None
            print(f"Tray unavailable: {exc}", file=sys.stderr)
            return
        if self.settings.get("close_to_tray"):
            self.tray.show_icon(True)

    def hide_to_tray(self):
        if self.mini and self.mini.winfo_exists():
            self.exit_mini()
        self.root.withdraw()
        self.tray.show_icon(True)
        if not self.settings.get("tray_told"):
            self.store_settings(tray_told=True)
            notify(SHORT_NAME, f"{SHORT_NAME} is still running. Open it again from the tray icon.")

    def show_window(self):
        if self.mini and self.mini.winfo_exists():
            return
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if self.tray and not self.settings.get("close_to_tray"):
            self.tray.show_icon(False)

    def on_tray(self, action):
        if action == "open":
            self.show_window()
        elif action == "sync":
            self.run_presets_now(list(self.profiles.values()))
        elif action == "paste":
            try:
                links = [u for u in self.root.clipboard_get().split() if is_url(u)]
            except tk.TclError:
                links = []
            if not links:
                notify(SHORT_NAME, "There's no link on the clipboard.")
                return
            for url in links:
                self.add_link(url)
            if self.busy:
                self.quick_queue()
            else:
                self.quick_download()
        elif action == "quit":
            self.quitting = True
            self.show_window()
            self.quit()

    def on_message(self, text):
        """Something another DWDS launch handed over: a browser link, the nightly sync, or 'show'."""
        if text == "--sync-all":
            profiles, full = sync.nightly(self.profiles.values())
            self.write("Nightly sync" + (" (weekly full check)" if full else ""))
            self.run_presets_now(profiles)
            return
        url = integration.parse_link(text) or (text if is_url(text) else None)
        self.show_window()
        if url:
            self.notebook.select(self.quick_tab)
            if self.add_link(url):
                self.write("Added a link from your browser")

    def run_presets_now(self, profiles):
        """Runs presets as a queue without losing what was already waiting there."""
        if not profiles:
            return
        if self.busy:
            notify(SHORT_NAME, "Sync skipped because a download was already running.")
            return
        self.batch_after = list(self.batch.items)
        self.batch.set_items(profiles)
        self.start_batch()

    def bind_shortcuts(self):
        root = self.root
        for i, tab in enumerate(self.notebook.tabs(), 1):
            root.bind(f"<Control-Key-{i}>", lambda e, t=tab: self.notebook.select(t))
        for key in ("<Control-Return>", "<Control-KP_Enter>"):
            root.bind(key, self.shortcut_start)
            self.quick_links.bind(key, self.shortcut_start)  # before the Text inserts a newline
        for key in ("<Control-l>", "<Control-L>"):
            root.bind(key, lambda e: (self.notebook.select(self.quick_tab), self.quick_links.focus_set(), "break")[-1])
        for key in ("<Control-f>", "<Control-F>"):
            root.bind(key, lambda e: self.deezer.query.focus_set()
                      if self.notebook.select() == str(self.deezer) else self.open_search())
        for key in ("<Control-p>", "<Control-P>"):
            root.bind(key, lambda e: self.toggle_pause())
        for key in ("<Control-v>", "<Control-V>"):
            root.bind(key, self.shortcut_paste)

    def shortcut_start(self, event=None):
        tab = self.notebook.select()
        if tab == str(self.quick_tab):
            self.quick_download()
        elif tab == str(self.preset_tab):
            self.download()
        elif tab == str(self.batch):
            self.start_batch()
        elif tab == str(self.deezer):
            self.deezer.download()
        return "break"

    def shortcut_paste(self, event):
        if event.widget.winfo_class() in TEXT_CLASSES:
            return None  # normal paste into the field
        try:
            links = [u for u in self.root.clipboard_get().split() if is_url(u)]
        except tk.TclError:
            links = []
        added = [u for u in links if self.add_link(u)]
        if links:
            self.notebook.select(self.quick_tab)
        if added:
            self.write(f"Added {len(added)} copied link{'s' if len(added) != 1 else ''}")
        return "break"

    # Preset files -----------------------------------------------------------

    def export_presets(self):
        if not self.profiles:
            messagebox.showinfo("Export presets", "There are no presets to export yet.")
            return
        path = filedialog.asksaveasfilename(title="Export presets", defaultextension=".json",
                                            initialfile="dwds-presets.json", filetypes=[("Presets", "*.json")])
        if not path:
            return
        try:
            write_json(Path(path), [asdict(p) for p in self.profiles.values()])
        except OSError as exc:
            messagebox.showerror("Export presets", str(exc))
            return
        self.write(f"Exported {len(self.profiles)} presets • {path}")

    def import_presets(self):
        path = filedialog.askopenfilename(title="Import presets", filetypes=[("Presets", "*.json")])
        if not path:
            return
        try:
            data = read_json(Path(path), [])
            incoming = [Profile.from_dict(item) for item in data if isinstance(item, dict)]
            incoming = [p for p in incoming if isinstance(p.name, str) and p.name.strip()]
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Import presets", f"That file couldn't be read as DWDS presets.\n{exc}")
            return
        if not incoming:
            messagebox.showinfo("Import presets", "That file has no presets.")
            return
        clashes = [p for p in incoming if p.name in self.profiles and self.profiles[p.name] != p]
        replace = bool(clashes) and messagebox.askyesno(
            "Import presets", f"{len(clashes)} imported presets share a name with yours. Replace yours with them?")
        merged = dict(self.profiles)
        added = 0
        for p in incoming:
            if p in clashes and not replace:
                continue
            if p.name in merged and merged[p.name] == p:
                continue
            merged[p.name] = p
            added += 1
        try:
            save(merged)
        except OSError as exc:
            messagebox.showerror("Import presets", str(exc))
            return
        self.profiles = merged
        self.refresh_presets()
        self.write(f"Imported {added} preset{'s' if added != 1 else ''}")

    # What's new -------------------------------------------------------------

    def show_recent(self):
        if self.recent_window and self.recent_window.winfo_exists():
            self.recent_window.destroy()
        win = self.recent_window = tk.Toplevel(self.root)
        win.title("What's new")
        win.geometry("620x420")
        win.transient(self.root)
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        heading = tk.StringVar()
        ttk.Label(top, textvariable=heading, style="Section.TLabel").pack(side="left")
        status = load_status()
        names = [n for n in self.profiles if isinstance(status.get(n), dict) and status[n].get("when")]
        chooser = ttk.Combobox(top, state="readonly", width=30, values=["Last finished run"] + names)
        chooser.current(0)
        chooser.pack(side="right")
        ttk.Label(top, text="Show", style="Muted.TLabel").pack(side="right", padx=(0, 8))
        note = tk.StringVar()
        ttk.Label(frame, textvariable=note, style="Muted.TLabel").pack(anchor="w", pady=(2, 10))
        holder = ttk.Frame(frame)
        holder.pack(fill="both", expand=True)
        box = self.recent_list = tk.Listbox(holder, font=("Segoe UI", 10), exportselection=False)
        scroll = ttk.Scrollbar(holder, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True, ipadx=4, ipady=4)
        files = []

        def show(event=None):
            if chooser.current() <= 0:
                info, source = load_recent(), "From the last finished run"
            else:
                name = chooser.get()
                info, source = load_status().get(name) or {}, f"From {name}'s last run"
            files[:] = [f for f in info.get("files", []) if isinstance(f, str)]
            try:
                when = datetime.fromisoformat(info.get("when")).strftime("%d %b %Y, %H:%M")
            except (TypeError, ValueError):
                when = None
            heading.set(f"{len(files)} new file{'s' if len(files) != 1 else ''}" if when else "Nothing yet")
            note.set(f"{source}, {when}" if when else "Files from your next download will show here.")
            box.delete(0, "end")
            for path in files:
                box.insert("end", f"{Path(path).name}    —  {Path(path).parent}")
            if files:
                box.selection_set(0)
        chooser.bind("<<ComboboxSelected>>", show)
        box.bind("<Double-Button-1>", lambda e: self.open_recent(files))
        bar = ttk.Frame(frame)
        bar.pack(fill="x", pady=(12, 0))
        ttk.Button(bar, text="Open", style="Accent.TButton", command=lambda: self.open_recent(files)).pack(side="left")
        ttk.Button(bar, text="Show in folder", command=lambda: self.open_recent(files, reveal=True)).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
        show()
        self.theme_recent()

    def theme_recent(self):
        self.recent_window.configure(bg=self.p["surface"])
        theme.listbox(self.recent_list, self.p)
        theme.title_bar(self.recent_window, self.p)

    def open_recent(self, files, reveal=False):
        selection = self.recent_list.curselection()
        if not selection:
            return
        path = files[selection[0]]
        if not os.path.exists(path):
            messagebox.showinfo("What's new", "That file has been moved or deleted.", parent=self.recent_window)
            return
        if reveal:
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
        else:
            os.startfile(path)

    # Activity and logs ------------------------------------------------------

    def write(self, line, prefix=None, folder=None, link=None):
        """Adds lines to the activity log. prefix names the download when several run at once;
        file lines become clickable (relative names resolve against folder), as does any link path."""
        self.log.configure(state="normal")
        for part in line.rstrip().splitlines() or [""]:
            tag = log_tag(part) or "plain"
            tags = [tag]
            target = link
            if target is None and tag == "file" and folder and (name := file_in(part)):
                target = Path(folder) / name
            if target:
                key = f"path{len(self.log_paths)}"
                self.log_paths[key] = str(target)
                tags += ["link", key]
            if prefix:
                self.log.insert("end", f"{prefix}  ", (tag, "pre"))
            self.log.insert("end", part + "\n", tuple(tags))
        if int(self.log.index("end-1c").split(".")[0]) > 2000:
            self.log.delete("1.0", "101.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.log_paths.clear()

    def filter_log(self):
        hide = self.errors_only.get()
        for tag in ("plain", "dim", "ok", "hint", "file"):
            self.log.tag_configure(tag, elide=hide)
        self.log.see("end")

    def open_log_link(self, event):
        path = next((self.log_paths[t] for t in self.log.tag_names(f"@{event.x},{event.y}") if t in self.log_paths),
                    None)
        if not path:
            return
        if os.path.isfile(path):
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
        elif os.path.isdir(path):
            os.startfile(path)
        else:
            self.write("That file has been moved or deleted.")

    def open_log(self, folder=False):
        try:
            if folder:
                self.run_log.directory.mkdir(parents=True, exist_ok=True)
            os.startfile(self.run_log.directory if folder else self.run_log.path)
        except OSError as exc:
            messagebox.showerror("Open log", str(exc))

    def start_log(self, kind):
        self.open_log_button.configure(state="disabled")
        try:
            self.run_log.start(kind)
        except OSError as exc:
            self.write(f"Could not create the run log: {exc}")
        else:
            self.open_log_button.configure(state="normal")

    def record(self, message, tid=None, label=None, link=None):
        task = self.tasks.get(tid)
        profile = task["profile"] if task else None
        if profile and not label:
            label = profile.label
        several = len(self.tasks) > 1 or (self.batch.running and self.parallel() > 1)
        folder = str(profile.where()) if profile and profile.folder else None
        self.write(message, prefix=label if several and label else None, folder=folder, link=link)
        try:
            self.run_log.record(message)
        except OSError as exc:
            self.finish_log()
            self.write(f"Run log interrupted: {exc}")

    def finish_log(self):
        try:
            self.run_log.close()
        except OSError as exc:
            self.write(f"Could not finish the run log: {exc}")

    @staticmethod
    def task_fraction(state):
        if state.get("count"):
            return (state["item"] - 1 + (state.get("fraction") or 0)) / state["count"]
        return state.get("fraction") or 0

    def show_progress(self):
        states = [t["progress"] for t in self.tasks.values() if t["progress"]]
        if not states:
            return
        if len(self.tasks) > 1:
            self.set_bar(sum(self.task_fraction(s) for s in states) / len(self.tasks))
            speed = sum(s.get("speed") or 0 for s in states)
            text = f"{len(self.tasks)} downloads at once"
            self.progress_text.set(text + (f"  •  {human_speed(speed)}" if speed else ""))
            return
        state = states[0]
        item, count, fraction = state.get("item"), state.get("count"), state.get("fraction")
        speed, eta = state.get("speed"), state.get("eta")
        parts = []
        if count:
            parts.append(f"Track {item} of {count}")
        if count or fraction is not None:
            self.set_bar(self.task_fraction(state))
        if fraction is not None:
            parts.append(f"{fraction:.0%}")
        if speed:
            parts.append(human_speed(speed))
        if eta is not None and fraction is not None and fraction < 1:
            parts.append(f"{int(eta) // 60}:{int(eta) % 60:02d} left")
        self.progress_text.set("  •  ".join(parts))

    def reset_progress(self):
        self.set_bar(0)
        self.progress_text.set("")

    def announce(self, title, text, open_path=None):
        if self.root.focus_displayof() is None:
            notify(title, text, open_path)

    def remember(self, files):
        try:
            save_recent(files, datetime.now().isoformat(timespec="seconds"))
        except OSError as exc:
            self.write(f"Couldn't save the What's new list: {exc}")

    def deezer_account(self, text, image, warn):
        """Shows the Deezer sign-in (name and plan, or signed out) in the sidebar and on Settings."""
        self.deezer_account_state = (text, image, warn)
        if hasattr(self, "sidebar"):
            self.sidebar.set_account(text, image, warn)
        if hasattr(self, "deezer_signin_button"):
            name = text.split("\n")[0]
            self.deezer_signin_button.configure(
                text=f"Deezer sign-in: {name}…" if self.deezer.account_info else "Deezer sign-in…")

    def deezer_finished(self, files, folder, message, ok):
        """Deezer downloads report like presets: a log line that opens the folder, What's new, a notification."""
        self.write(message, link=folder if files else None)
        if files:
            self.remember(files)
            self.folder_sizes.pop(folder, None)
        self.announce(f"{SHORT_NAME} Deezer download finished", message, folder if files else None)

    # Running ----------------------------------------------------------------

    @property
    def busy(self):
        return bool(self.tasks)

    def set_status(self, text, state="busy"):
        self.status.set(text)
        self.pill_state = state
        bg, fg = {"busy": (self.p["accent"], self.p["accent_ink"]),
                  "problem": (self.p["log_warn"], theme.on_color(self.p["log_warn"]))}.get(
            state, (self.p["pill"], self.p["header_fg"]))
        self.status_pill.configure(bg=bg, fg=fg)
        if self.tray:
            self.tray.set_tip(f"{SHORT_NAME} • {text}")

    def run(self, status, action, profile=None):
        """Runs action(log, tid) on a worker thread as a new task and returns its id."""
        self.task_ids += 1
        tid = self.task_ids
        if not self.tasks:
            self.cancelled = False
            self.paused = False
            self.batch.locked = True
            self.batch.controls()
            self.reset_progress()
            for button in self.run_buttons():
                button.configure(state="disabled")
        self.tasks[tid] = {"profile": profile, "proc": None, "progress": None}
        self.set_status(status)
        self.record(status)

        def worker():
            try:
                outcome = action(lambda msg: self.events.put(("log", (tid, msg))), tid)
            except Exception as exc:
                self.events.put(("log", (tid, f"ERROR: {exc}")))
                outcome = "Failed"
            self.events.put(("done", (tid, outcome)))
        threading.Thread(target=worker, daemon=True).start()
        return tid

    def download(self, p=None, status="Downloading", extra=()):
        p = p or self.profile()
        try:
            p.command()
        except ValueError as exc:
            messagebox.showerror("Download", str(exc))
            return
        if not self.busy:
            self.start_log("download")
            self.run_profile(p, status, extra)

    def sync_all(self):
        if self.busy or not self.profiles:
            return
        group = self.batch.chosen_group()
        profiles = [p for p in self.profiles.values() if not group or p.group == group]
        if not profiles:
            return
        if self.batch.items and not messagebox.askyesno(
                "Sync presets", "Replace the current run order with these presets?"):
            return
        self.batch.set_items(profiles)
        self.start_batch()

    def start_batch(self):
        if self.busy or not self.batch.items:
            return
        self.start_log("queue")
        self.batch.running = True
        self.batch.failed = []
        self.batch_total = len(self.batch.items)
        self.batch_started = 0
        self.batch_errors = 0
        self.batch_files = []
        self.batch_folders = set()
        self.batch.clear_summary()
        self.fill_batch()

    def fill_batch(self):
        """Starts queue items until the Settings › Downloads limit of parallel downloads is reached."""
        while self.batch.items and not self.cancelled and len(self.tasks) < self.parallel():
            if is_youtube_url(self.batch.items[0].url) and any(
                    t["profile"] and is_youtube_url(t["profile"].url) for t in self.tasks.values()):
                break
            p = self.batch.take()
            if self.batch.full.get() and p.fast_sync:
                p = replace(p, fast_sync=False)
            self.batch_started += 1
            self.run_profile(p, f"Queue {self.batch_started}/{self.batch_total} • {p.label}")

    def run_profile(self, p, status, more=()):
        extra = runner.global_args(self.settings) + list(more)
        retry = self.settings.get("retry", True)

        def job(log, tid):
            return runner.run_with_retry(p, log, progress=lambda **state: self.events.put(("progress", (tid, state))),
                                         started=lambda proc: self.events.put(("process", (tid, proc))),
                                         extra=extra, retry=retry, stopped=lambda: self.cancelled)
        self.run(status, job, p)

    def begin_update(self, names):
        if self.busy:
            return
        self.start_log("update")

        def job(log, tid):
            log("Updating: " + ", ".join(names))
            update(names, log)
            self.read_versions()
            return "Update complete"
        self.run("Updating tools", job)

    def cancel(self):
        if not self.busy or all(t["profile"] is None for t in self.tasks.values()):
            return  # tool updates can't be stopped part way
        if self.paused:
            self.toggle_pause()
        self.cancelled = True
        self.set_status("Stopping…")
        for task in self.tasks.values():
            procutil.kill_tree(task["proc"])
        self.update_controls()

    def toggle_pause(self):
        live = [t["proc"] for t in self.tasks.values() if t["proc"] and t["proc"].poll() is None]
        if not live and not self.paused:
            return
        self.paused = not self.paused
        for proc in live:
            try:
                procutil.set_paused(proc.pid, self.paused)
            except OSError:
                pass
        if self.paused:
            self.resume_status = self.status.get()
            self.set_status("Paused", "problem")
            self.progress_text.set("Paused")
        else:
            self.set_status(getattr(self, "resume_status", "Downloading"))
        self.update_controls()

    def poll(self):
        progress = False
        for _ in range(200):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                tid, message = value
                self.record(message, tid)
            elif kind == "progress":
                tid, state = value
                if tid in self.tasks and not self.paused:
                    self.tasks[tid]["progress"] = state
                    progress = True
            elif kind == "versions":
                text, self.installed_ytdlp, self.installed_deno = value
                self.versions.set(text)
                if "missing" in text and not getattr(self, "told_missing", False):
                    self.told_missing = True  # first run of a fresh copy: the tools aren't installed yet
                    self.write("yt-dlp or FFmpeg isn't installed yet. Open Tools and choose Update both to "
                               "install them (Deezer downloads don't need them).", link=None)
                self.show_update()
            elif kind == "dwds_progress":
                self.dwds_status.configure(text=value)
            elif kind == "dwds_failed":
                self.dwds_failed(value)
            elif kind == "dwds_ready":
                if self.busy or self.batch.running or self.deezer.downloading:
                    shutil.rmtree(value, ignore_errors=True)
                    self.dwds_failed("Wait for downloads and tool updates to finish.")
                    continue
                try:
                    app_update.start_helper(value)
                except OSError as exc:
                    self.dwds_failed(str(exc))
                else:
                    self.shutdown()
                    return
            elif kind == "latest_dwds":
                self.dwds_checked(value)
            elif kind == "latest":
                self.latest_ytdlp = value
                self.store_settings(latest_ytdlp=value, update_checked=datetime.now().isoformat(timespec="seconds"))
                if self.show_update():
                    self.write(f"yt-dlp {value} is available. Install it from the Tools tab.")
            elif kind == "link_check":
                self.link_checked(*value)
            elif kind == "latest_deno":
                self.store_settings(latest_deno=value)
                self.show_update()
            elif kind == "schedule":
                self.show_schedule(value)
            elif kind == "drop":
                self.dropped(value)
            elif kind == "entries":
                key, loaded = value
                self.playlists[key] = loaded if loaded else False
                if self.picker and self.picker["win"].winfo_exists() and \
                        (self.picker_url(), self.picker["cookies"]) == key:
                    self.picker_load()
                self.refresh_preview()
            elif kind == "preview":
                key, result = value
                self.previews[key] = result
                self.refresh_preview()
            elif kind == "thumb":
                self.thumb_loaded(*value)
            elif kind == "search":
                self.search_results(*value)
            elif kind == "folder_size":
                key, size = value
                self.folder_sizes[key] = size
                self.show_preset_status()
            elif kind == "message":
                self.on_message(value)
            elif kind == "tray":
                self.on_tray(value)
            elif kind == "process":
                tid, proc = value
                if tid in self.tasks:
                    self.tasks[tid]["proc"] = proc
                    if self.cancelled:
                        procutil.kill_tree(proc)
                    elif self.paused:
                        procutil.set_paused(proc.pid, True)
                    self.update_controls()
            elif kind == "done":
                tid, outcome = value
                self.finish_task(tid, outcome)
                if self.closing and not self.busy:
                    self.shutdown()
                    return
        if progress:
            self.show_progress()
        self.root.after(60, self.poll)

    def finish_task(self, tid, value):
        task = self.tasks.pop(tid, None)
        p = task["profile"] if task else None
        label = p.label if p else None
        stopped = self.cancelled
        files, folder = [], None
        if isinstance(value, runner.Result):
            value.stopped = stopped
            for hint in value.hints:
                self.record(hint, label=label)
            ok, files, folder = value.ok, value.new, value.folder
            outcome = ("Done • " if ok else "Finished with errors • ") + value.summary()
        else:
            ok, outcome = value != "Failed", value
        status = "Stopped" if stopped else outcome
        problem = stopped or not ok
        if p is not None and not p.name and not stopped:
            self.remember_link(p, ok)
        if p is not None and p.name and isinstance(value, runner.Result) and not stopped:
            try:
                save_status(p.name, value, datetime.now().isoformat(timespec="seconds"))
            except OSError as exc:
                self.write(f"Couldn't save the preset's last run: {exc}")
            self.folder_sizes.pop(folder, None)
        # "Done" lines open the folder the files went to.
        self.record(status, label=label, link=folder if files and not stopped else None)
        if self.batch.running and p is not None:
            if stopped:
                self.batch.add_result(p.label, "", "", "Stopped", "warn")
                self.batch.push_front(p)
            elif isinstance(value, runner.Result):
                detail = "Done" if ok else f"{len(value.errors) or 1} failed"
                if value.rate_limited:
                    detail = "YouTube rate limit"
                self.batch.add_result(p.label, len(value.new), value.archived, detail, "ok" if ok else "error")
            else:
                self.batch.add_result(p.label, "", "", "Failed", "error")
            if not stopped:
                self.batch_files += files
                if files and folder:
                    self.batch_folders.add(folder)
                if not ok:
                    self.batch_errors += 1
                    self.batch.failed.append(p)
            self.fill_batch()
            if self.tasks:
                self.refresh_presets()
                self.update_controls()
                return
            self.batch.running = False
            problem = stopped or self.batch_errors > 0
            if stopped:
                status = f"Queue stopped • {len(self.batch.items)} remaining"
                self.batch.summary_note.set("Stopped")
            else:
                status = (f"Queue finished • {self.batch_total - self.batch_errors} completed, "
                          f"{self.batch_errors} with errors, {len(self.batch_files)} new files")
                self.remember(self.batch_files)
                self.batch.summary_note.set(datetime.now().strftime("Finished %d %b, %H:%M"))
                folders = self.batch_folders
                self.announce(f"{SHORT_NAME} queue finished", status, next(iter(folders)) if len(folders) == 1 else None)
            self.record(status)
            if self.batch_after:
                # Put back what was waiting before a tray or nightly sync took over the queue.
                self.batch.set_items(self.batch.items + self.batch_after)
                self.batch_after = []
        elif p is not None and not stopped:
            self.remember(files)
            self.announce(f"{SHORT_NAME} download finished", status, folder if files else None)
        if self.tasks:
            return
        self.paused = False
        self.update_controls()
        for button in self.run_buttons():
            button.configure(state="normal")
        self.reset_progress()
        self.finish_log()
        self.batch.locked = False
        self.batch.controls()
        self.refresh_presets()
        self.show_preset_status(count=True)
        self.set_status(status, "problem" if problem else "idle")
        if value == "Update complete":
            self.show_update()

    def close(self):
        if self.tray and self.settings.get("close_to_tray") and not self.quitting:
            self.hide_to_tray()
            return
        self.quit()

    def quit(self):
        self.quitting = False
        if self.dwds_installing:
            messagebox.showinfo(APP_NAME, "Wait for the DWDS update to finish.")
        elif self.deezer.downloading:
            messagebox.showinfo(APP_NAME, "Wait for the Deezer download to finish before closing.")
        elif not self.busy:
            self.shutdown()
        elif any(t["profile"] is None for t in self.tasks.values()):
            messagebox.showinfo(APP_NAME, "Wait for the tool update to finish before closing.")
        elif messagebox.askyesno(APP_NAME, "Stop the downloads and close?"):
            self.closing = True
            self.cancel()

    def shutdown(self):
        if self.drop_target:
            self.drop_target.revoke()
        if self.tray:
            self.tray.close()
            self.tray = None
        self.root.destroy()


def main():
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    args = sys.argv[1:]
    update_token = os.environ.pop(app_update.TOKEN, None)
    mutex = kernel.CreateMutexW(None, False, "Local\\DWDS")  # held until exit
    already_open = kernel.GetLastError() == 183
    if "--restart" in args:
        # The previous window is closing: wait for it to let go.
        for _ in range(50):
            if not already_open:
                break
            kernel.CloseHandle(ctypes.c_void_p(mutex))
            time.sleep(0.2)
            mutex = kernel.CreateMutexW(None, False, "Local\\DWDS")
            already_open = kernel.GetLastError() == 183
    link = next((a for a in args if a.lower().startswith("dwds:")), None)
    if "--sync-all" in args:
        if already_open:
            # Let the open window run it, so nothing downloads twice.
            if not tray.send("--sync-all"):
                notify(SHORT_NAME, f"Nightly sync skipped because {SHORT_NAME} was busy.")
            return 0
        return sync.sync_all()
    if already_open and not update_token:
        if tray.send(link or "--show") or "--tray" in args:
            return 0
        window = tk.Tk()
        window.withdraw()
        messagebox.showinfo(APP_NAME, f"{APP_NAME} is already open.")
        window.destroy()
        return 0
    window = tk.Tk()
    try:
        studio = Studio(window)
        if update_token:
            window.update_idletasks()
            app_update.confirm_start(ROOT, update_token, DWDS_VERSION)
    except Exception as exc:
        if update_token:
            window.destroy()
            return 1
        window.withdraw()
        messagebox.showerror(APP_NAME, str(exc))
        window.destroy()
        return 1
    if "--tray" in args and studio.tray:
        studio.hide_to_tray()
    if link:
        studio.events.put(("message", link))
    window.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
