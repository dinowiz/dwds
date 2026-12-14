import base64
from collections import OrderedDict, deque
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import webbrowser
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk
from urllib.parse import urlencode
from urllib.request import urlopen

import preview
import theme
from album_grid import AlbumGrid
from deezer_account import AccountDialog, account, discard_expired, saved_arl, test_arl, tier
from profiles import LOGS, MEDIA, ROOT, resolve, safe_name
from run_log import RunLog
from updates import deezer_tool


CATEGORIES = {"Tracks": "track", "Albums": "album", "Artists": "artist", "Playlists": "playlist"}

# GoFi quality flag for each choice. GoFi drops to a lower quality when the chosen one is missing.
QUALITIES = (("MP3 • 320 kbps", "320"), ("FLAC • lossless", "flac"), ("MP3 • 128 kbps", "128"))

# How files are named and foldered, in GoFi's saveLayout placeholders. "Artist - Title" matches what
# yt-dlp writes for SoundCloud/YouTube, and {NO_TRACK_NUMBER} stops GoFi adding "01 - " in front.
SONG = "{NO_TRACK_NUMBER}{ART_NAME} - {SNG_TITLE}"
# deemix-style templates: singles "%artist% - %title%" in the main folder; albums in "%artist% - %album%"
# with CD subfolders and "%title%" files; playlists in "%playlist%" with "%artist% - %title%" files.
DEEMIX_ALBUM = "{ART_NAME} - {ALB_TITLE}/{DISK_FOLDER}/{NO_TRACK_NUMBER}{SNG_TITLE}"
LAYOUTS = (
    ("deemix style", {
        "track": SONG, "album": DEEMIX_ALBUM, "artist": DEEMIX_ALBUM, "playlist": "{TITLE}/" + SONG}, "embed"),
    ("Album/playlist folder • Artist - Title", {
        "track": SONG, "album": "{ALB_TITLE}/" + SONG, "artist": "{ART_NAME}/{ALB_TITLE}/" + SONG,
        "playlist": "{TITLE}/" + SONG}, "embed"),
    ("No folders • Artist - Title", {"track": SONG, "album": SONG, "artist": SONG, "playlist": SONG}, "embed"),
    ("Library • Artist / Album / 01 Title", {
        "track": "{ART_NAME}/{ALB_TITLE}/{SNG_TITLE}", "album": "{ART_NAME}/{ALB_TITLE}/{SNG_TITLE}",
        "artist": "{ART_NAME}/{ALB_TITLE}/{SNG_TITLE}", "playlist": "{TITLE}/" + SONG}, "both"),
)
# Embedded cover size per quality. GoFi's 500px default is smaller than yt-dlp thumbnails.
COVER_SIZE = {"128": 1000, "320": 1000, "flac": 1400}
ARCHIVE = "downloaded.txt"  # same name and "site id" line format as yt-dlp's --download-archive
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
LOWERED = re.compile(r"Used (\S+?)(?:kbps)? as other formats were unavailable", re.I)
HAVE = "✓"
PROGRESS = re.compile(r"\d+(?:\.\d+)?\s*%|\(\d+/\d+\).*\|")
BANNER = tuple("─━│┃╭╮╰╯┌┐└┘═║╔╗╚╝")  # GoFi's boxed header


def api(path):
    with urlopen(f"https://api.deezer.com/{path}", timeout=12) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError("Invalid catalog response")
    return payload


def art(cover, size):
    """A Deezer cover as a PNG of size×size pixels (Deezer's image server resizes and converts on request)."""
    if not isinstance(cover, str) or not cover.startswith("https://") or ".dzcdn.net/images/" not in cover:
        return ""
    return re.sub(r"/\d+x\d+-", f"/{size}x{size}-", cover).rsplit(".", 1)[0] + ".png"


@dataclass(frozen=True)
class Entry:
    kind: str
    identifier: int
    title: str
    cover: str = ""

    @property
    def url(self):
        return f"https://www.deezer.com/{self.kind}/{self.identifier}"


@dataclass(frozen=True)
class Result:
    entry: Entry
    credit: str = ""
    artist: Entry | None = None
    album: Entry | None = None
    clip: str = ""
    release: str = ""
    record_type: str = ""


@dataclass
class View:
    collection: Result | None
    rows: dict[str, Result]
    selection: tuple[str, ...]
    focus: str
    scroll: float
    status: str
    offset: int
    more: bool
    section: str
    grid: bool
    retry: bool


def entry_for(kind, item):
    if not isinstance(item, dict):
        return None
    identifier = item.get("id")
    title = item.get("name" if kind == "artist" else "title")
    if type(identifier) is not int or identifier <= 0 or not isinstance(title, str) or not title:
        return None
    return Entry(kind, identifier, title, item.get("cover_medium") or item.get("picture_medium") or "")


def catalog_page(path, kind, parent=None):
    payload = api(path)
    if not isinstance(payload.get("data"), list):
        raise ValueError("Invalid catalog response")
    rows = []
    for item in payload["data"]:
        entry = entry_for(kind, item)
        if not entry:
            continue
        artist = entry_for("artist", item.get("artist")) if kind != "playlist" else None
        album = entry_for("album", item.get("album"))
        # Artist releases omit the artist and album tracks omit their album.
        if parent and parent.kind == "artist" and kind == "album":
            artist = artist or parent
        if parent and parent.kind == "album":
            album = album or parent
        credit = item.get("user" if kind == "playlist" else "artist")
        name = credit.get("name", "") if isinstance(credit, dict) else ""
        release = " · ".join(filter(None, (str(item.get("release_date") or "")[:4],
                                           ("EP" if item.get("record_type") == "ep" else str(item.get("record_type") or "").capitalize()))))
        rows.append(Result(entry, name or (artist.title if artist else ""), artist, album,
                           item.get("preview") if isinstance(item.get("preview"), str) else "", release,
                           str(item.get("record_type") or "").lower()))
    return rows, len(payload["data"]) if payload.get("next") else 0


def preview_url(url):
    """The clip to play for a link: the track's own, or the first track of an album, playlist or artist."""
    kind, identifier = url.rstrip("/").split("/")[-2:]
    path = f"artist/{identifier}/top?limit=1" if kind == "artist" else f"{kind}/{identifier}/tracks?limit=1"
    data = api(path).get("data") or [{}]
    clip = data[0].get("preview") if isinstance(data[0], dict) else ""
    return clip if isinstance(clip, str) else ""


def items(path):
    """Every item on a paged catalog list."""
    found, index = [], 0
    while True:
        joiner = "&" if "?" in path else "?"
        payload = api(f"{path}{joiner}limit=100&index={index}")
        data = payload.get("data")
        if not isinstance(data, list):
            raise ValueError("Invalid catalog response")
        found += [item for item in data if isinstance(item, dict) and type(item.get("id")) is int]
        if not payload.get("next") or not data:
            return found
        index += len(data)


def song(item):
    artist = item.get("artist") if isinstance(item.get("artist"), dict) else {}
    return {"id": item["id"], "artist": str(artist.get("name") or ""), "title": str(item.get("title") or ""),
            "short": str(item.get("title_short") or "")}


def tracks(url):
    """The tracks a Deezer link downloads, with the names used to spot copies already on disk."""
    kind, identifier = url.rstrip("/").split("/")[-2:]
    if kind == "track":
        return [song(api(f"track/{identifier}"))]
    if kind == "artist":
        return [song(t) for album in items(f"artist/{identifier}/albums")
                for t in items(f"album/{album['id']}/tracks")]
    return [song(t) for t in items(f"{kind}/{identifier}/tracks")]


FEATURING = re.compile(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\b\.?[^\)\]]*[\)\]]|\s+(?:feat|ft)\.?\s.*$", re.I)
NUMBERED = re.compile(r"^\d{1,3}\s*[-.]\s*")
DISC = re.compile(r"(?i)^(?:cd|disc|disk)\s*\d+$")
AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac"}


def key(text):
    """Compares names the way filenames mangle them: no case, punctuation, or "(feat. …)"."""
    return "".join(c for c in FEATURING.sub("", text).casefold() if c.isalnum())


def library(folder):
    """(artist, title) → file for every song in the folder, from either naming your library uses:
    'Artist - Title.mp3' anywhere, or 'Title.mp3' inside an 'Artist - Album' folder (or its CD folder)."""
    index = {}
    for path in folder.rglob("*"):
        if path.suffix.lower() not in AUDIO:
            continue
        stem = path.stem
        if " - " in stem:
            artist, title = stem.split(" - ", 1)
            index.setdefault((key(artist), key(title)), path)
        album = path.parent.parent if DISC.match(path.parent.name) else path.parent
        title = key(NUMBERED.sub("", stem))
        if album != folder and " - " in album.name:
            index.setdefault((key(album.name.split(" - ", 1)[0]), title), path)
        elif album != folder and album.parent != folder:  # Library layout: Artist\Album\03 Title
            index.setdefault((key(album.parent.name), title), path)
    return index


def owned(track, index):
    artist = key(track["artist"])
    for title in (track["title"], track["short"]):
        if title and (found := index.get((artist, key(title)))):
            return found
    return None


def read_archive(folder):
    try:
        lines = (folder / ARCHIVE).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return set()
    return {int(parts[1]) for parts in map(str.split, lines)
            if len(parts) == 2 and parts[0] == "deezer" and parts[1].isdigit()}


def add_to_archive(folder, numbers):
    if numbers:
        with (folder / ARCHIVE).open("a", encoding="utf-8") as archive:
            archive.writelines(f"deezer {n}\n" for n in numbers)


def media_files(folder):
    found = {}
    for path in folder.rglob("*"):
        if path.suffix.lower() in MEDIA:
            try:
                found[path] = path.stat().st_mtime
            except OSError:
                pass
    return found


def literal(text):
    """A folder name GoFi won't read as a {placeholder}."""
    return safe_name(text).replace("{", "(").replace("}", ")")


class Pills(ttk.Frame):
    """Segmented filter buttons with the small part of the Combobox API the tab uses."""

    def __init__(self, parent, values, command):
        super().__init__(parent)
        self.values = list(values)
        self.var = tk.StringVar(value=self.values[0])
        self.buttons = [ttk.Radiobutton(self, text=v, value=v, variable=self.var, style="Pill.TRadiobutton",
                                        command=command, takefocus=True) for v in self.values]
        for button in self.buttons:
            button.pack(side="left", padx=(0, 4))

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set(value)

    def current(self, index=None):
        if index is None:
            return self.values.index(self.var.get())
        self.var.set(self.values[index])

    def state(self, statespec=None):
        for button in self.buttons:
            button.state(statespec or [])
        return ()


CARD = "__card__"  # stands for the collection header in the cover-art queue


class DeezerTab(ttk.Frame):
    def __init__(self, parent, settings=None, store=lambda **_: None, log=lambda line: None,
                 finished=lambda files, folder, message, ok: None, on_account=lambda text, image, warn: None,
                 player_parent=None):
        super().__init__(parent, padding=(14, 10))
        self.on_account = on_account
        self.account_info = None    # dict from deezer_account.account(), None when signed out
        self.account_image = None
        self.settings = settings if settings is not None else {}
        self.store = store
        self.log = log
        self.finished = finished
        # Search row: query, Search, Sign-in.
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        self.history = deque(maxlen=40)
        self.future = deque(maxlen=40)
        self.back = ttk.Button(bar, text="← Back", width=0, command=self.restore)
        self.back.pack(side="left", padx=(0, 3))
        self.forward = ttk.Button(bar, text="Forward →", width=0, command=self.forward_view)
        self.forward.pack(side="left", padx=(0, 6))
        self.recent = ttk.Menubutton(bar, text="Recent")
        self.recent_menu = tk.Menu(self.recent, tearoff=False)
        self.recent.configure(menu=self.recent_menu)
        self.recent.pack(side="left", padx=(0, 6))
        saved = self.settings.get("deezer_searches", [])
        self.searches = [pair for pair in saved if isinstance(pair, list) and len(pair) == 2
                         and isinstance(pair[0], str) and pair[0] in CATEGORIES
                         and isinstance(pair[1], str)] if isinstance(saved, list) else []
        self.refresh_recent()
        self.query = ttk.Entry(bar, width=8, font=("Segoe UI", 11))
        self.query.pack(side="left", fill="x", expand=True, ipady=2)
        self.submit = ttk.Button(bar, text="Search", width=0, style="Accent.TButton", command=self.search)
        self.submit.pack(side="left", padx=(8, 0))
        # Who's signed in: avatar, name and plan. Opens the sign-in dialog.
        self.account_button = ttk.Button(bar, text="Sign in", compound="left", command=self.manage_account)
        self.account_button.pack(side="left", padx=(6, 0))
        self.query.bind("<Return>", lambda e: self.search())
        # Filter pills, with the status text on the right.
        filters = ttk.Frame(self)
        filters.pack(fill="x", pady=(7, 6))
        self.category = Pills(filters, CATEGORIES, self.search)
        self.category.pack(side="left")
        self.status = ttk.Label(filters, text="Search for a song, album, artist or playlist.", style="Small.TLabel")
        self.status.pack(side="right", padx=(6, 0))
        self.selection_bar = ttk.Frame(self, style="Card.TFrame", padding=(8, 5))
        self.grid_mode = self.settings.get("deezer_grid", True)
        self.layout_toggle = ttk.Button(filters, width=0, command=self.toggle_grid)
        self.sections = Pills(self, ("All releases", "Top tracks", "Albums", "Singles", "EPs"), self.change_section)
        self.section = "All releases"
        self.artist_cache = OrderedDict()
        self.retry = False
        self.empty_cover = tk.PhotoImage(master=self, width=56, height=56)
        self.card_cover = ttk.Label(self.selection_bar, style="Card.TLabel")
        self.card_cover.pack(side="left", padx=(0, 10))
        self.more = ttk.Button(self.selection_bar, width=0, command=self.load_page)
        self.selection_tools = ttk.Frame(self.selection_bar, style="Card.TFrame")
        for label, action in (("Select missing", self.select_missing), ("All", self.select_shown),
                              ("Clear", lambda: self.table.selection_remove(*self.table.selection()))):
            ttk.Button(self.selection_tools, text=label, width=0, command=action).pack(side="left", padx=2)
        info = ttk.Frame(self.selection_bar, style="Card.TFrame")
        info.pack(side="left", fill="x", expand=True)
        self.card_title = ttk.Label(info, style="CardTitle.TLabel")
        self.card_title.pack(anchor="w")
        self.card_artist = ttk.Button(info, style="Link.TButton", width=0)
        self.card_sub = ttk.Label(info, style="CardSmall.TLabel")
        self.card_sub.pack(anchor="w")
        # Results: cover art in the tree column, then ✓, title, artist, album.
        area = ttk.Frame(self)
        self.area = area
        self.table = ttk.Treeview(area, columns=("have", "title", "artist", "album"), show="tree headings",
                                  selectmode="browse", height=5, style="Art.Treeview")
        self.table.column("#0", width=58, minwidth=58, stretch=False, anchor="center")
        self.table.heading("have", text=HAVE)
        self.table.column("have", width=34, minwidth=34, stretch=False, anchor="center")
        for key, label, width in (("title", "Title", 240), ("artist", "Artist", 160), ("album", "Album", 180)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=70)
        self.scroll = scroll = ttk.Scrollbar(area, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Configure>", lambda e: self.fit_columns(), add="+")
        # Everything under the list is packed from the bottom up before the list itself, so a short
        # window shrinks the list rather than pushing these out of sight.
        self.download_status = ttk.Label(self, style="Small.TLabel")
        self.build_player(player_parent)
        actions = ttk.Frame(self)
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.actions = actions
        self.build_options()
        area.pack(fill="both", expand=True)
        self.preview_button = ttk.Button(actions, text="▶ Preview", command=self.toggle_preview, width=10)
        self.preview_button.pack(side="left", padx=(0, 8))
        self.open_button = ttk.Button(actions, text="Open on Deezer", command=self.open, state="disabled")
        self.copy_button = ttk.Button(actions, text="Copy link", width=0, command=self.copy, state="disabled")
        self.open_button.pack(side="left")
        self.copy_button.pack(side="left", padx=8)
        self.tracks_button = ttk.Button(actions, text="View tracks", command=self.browse)
        self.download_button = ttk.Button(actions, text="Download", style="Accent.TButton", command=self.download)
        self.download_button.pack(side="right")
        self.stop_button = ttk.Button(actions, text="Stop", width=0, command=self.stop)
        self.table.bind("<<TreeviewSelect>>", lambda e: self.update_actions())
        self.table.bind("<Return>", lambda e: self.activate())
        for key in ("<BackSpace>", "<Alt-Left>", "<Escape>"):  # leave an album or playlist
            self.table.bind(key, lambda e: (self.restore(), "break")[-1])
        self.table.bind("<space>", lambda e: (self.toggle_preview(), "break")[-1])
        self.bind("<Destroy>", lambda e: self.player.stop() if e.widget is self else None)
        self.followed_link = False
        self.table.bind("<Button-1>", self.follow_cell)
        self.table.bind("<Motion>", self.hover_cell)
        self.table.bind("<Leave>", lambda e: self.table.configure(cursor=""))
        self.table.bind("<Double-1>", self.double_click)
        self.table.bind("<Alt-a>", lambda e: self.open_artist())
        self.table.bind("<Alt-l>", lambda e: self.open_album())
        self.rows = {}
        self.grid_view = AlbumGrid(area, self.table, self.show_art, self.navigate)
        for sequence, action in (("<Return>", self.activate), ("<BackSpace>", self.restore),
                                 ("<Alt-Left>", self.restore), ("<Escape>", self.restore),
                                 ("<space>", self.toggle_preview), ("<Alt-a>", self.open_artist)):
            self.grid_view.canvas.bind(sequence, lambda e, run=action: (run(), "break")[-1])
        for widget in (self.table, self.grid_view.canvas):
            widget.bind("<Alt-Right>", lambda e: self.forward_view())
        self.offset = 0
        self.art_cache = {}         # png url -> PhotoImage, None if it failed
        self.art_waiting = {}       # png url -> rows (or CARD) waiting for it
        self.art_jobs = queue.PriorityQueue()
        self.art_order = 0
        self.art_page = 0
        self.grid_cache = OrderedDict()
        self.art_done = queue.SimpleQueue()
        for _ in range(4):
            threading.Thread(target=self.art_worker, daemon=True).start()
        self.player = preview.Player()
        self.playing = None
        self.playlist = []
        self.play_index = 0
        self.player_art = ""
        self.preview_timer = None
        self.clip_results = queue.SimpleQueue()
        self.after(100, self.preview_loaded)
        self.responses = queue.SimpleQueue()
        self.collection = None
        self.album_view = False
        self.downloading = False
        self.proc = None
        self.stopping = False
        self.session = None
        self.account_dialog = None
        self.index: tuple[Path, dict[tuple[str, str], Path], set[int]] | None = None
        self.index_jobs = 0
        self.more_available = False
        self.update_actions()
        self.update_summary()
        self.after(300, self.refresh_index)
        self.after(600, self.check_account)

    def fit_columns(self):
        """Shares the list's width among the visible columns (title gets the most)."""
        shown = self.table.cget("displaycolumns")
        shown = ("have", "title", "artist", "album") if shown in ("#all", ("#all",)) else tuple(shown)
        free = self.table.winfo_width() - 58 - (34 if "have" in shown else 0) - 4
        weights = {"title": 5, "artist": 3, "album": 3}
        total = sum(weights[c] for c in shown if c in weights)
        if free > 100 and total:
            for column in shown:
                if column in weights:
                    self.table.column(column, width=int(free * weights[column] / total))

    def recolor(self, p):
        """Colours that ttk styles can't reach: dimmed rows for songs you already have."""
        self.grid_view.recolor(p)
        self.recent_menu.configure(background=p["surface"], foreground=p["ink"],
                                   activebackground=p["accent"], activeforeground=p["accent_ink"])
        self.table.tag_configure("have", foreground=p["muted"])
        self.table.tag_configure("alternate", background=theme.mix(p["field"], p["raised"], 0.65))

    def show_download_status(self, text):
        self.download_status.configure(text=text)
        if text and not self.download_status.winfo_manager():
            self.download_status.pack(side="bottom", anchor="w", pady=(4, 0), before=self.actions)
        elif not text:
            self.download_status.pack_forget()

    def build_player(self, parent):
        """The preview bar: pause/resume, title, progress and close. Shown only while a clip plays."""
        bar = self.player_bar = ttk.Frame(parent or self, style="Card.TFrame", padding=(8, 6))
        self.previous_clip = ttk.Button(bar, text="Previous", width=0, command=lambda: self.play_clip(self.play_index - 1))
        self.previous_clip.pack(side="left")
        self.pause_button = ttk.Button(bar, text=theme.ICON["pause"], style="CardIcon.TButton", width=3,
                                       command=self.toggle_pause)
        self.pause_button.pack(side="left")
        self.next_clip = ttk.Button(bar, text="Next", width=0, command=lambda: self.play_clip(self.play_index + 1))
        self.next_clip.pack(side="left")
        self.player_cover = ttk.Label(bar, style="Card.TLabel")
        self.player_cover.pack(side="left", padx=(8, 8))
        self.player_title = ttk.Label(bar, style="CardTitle.TLabel")

        ttk.Button(bar, text=theme.ICON["close"], style="CardIcon.TButton", width=3,
                   command=self.stop_preview).pack(side="right")
        self.player_time = ttk.Label(bar, text="0:00 / 0:30", style="CardSmall.TLabel")
        self.player_time.pack(side="right", padx=(10, 6))
        self.player_progress = ttk.Progressbar(bar, style="Player.Horizontal.TProgressbar", maximum=30)
        self.player_progress.pack(side="right", padx=(6, 0))
        self.player_title.pack(side="left", fill="x", expand=True)

    def build_options(self):
        """Where and how downloads are saved, folded into one summary line until you open it."""
        panel = ttk.Frame(self)
        panel.pack(side="bottom", fill="x", pady=(10, 0))
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text=theme.ICON["folder"], style="Icon.TLabel").grid(row=0, column=0, padx=(2, 8), sticky="w")
        self.summary = ttk.Label(panel, style="Small.TLabel", cursor="hand2")
        self.summary.grid(row=0, column=1, sticky="ew")
        self.summary.configure(width=1)
        self.summary.bind("<Button-1>", lambda e: self.toggle_options())
        self.options_button = ttk.Button(panel, command=self.toggle_options)
        self.options_button.grid(row=0, column=2, sticky="e")
        self.tier_note = ttk.Label(panel, style="Warn.TLabel")
        self.tier_note.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
        box = self.options_box = ttk.Frame(panel, padding=(0, 8, 0, 0))
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Save to").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=3)
        default = (self.settings.get("deezer_folder") or self.settings.get("quick_folder")
                   or str(Path.home() / "Music"))
        self.folder = ttk.Entry(box)
        self.folder.insert(0, default)
        self.folder.grid(row=0, column=1, sticky="ew", pady=3)
        self.folder.bind("<FocusOut>", lambda e: self.folder_changed())
        self.folder.bind("<Return>", lambda e: self.folder_changed())
        buttons = ttk.Frame(box)
        buttons.grid(row=0, column=2, sticky="w", padx=(8, 0))
        ttk.Button(buttons, text="Browse…", command=self.choose_folder).pack(side="left")
        ttk.Button(buttons, text="Open", command=self.open_folder).pack(side="left", padx=(6, 0))
        ttk.Label(box, text="Quality").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=3)
        row = ttk.Frame(box)
        row.grid(row=1, column=1, columnspan=2, sticky="ew", pady=3)
        self.quality = self.choice(row, [q[0] for q in QUALITIES], "deezer_quality", 16)
        ttk.Label(row, text="Files").pack(side="left", padx=(16, 8))
        self.layout = self.choice(row, [l[0] for l in LAYOUTS], "deezer_layout", 34)
        self.skip = ttk.Checkbutton(box, text="Skip songs I already have (downloaded.txt, plus matching files anywhere in this folder)")
        self.skip.state(["!alternate", "selected" if self.settings.get("deezer_archive", True) else "!selected"])
        self.skip.configure(command=lambda: (self.store(deezer_archive=self.skip.instate(["selected"])),
                                             self.update_summary()))
        self.skip.grid(row=2, column=1, columnspan=2, sticky="w", pady=3)
        self.strict = ttk.Checkbutton(box, text="Only keep the chosen quality (skip songs Deezer offers lower only)")
        self.strict.state(["!alternate", "selected" if self.settings.get("deezer_strict") else "!selected"])
        self.strict.configure(command=lambda: (self.store(deezer_strict=self.strict.instate(["selected"])),
                                               self.update_summary()))
        self.strict.grid(row=3, column=1, columnspan=2, sticky="w", pady=3)
        self.options_open = not self.settings.get("deezer_options_open", False)
        self.toggle_options(save=False)

    def toggle_options(self, save=True):
        self.options_open = not self.options_open
        if self.options_open:
            self.options_box.grid(row=1, column=0, columnspan=3, sticky="ew")
        else:
            self.options_box.grid_remove()
        self.options_button.configure(text="Hide options" if self.options_open else "Change…")
        if save:
            self.store(deezer_options_open=self.options_open)

    def update_summary(self):
        folder = self.folder.get().strip()
        short = Path(folder).name or folder
        parts = [short, QUALITIES[self.quality.current()][0].replace(" • ", " "),
                 LAYOUTS[self.layout.current()][0].split(" • ")[0]]
        parts.append("skipping songs you have" if self.skip.instate(["selected"]) else "downloading everything")
        if self.strict.instate(["selected"]):
            parts.append("exact quality only")
        self.summary.configure(text="Saving to  " + "  ·  ".join(parts))

    def choice(self, parent, values, key, width):
        box = ttk.Combobox(parent, state="readonly", values=values, width=width)
        index = self.settings.get(key, 0)
        box.current(index if isinstance(index, int) and 0 <= index < len(values) else 0)
        box.bind("<<ComboboxSelected>>", lambda e: (self.store(**{key: box.current()}), self.update_summary()))
        box.pack(side="left")
        return box

    # Cover art ----------------------------------------------------------------

    def art_worker(self):
        while True:
            _, _, url = self.art_jobs.get()
            try:
                with urlopen(url, timeout=10) as response:
                    self.art_done.put((url, base64.b64encode(response.read(300_000)).decode("ascii")))
            except (OSError, HTTPException, ValueError):
                self.art_done.put((url, None))

    def show_art(self, target, cover, size=36):
        """Puts a cover on a row (or the header card when target is CARD), loading it if needed."""
        url = art(cover, size)
        if not url:
            return
        if isinstance(target, tuple) and url in self.grid_cache:
            self.grid_cache.move_to_end(url)
            self.place_art(target, self.grid_cache[url])
            return
        if url in self.art_cache:
            self.place_art(target, self.art_cache[url])
            return
        waiting = self.art_waiting.setdefault(url, [])
        if target in waiting:
            return
        waiting.append(target)
        if len(waiting) == 1:
            self.art_order += 1
            self.art_jobs.put((-self.art_page, self.art_order, url))

    def place_art(self, target, image):
        if not image:
            return
        if isinstance(target, tuple):
            self.grid_view.place_art(target[1], image, target[2])
        elif target == CARD:
            self.card_cover.configure(image=image)
        elif target == "account":
            self.account_image = image
            self.account_button.configure(image=image)
            self.publish_account()
        elif target == "player":
            self.player_cover.configure(image=image)
        elif self.table.exists(target):
            self.table.item(target, image=image)

    def art_arrived(self):
        for _ in range(40):
            try:
                url, data = self.art_done.get_nowait()
            except queue.Empty:
                return
            image = None
            if data:
                try:
                    image = tk.PhotoImage(data=data)
                except tk.TclError:
                    image = None
            targets = self.art_waiting.pop(url, [])
            if targets and isinstance(targets[0], tuple):
                self.grid_cache[url] = image
                if len(self.grid_cache) > 120:
                    self.grid_cache.popitem(last=False)
            else:
                self.art_cache[url] = image
            for target in targets:
                if target == "player" and url != self.player_art:
                    continue
                if target == CARD and (not self.collection or art(self.collection.entry.cover, 56) != url):
                    continue
                self.place_art(target, image)

    def choose_folder(self):
        chosen = filedialog.askdirectory(parent=self, initialdir=resolve(self.folder.get().strip()) or ROOT.parent)
        if chosen:
            self.folder.delete(0, "end")
            self.folder.insert(0, os.path.normpath(chosen))
            self.folder_changed()

    def folder_changed(self):
        self.store(deezer_folder=self.folder.get().strip())
        self.update_summary()
        if not self.index or str(self.index[0]) != str(resolve(self.folder.get().strip())):
            self.refresh_index()

    # Songs you already have -------------------------------------------------

    def refresh_index(self):
        """Indexes the Save to folder in the background, then marks results you already have with ✓."""
        folder = resolve(self.folder.get().strip())
        if not folder or not folder.is_absolute():
            return
        self.index_jobs += 1
        job = self.index_jobs
        results = queue.SimpleQueue()

        def work():
            try:
                found = library(folder) if folder.is_dir() else {}
                results.put((folder, found, read_archive(folder) if folder.is_dir() else set()))
            except OSError:
                results.put(None)

        def wait():
            try:
                value = results.get_nowait()
            except queue.Empty:
                self.after(150, wait)
                return
            if job == self.index_jobs and value:
                self.index = value
                self.refresh_marks()

        threading.Thread(target=work, daemon=True).start()
        self.after(150, wait)

    def have(self, url, title, artist):
        if not self.index or "/track/" not in url:
            return ""
        _, found, archived = self.index
        number = url.rstrip("/").split("/")[-1]
        if number.isdigit() and int(number) in archived:
            return HAVE
        return HAVE if owned({"artist": artist, "title": title, "short": ""}, found) else ""

    def refresh_marks(self):
        rows = self.table.get_children()
        count = 0
        for i, row in enumerate(rows):
            result = self.rows[row]
            mark = self.have(result.entry.url, result.entry.title, result.credit)
            count += bool(mark)
            self.table.set(row, "have", mark)
            tags = ("alternate",) if i % 2 else ()
            self.table.item(row, tags=tags + ("have",) if mark else tags)
        if rows and self.collection and not self.album_view:
            shown = f"{len(rows)}{'+' if self.more_available else ''} tracks"
            if not self.index:
                note = "checking your library…"
            elif rows and count == len(rows):
                note = "you have all of them"
            else:
                note = f"{count} in your library  ·  {len(rows) - count} missing"
            self.card_sub.configure(text=f"{shown}  ·  {note}")

    def select_missing(self):
        self.table.selection_set(*[r for r in self.table.get_children() if not self.table.set(r, "have")])

    # Account ----------------------------------------------------------------

    def check_account(self):
        """Shows what the signed-in account can download, next to the Quality choice."""
        try:
            session = self.current_arl()
        except (OSError, ValueError):
            return
        if not session:
            self.tier_note.configure(text="")
            self.show_signed_out()
            return
        self.account_button.configure(text="Checking sign-in…")
        results = queue.SimpleQueue()

        def work():
            try:
                results.put(account(session))
            except (OSError, HTTPException, ValueError, KeyError, TypeError):
                results.put(False)

        def wait():
            try:
                self.show_tier(results.get_nowait())
            except queue.Empty:
                self.after(200, wait)

        threading.Thread(target=work, daemon=True).start()
        self.after(200, wait)

    def show_signed_out(self, expired=False):
        self.account_info = None
        self.account_image = None
        self.account_button.configure(text="Sign-in expired" if expired else "Sign in", image="")
        self.publish_account(expired)

    def publish_account(self, expired=False):
        """Tells the rest of the app (sidebar, Settings) who's signed in."""
        info = self.account_info
        if info:
            self.on_account(f"{info['name']}\nDeezer {info['plan']}", self.account_image, info["plan"] == "Free")
        else:
            self.on_account("Deezer sign-in expired" if expired else "Not signed in to Deezer", None, expired)

    def show_tier(self, info):
        if info is False:
            if not self.account_info:
                self.account_button.configure(text="Deezer offline")
            return  # offline: keep whatever was shown
        if info is None:
            self.show_signed_out(expired=True)
        else:
            changed = not self.account_info or self.account_info.get("picture") != info.get("picture")
            self.account_info = info
            self.account_button.configure(text=f"{info['name']}  ·  {info['plan']}")
            if changed:
                self.account_image = None
                self.account_button.configure(image="")
            self.publish_account()
            if changed and info.get("picture"):
                self.show_art("account", info["picture"], 22)
        if info is None:
            self.tier_note.configure(text="⚠ Your Deezer sign-in has expired. Open Sign-in to replace it.")
        elif not info["hq"]:
            self.tier_note.configure(text="⚠ Free Deezer account: every download is 128 kbps. "
                                          "Sign in with a Premium ARL for 320 kbps or FLAC.")
        else:
            self.tier_note.configure(text="Account: FLAC and 320 kbps available" if info["lossless"] else
                                     "Account: 320 kbps available (FLAC needs Deezer HiFi)")

    def open_folder(self):
        folder = resolve(self.folder.get().strip())
        if folder and folder.is_dir():
            os.startfile(folder)
        else:
            self.show_download_status("That folder doesn't exist yet. It's created on the first download.")

    def select_shown(self):
        self.table.selection_set(*self.table.get_children())

    def manage_account(self):
        if self.account_dialog and self.account_dialog.winfo_exists():
            self.account_dialog.lift()
            return
        self.account_dialog = AccountDialog(self, self.current_arl, self.clear_session)
        self.account_dialog.bind("<Destroy>", lambda e: self.check_account()
                                 if e.widget is self.account_dialog else None, add="+")

    def clear_session(self):
        self.session = None

    def current_arl(self):
        return saved_arl() or os.environ.get("DEEZER_ARL") or self.session or ""

    def refresh_recent(self, save=False):
        self.recent_menu.delete(0, "end")
        for category, query in self.searches:
            self.recent_menu.add_command(label=f"{category}  ·  {query[:60]}",
                                         command=lambda c=category, q=query: self.repeat_search(c, q))
        if self.searches:
            self.recent_menu.add_separator()
            self.recent_menu.add_command(label="Clear recent searches", command=self.clear_recent)
        self.recent.state(["!disabled"] if self.searches else ["disabled"])
        if save:
            self.store(deezer_searches=self.searches)

    def repeat_search(self, category, query):
        self.category.set(category)
        self.query.delete(0, "end")
        self.query.insert(0, query)
        self.search()

    def clear_recent(self):
        self.searches = []
        self.refresh_recent(save=True)

    @property
    def showing_grid(self):
        return self.album_view and self.grid_mode

    def results_widget(self):
        return self.grid_view.canvas if self.showing_grid else self.table

    def toggle_grid(self):
        self.art_page += 1
        self.grid_mode = not self.grid_mode
        self.store(deezer_grid=self.grid_mode)
        self.display_rows()
        self.results_widget().focus_set()
        if self.table.selection():
            key = self.table.selection()[0]
            if self.showing_grid:
                self.grid_view.see(key)
            else:
                self.table.see(key)

    def display_rows(self):
        if self.album_view:
            record_type = {"Albums": "album", "Singles": "single", "EPs": "ep"}.get(self.section)
            visible = [key for key, result in self.rows.items() if not record_type or result.record_type == record_type]
            self.table.set_children("", *visible)
            if any(key not in visible for key in self.table.selection()):
                self.table.selection_remove(*self.table.selection())
            self.layout_toggle.configure(text="List view" if self.grid_mode else "Grid view")
        keys = self.table.get_children()
        if keys and self.table.focus() not in keys:
            self.table.focus(keys[0])
        if self.showing_grid:
            self.table.pack_forget()
            self.scroll.pack_forget()
            self.grid_view.pack(fill="both", expand=True)
            self.grid_view.display(self.rows, keys, show_artist=self.collection is None)
        else:
            self.grid_view.pack_forget()
            self.scroll.pack(side="right", fill="y")
            self.table.pack(fill="both", expand=True)
            if self.album_view:
                for key in keys:
                    self.show_art(key, self.rows[key].entry.cover)
            self.fit_columns()

    def cache_artist(self, view):
        if view.collection and view.collection.entry.kind == "artist":
            key = view.collection.entry.identifier, view.section != "Top tracks"
            self.artist_cache[key] = view
            self.artist_cache.move_to_end(key)
            if len(self.artist_cache) > 12:
                self.artist_cache.popitem(last=False)

    def change_section(self):
        section = self.sections.get()
        if not self.collection or section == self.section:
            return
        if section != "Top tracks" and self.album_view:
            self.section = section
            self.art_page += 1
            self.table.selection_remove(*self.table.selection())
            self.refresh_view(self.retry)
            self.results_widget().yview_moveto(0)
        else:
            artist = self.collection
            key = artist.entry.identifier
            self.cache_artist(self.snapshot())
            cached = self.artist_cache.get((key, section != "Top tracks"))
            if cached:
                self.show_snapshot(cached)
                if section != cached.section:
                    self.sections.set(section)
                    self.change_section()
            else:
                self.reset_view(artist, section)
                self.load_page()

    def search(self):
        if self.submit.instate(["disabled"]):
            return
        self.history.clear()
        self.future.clear()
        self.artist_cache.clear()
        self.reset_view(None)
        query = self.query.get().strip()
        if not query:
            self.status.configure(text="Enter a name or title to search.")
            self.query.focus_set()
            return
        kind = CATEGORIES[self.category.get()]
        pair = [self.category.get(), query]
        self.searches = [pair] + [old for old in self.searches if old != pair][:11]
        self.refresh_recent(save=True)
        params = urlencode({"q": query, "limit": 25})

        def fetch():
            rows, _ = catalog_page(f"search/{kind}?{params}", kind)
            return rows, f"{len(rows) or 'No'} results for “{query}”.", 0

        self.request(fetch, "Searching Deezer…")

    @staticmethod
    def cover(result):
        return result.album.cover if result.album and result.album.cover else result.entry.cover

    def reset_view(self, collection, section="All releases"):
        self.collection = collection
        self.art_page += 1
        self.table.delete(*self.rows)
        self.grid_view.clear()
        self.section = section
        self.sections.set(section)
        self.sections.pack_forget()
        self.layout_toggle.pack_forget()
        self.retry = False
        self.rows = {}
        self.offset = 0
        self.more_available = False
        self.more.pack_forget()
        self.selection_tools.pack_forget()
        self.card_artist.pack_forget()
        if collection:
            entry = collection.entry
            releases = entry.kind == "artist" and section != "Top tracks"
            kind = "album" if releases else "track"
            self.card_title.configure(text=entry.title)
            self.card_cover.configure(image=self.empty_cover if entry.cover else "")
            self.show_art(CARD, entry.cover, 56)
            self.card_sub.configure(text="Loading…")
            if collection.artist:
                self.card_artist.configure(text=collection.artist.title,
                                           command=lambda: self.navigate(Result(collection.artist)))
                self.card_artist.pack(anchor="w", before=self.card_sub)
            if not releases:
                self.selection_tools.pack(side="right")
            self.selection_bar.pack(before=self.area, fill="x", pady=(0, 6))
            if releases:
                self.sections.pack(in_=self.selection_bar, side="right", before=self.card_cover)
            elif entry.kind == "artist":
                self.sections.pack(in_=self, before=self.area, fill="x", pady=(0, 6))
        else:
            self.selection_bar.pack_forget()
            kind = CATEGORIES[self.category.get()]
        columns = {"artist": ("title",), "album": ("title", "artist"),
                   "playlist": ("title", "artist")}.get(kind, "#all")
        if collection and kind == "album":
            columns = ("title", "album")
        elif collection and collection.entry.kind == "album":
            columns = ("have", "title", "artist")
        self.album_view = kind == "album"
        if self.album_view:
            self.layout_toggle.pack(side="right", before=self.status)
        self.table.configure(selectmode="extended" if collection and kind == "track" else "browse",
                             displaycolumns=columns, cursor="")
        self.table.heading("title", text={"artist": "Artist", "album": "Album", "playlist": "Playlist"}.get(kind, "Track"))
        self.table.heading("artist", text="Creator" if kind == "playlist" else "Artist")
        self.table.heading("album", text="Release" if kind == "album" else "Album")
        self.fit_columns()
        self.tracks_button.configure(text="View albums" if kind == "artist" else "View tracks")
        if kind == "track":
            self.tracks_button.pack_forget()
        else:
            self.tracks_button.pack(side="left")
        self.display_rows()
        self.update_actions()

    def insert_result(self, result, key=None):
        album = result.album.title if result.album else result.release
        row = self.table.insert("", "end", iid=key, values=("", result.entry.title, result.credit, album))
        self.rows[row] = result
        if not self.album_view:
            self.show_art(row, self.cover(result))

    def request(self, operation, loading):
        self.status.configure(text=loading)
        self.submit.state(["disabled"])
        self.category.state(["disabled"])
        self.sections.state(["disabled"])
        self.recent.state(["disabled"])
        self.query.state(["readonly"])
        self.back.state(["disabled"])
        self.more.state(["disabled"])
        self.card_artist.state(["disabled"])
        self.update_actions()

        def fetch():
            try:
                result = operation()
            except (OSError, HTTPException, ValueError):
                result = [], "Deezer is unavailable. Try again.", None
            self.responses.put(result)

        threading.Thread(target=fetch, daemon=True).start()
        self.after(75, self.finish_search)

    def finish_search(self):
        try:
            rows, message, advance = self.responses.get_nowait()
        except queue.Empty:
            self.after(75, self.finish_search)
            return
        for result in rows:
            self.insert_result(result)
        self.status.configure(text=message)
        self.submit.state(["!disabled"])
        self.category.state(["!disabled"])
        self.sections.state(["!disabled"])
        self.refresh_recent()
        self.query.state(["!readonly"])
        for button in (self.back, self.more, self.card_artist):
            button.state(["!disabled"])
        if self.collection:
            self.offset += advance or 0
            self.more_available = advance != 0
        self.refresh_view(retry=advance is None)
        if self.rows or self.collection:
            self.results_widget().focus_set()
        else:
            self.query.focus_set()

    def refresh_view(self, retry=False):
        self.retry = retry
        self.display_rows()
        self.refresh_marks()
        if self.collection:
            releases = self.album_view
            noun = "albums" if releases else "tracks"
            if releases:
                count = len(self.table.get_children())
                self.card_sub.configure(text=f"{count}{'+' if self.more_available else ''} releases")
            if not self.table.get_children():
                empty = "Load more releases to keep looking." if self.more_available else "No matching releases."
                self.card_sub.configure(text="Couldn’t load this page." if retry else empty if releases else "No tracks available.")
            if self.more_available:
                self.more.configure(text="Retry" if retry else f"More {noun}")
                self.more.pack(side="right", padx=4, before=self.card_cover)
            else:
                self.more.pack_forget()
        self.update_actions()

    def cell_target(self, event):
        # Keep Ctrl/Shift clicks available for selection, even over a link.
        if event.state & 0x0005 or self.submit.instate(["disabled"]):
            return None
        if self.table.identify_region(event.x, event.y) != "cell":
            return None
        row = self.table.identify_row(event.y)
        if row not in self.rows:
            return None
        result = self.rows[row]
        column = self.table.column(self.table.identify_column(event.x), "id")
        if column == "title" and result.entry.kind != "track":
            return result
        if column == "artist" and result.artist:
            return Result(result.artist)
        if column == "album" and result.album:
            return Result(result.album, result.credit, result.artist)
        return None

    def hover_cell(self, event):
        cursor = "hand2" if self.cell_target(event) else ""
        if str(self.table.cget("cursor")) != cursor:
            self.table.configure(cursor=cursor)

    def follow_cell(self, event):
        target = self.cell_target(event)
        self.followed_link = bool(target)
        if target:
            row = self.table.identify_row(event.y)
            if row not in self.table.selection():
                self.table.selection_set(row)
            self.table.focus(row)
            self.navigate(target)
            return "break"

    def double_click(self, event):
        if not self.followed_link and self.table.identify_row(event.y) and self.submit.instate(["!disabled"]):
            self.activate()
        return "break"

    def activate(self):
        if not self.table.selection() and self.table.focus():
            self.table.selection_set(self.table.focus())
        if self.selected_link():
            if self.rows[self.table.selection()[0]].entry.kind == "track":
                self.toggle_preview()
            else:
                self.browse()
        return "break"

    def browse(self):
        if self.selected_link():
            self.navigate(self.rows[self.table.selection()[0]])

    def open_artist(self):
        result = self.rows[self.table.selection()[0]] if self.selected_link() else self.collection
        if result and result.artist:
            self.navigate(Result(result.artist))

    def open_album(self):
        if self.selected_link():
            result = self.rows[self.table.selection()[0]]
            if result.album:
                self.navigate(Result(result.album, result.credit, result.artist))

    def navigate(self, target, artist=False):
        if artist:
            target = Result(target.artist)
        if self.submit.instate(["disabled"]) or target.entry.kind == "track":
            return
        if self.collection and self.collection.entry.url == target.entry.url:
            return
        current = self.snapshot()
        self.cache_artist(current)
        self.history.append(current)
        self.future.clear()
        cached = self.artist_cache.get((target.entry.identifier, True)) if target.entry.kind == "artist" else None
        if cached:
            self.show_snapshot(cached)
        else:
            self.reset_view(target)
            self.results_widget().yview_moveto(0)
            self.load_page()

    def load_page(self):
        if not self.collection or self.submit.instate(["disabled"]):
            return
        parent = self.collection.entry
        kind = "album" if self.album_view else "track"
        endpoint = "top" if self.section == "Top tracks" else kind + "s"
        path = f"{parent.kind}/{parent.identifier}/{endpoint}?limit=100&index={self.offset}"
        shown = len(self.rows)

        def fetch():
            rows, advance = catalog_page(path, kind, parent)
            hint = "Click an album to view tracks" if kind == "album" else "Click an artist to view albums"
            return rows, hint if shown or rows else "No results", advance

        self.request(fetch, f"Loading {kind}s…")

    def snapshot(self):
        return View(self.collection, self.rows.copy(), self.table.selection(), self.table.focus(),
                    self.results_widget().yview()[0], self.status.cget("text"), self.offset,
                    self.more_available, self.section, self.showing_grid, self.retry)

    def restore(self):
        if self.history and self.submit.instate(["!disabled"]):
            current = self.snapshot()
            self.cache_artist(current)
            self.future.append(current)
            self.show_snapshot(self.history.pop())

    def forward_view(self):
        if self.future and self.submit.instate(["!disabled"]):
            current = self.snapshot()
            self.cache_artist(current)
            self.history.append(current)
            self.show_snapshot(self.future.pop())

    def show_snapshot(self, view):
        self.reset_view(view.collection, view.section)
        for key, result in view.rows.items():
            self.insert_result(result, key)
        self.offset = view.offset
        self.more_available = view.more
        self.status.configure(text=view.status)
        self.table.selection_set(*view.selection)
        self.table.focus(view.focus)
        self.refresh_view(view.retry)
        widget = self.results_widget()
        widget.update_idletasks()
        if view.grid == self.showing_grid:
            widget.yview_moveto(view.scroll)
        elif view.selection:
            if self.showing_grid:
                self.grid_view.see(view.selection[0])
            else:
                self.table.see(view.selection[0])
        widget.focus_set()

    def update_actions(self):
        for button, stack in ((self.back, self.history), (self.forward, self.future)):
            button.state(["!disabled"] if stack and self.submit.instate(["!disabled"]) else ["disabled"])
        count = len(self.table.selection())
        state = ["!disabled"] if count == 1 else ["disabled"]
        for button in (self.open_button, self.copy_button):
            button.state(state)
        self.preview_button.state(["!disabled"] if count == 1 or self.playing else ["disabled"])
        url = self.selected_link() or ""
        stop = self.playing and (not url or self.playing[1] == url)
        self.preview_button.configure(text="■ Stop" if stop else "▶ Preview")
        self.tracks_button.state(["!disabled"] if count == 1 and self.submit.instate(["!disabled"]) else ["disabled"])
        label = "Download"
        if count > 1:
            label = f"Download {count} tracks"
        elif url:
            label = "Download " + url.split("/")[-2]
        self.download_button.configure(text=label)
        self.download_button.state(["!disabled"] if count and not self.downloading else ["disabled"])
        if self.downloading:
            if not self.stop_button.winfo_manager():
                self.stop_button.pack(side="right", padx=(0, 6))
        else:
            self.stop_button.pack_forget()

    def write_config(self, tool, strict=False):
        """DWDS owns GoFi's config: rewritten before each run from the tab's choices."""
        _, layout, cover = LAYOUTS[self.layout.current()]
        config = {"concurrency": 4, "saveLayout": layout, "playlist": {"resolveFullPath": False},
                  "trackNumber": True, "fallbackTrack": True, "fallbackQuality": not strict,
                  "coverSize": COVER_SIZE, "cover": {"mode": cover, "fileName": "cover.jpg"}}
        path = tool.with_name("d-fi.config.json")
        path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return path, layout

    def download(self):
        selected = self.table.selection()
        if not selected or self.downloading:
            return
        urls = [self.rows[row].entry.url for row in selected]
        title = self.table.set(selected[0], "title") if len(selected) == 1 else f"{len(selected)} tracks"
        # Tracks picked from an album or playlist go where that whole album or playlist would.
        context = None
        if self.collection and self.collection.entry.kind in ("album", "playlist") and all("/track/" in u for u in urls):
            context = self.collection.entry.kind, self.collection.entry.title
        elif len(urls) == 1 and "/track/" not in urls[0]:
            context = urls[0].split("/")[-2], title
        try:
            session = self.current_arl()
        except (OSError, ValueError):
            self.show_download_status("Couldn’t read your saved sign-in. Replace it in Deezer sign-in.")
            self.manage_account()
            return
        if not session:
            session = simpledialog.askstring("Deezer sign-in", "Enter your Deezer ARL for this session.",
                                             parent=self, show="*")
            if not session or not session.strip():
                return
            self.session = session.strip()
        session = session.strip()
        folder = resolve(self.folder.get().strip())
        if not folder or not folder.is_absolute():
            self.choose_folder()
            folder = resolve(self.folder.get().strip())
            if not folder or not folder.is_absolute():
                return
        if folder.drive and not Path(folder.anchor).exists():
            self.show_download_status(f"Drive {folder.drive} isn't connected. Choose another folder.")
            return
        self.store(deezer_folder=self.folder.get().strip())
        quality = QUALITIES[self.quality.current()][1]
        archive = self.skip.instate(["selected"])
        strict = self.strict.instate(["selected"])
        label = QUALITIES[self.quality.current()][0]
        self.downloading = True
        self.stopping = False
        self.update_actions()
        self.show_download_status(f"Preparing download • {title}")
        messages = queue.SimpleQueue()  # ("log" | "status" | "done", value)
        expired = False
        run_log = RunLog(LOGS)

        def say(text):
            messages.put(("log", text))

        def run():
            nonlocal expired
            files, ok = [], False
            try:
                folder.mkdir(parents=True, exist_ok=True)
                tool = deezer_tool(say)
                config, layout = self.write_config(tool, strict)
                say(f"Deezer • {title}")
                say(f"Destination: {folder}")
                try:
                    info = account(session)
                except (OSError, HTTPException, ValueError, KeyError, TypeError):
                    info = False  # couldn't check: let GoFi try
                if info is None:
                    expired = True
                    messages.put(("done", ("Failed • Your Deezer sign-in expired or is invalid. "
                                           "Open Sign-in to replace it.", [], False)))
                    return
                if info:
                    messages.put(("tier", info))
                    if not {"flac": info["lossless"], "320": info["hq"], "128": True}[quality]:
                        if strict:
                            messages.put(("done", (f"Failed • Your Deezer account can't download {label}, and "
                                                   "“Only keep the chosen quality” is on, so nothing would be saved. "
                                                   + tier(info), [], False)))
                            return
                        say("WARNING: " + tier(info))
                sources, wanted, output = list(urls), [], None
                if archive:
                    messages.put(("status", f"Listing tracks • {title}"))
                    listed = []
                    try:
                        listed = list({t["id"]: t for u in urls for t in tracks(u)}.values())
                    except (OSError, HTTPException, ValueError, KeyError):
                        say("WARNING: Couldn't list the tracks, so nothing is skipped this time.")
                    done = read_archive(folder)
                    pending = [t for t in listed if t["id"] not in done]
                    have = []
                    if pending:
                        messages.put(("status", f"Checking your library for copies • {title}"))
                        index = library(folder)
                        for t in pending:
                            if found := owned(t, index):
                                have.append(t["id"])
                                say(f"Already have: {t['artist']} - {t['title']}  →  {found.relative_to(folder)}")
                        add_to_archive(folder, have)  # next time these are skipped without searching
                    missing = [t["id"] for t in pending if t["id"] not in have]
                    skipped = len(listed) - len(missing)
                    if listed and not missing:
                        messages.put(("done", (f"Done • {title} • you already have all {len(listed)} tracks",
                                               [], True)))
                        return
                    if skipped:
                        say(f"{skipped} already in your library, {len(missing)} to fetch")
                        sources = [f"https://www.deezer.com/track/{t}" for t in missing]
                    wanted = missing
                if context and context[0] != "track" and all("/track/" in s for s in sources):
                    output = layout[context[0]].replace("{TITLE}", literal(context[1]))
                before = media_files(folder)
                with tempfile.TemporaryDirectory(prefix="dwds-deezer-") as temp:
                    if len(sources) == 1:
                        source = ["--url", sources[0]]
                    else:
                        batch = Path(temp) / "links.txt"
                        batch.write_text("\n".join(sources) + "\n", encoding="utf-8")
                        source = ["--input-file", str(batch)]
                    cmd = [str(tool), "--headless", "--quality", quality, *source, "--config-file", str(config)]
                    if output:
                        cmd += ["--output", output]
                    messages.put(("status", f"Downloading • {title}"))
                    with subprocess.Popen(cmd, cwd=folder, env={**os.environ, "DEEZER_ARL": session},
                                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                        self.proc = proc
                        last = 0.0
                        lowered = {}
                        assert proc.stdout is not None  # stdout=PIPE above
                        for line in proc.stdout:
                            line = ANSI.sub("", line).strip()
                            if not line or line.startswith(BANNER):
                                continue
                            if PROGRESS.search(line):  # progress bars go to the status line, not the log
                                if time.monotonic() - last > 0.3:
                                    messages.put(("status", line[:140]))
                                    last = time.monotonic()
                                continue
                            if match := LOWERED.search(line):
                                lowered[match[1]] = lowered.get(match[1], 0) + 1
                            say(line)
                        code = proc.wait()
                    self.proc = None
                after = media_files(folder)
                files = sorted(str(p) for p, mtime in after.items() if before.get(p) != mtime)
                ok = code == 0 and not self.stopping
                if ok and archive:
                    add_to_archive(folder, wanted)
                count = f"{len(files)} new file{'s' if len(files) != 1 else ''}"
                if lowered:  # what Deezer actually gave, when it wasn't the quality chosen
                    count += " • " + ", ".join(f"{n} at {q if q == 'flac' else q + ' kbps'}"
                                               for q, n in lowered.items()) + f" (not {label})"
                if self.stopping:
                    message = f"Stopped • {title} • {count}"
                elif ok:
                    message = f"Done • {title} • {count}"
                else:
                    message = f"Failed • {title} • {count}. Check your Deezer sign-in and the log."
                    try:
                        expired = not test_arl(session)
                    except (OSError, HTTPException, ValueError, KeyError, TypeError):
                        pass
                    if expired:
                        message = "Failed • Your Deezer sign-in expired or is invalid. Open Sign-in to replace it."
            except (OSError, ValueError, HTTPException, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
                message = f"Failed • Couldn’t start the downloader • {exc}"
            messages.put(("done", (message, files, ok)))

        def poll():
            while not messages.empty():
                kind, value = messages.get_nowait()
                if kind == "status":
                    self.show_download_status(value)
                    continue
                if kind == "tier":
                    self.show_tier(value)
                    continue
                if kind == "log":
                    self.log(value)
                    run_log.record(value)
                    continue
                message, files, ok = value
                self.show_download_status(message)
                for path in files:
                    run_log.record(f"Saved: {path}")
                run_log.record(message)
                run_log.close()
                self.downloading = False
                self.proc = None
                if expired:
                    self.show_signed_out(expired=True)
                    if self.session == session:
                        self.clear_session()
                    try:
                        discard_expired(session)
                    except (OSError, ValueError):
                        self.show_download_status("Sign-in expired. Replace the saved ARL in Settings.")
                self.update_actions()
                self.refresh_index()  # new files and archive lines get their ✓
                self.finished(files, str(folder), message, ok)
                return
            self.after(200, poll)

        try:
            run_log.start("deezer")
        except OSError:
            pass  # downloads still work without a log file
        threading.Thread(target=run, daemon=True).start()
        self.after(200, poll)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.stopping = True
            self.proc.kill()
            self.show_download_status("Stopping…")

    def toggle_preview(self):
        """Plays the selected item's 30-second clip, or stops the one playing."""
        url = self.selected_link()
        if self.playing and (not url or url == self.playing[1]):
            self.stop_preview()
            return
        if not url:
            return
        visible = self.table.get_children()
        self.playlist = [self.rows[row] for row in visible]
        self.play_clip(visible.index(self.table.selection()[0]))

    def play_clip(self, index):
        if not 0 <= index < len(self.playlist):
            return
        self.stop_clip()
        self.play_index = index
        result = self.playlist[index]
        url = result.entry.url
        clip = result.clip
        self.playing = result.entry.title, url
        self.previous_clip.state(["!disabled"] if index else ["disabled"])
        self.next_clip.state(["!disabled"] if index + 1 < len(self.playlist) else ["disabled"])
        self.update_actions()
        caption = " · ".join(filter(None, (result.entry.title, result.credit)))
        self.player_title.configure(text=f"Preview  ·  {caption}")
        self.player_time.configure(text="loading…")
        self.player_progress.configure(value=0)
        self.pause_button.configure(text=theme.ICON["pause"])
        self.player_cover.configure(image="")
        self.player_art = art(self.cover(result), 28)
        self.show_art("player", self.cover(result), 28)
        if not self.player_bar.winfo_manager():
            if self.player_bar.master is self:
                self.player_bar.pack(side="bottom", fill="x", pady=(8, 0), before=self.actions)
            else:
                self.player_bar.pack(side="bottom", fill="x", pady=(6, 0), before=self.master)

        token = self.playing

        def load():
            try:
                self.clip_results.put((token, preview.fetch(clip or preview_url(url))))
            except (OSError, HTTPException, ValueError, KeyError) as exc:
                self.clip_results.put((token, exc))

        threading.Thread(target=load, daemon=True).start()

    def preview_loaded(self):
        """Runs every 100 ms for the life of the tab: places cover art and starts clips as they load."""
        self.after(100, self.preview_loaded)
        self.art_arrived()
        try:
            item, result = self.clip_results.get_nowait()
        except queue.Empty:
            return
        if item is not self.playing:  # stopped, or another clip started, while this one loaded
            if isinstance(result, Path):
                result.unlink(missing_ok=True)
            return
        if isinstance(result, Exception):
            self.show_download_status(f"No preview for {item[0]} • {result}" if str(result) else
                                           f"Couldn't load a preview for {item[0]}.")
            self.stop_preview(quiet=True)
            return
        try:
            self.player.play(result)
        except OSError as exc:
            result.unlink(missing_ok=True)
            self.show_download_status(f"Couldn't play the preview • {exc}")
            self.stop_preview(quiet=True)
            return
        self.preview_tick()

    def preview_tick(self):
        self.preview_timer = None
        if not self.playing or not self.player.path:
            return
        mode, at, total = self.player.state()
        if mode == "stopped":
            self.stop_preview()
            return
        self.player_progress.configure(maximum=max(total, 1), value=at)
        self.player_time.configure(text=f"{at // 60}:{at % 60:02d} / {total // 60}:{total % 60:02d}")
        self.pause_button.configure(text=theme.ICON["play" if mode == "paused" else "pause"])
        self.preview_timer = self.after(250, self.preview_tick)

    def toggle_pause(self):
        mode, _, _ = self.player.state()
        try:
            if mode == "playing":
                self.player.pause()
            elif mode == "paused":
                self.player.resume()
        except OSError:
            pass

    def stop_clip(self):
        if self.preview_timer is not None:
            self.after_cancel(self.preview_timer)
            self.preview_timer = None
        self.player.stop()
        self.playing = None
        self.player_art = ""

    def stop_preview(self, quiet=False):
        self.stop_clip()
        self.playlist = []
        self.player_bar.pack_forget()
        self.preview_button.configure(text="▶ Preview")
        self.update_actions()

    def selected_link(self):
        selection = self.table.selection()
        return self.rows[selection[0]].entry.url if len(selection) == 1 else None

    def open(self):
        if url := self.selected_link():
            if not webbrowser.open(url):
                self.status.configure(text="Couldn’t open your browser. Use Copy link.")

    def copy(self):
        if url := self.selected_link():
            self.clipboard_clear()
            self.clipboard_append(url)
            self.status.configure(text="Link copied.")
