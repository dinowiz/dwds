import tkinter as tk
from dataclasses import asdict
from datetime import datetime
from tkinter import ttk

from profiles import QUEUE, Profile, read_json, write_json


ALL = "All presets"


def ago(when):
    """'today 03:12', 'yesterday', '4 days ago' for a saved ISO time."""
    try:
        then = datetime.fromisoformat(when)
    except (TypeError, ValueError):
        return ""
    days = (datetime.now().date() - then.date()).days
    if days <= 0:
        return then.strftime("today %H:%M")
    return "yesterday" if days == 1 else f"{days} days ago"


class QueueTab(ttk.Frame):
    def __init__(self, notebook, start, stop, sync_all, write):
        super().__init__(notebook, padding=18)
        self.write = write
        self.items = []
        self.failed = []
        self.profiles = {}
        self.running = False
        self.locked = False
        self.lists = []
        self.names = []
        self.drag_from = None
        self.columnconfigure((0, 1), weight=1, uniform="lists")
        self.library = self.make_list("Saved presets", 0, "extended")
        self.pending = self.make_list("Run order", 1, "browse")
        self.library.bind("<<ListboxSelect>>", lambda _: self.controls())
        self.pending.bind("<<ListboxSelect>>", lambda _: self.controls())
        self.library.bind("<Double-Button-1>", self.double_click)
        self.on_failing = None  # set by the app: opens a failing preset to fix its link
        # Drag a row in Run order to move it.
        self.pending.bind("<ButtonPress-1>", lambda e: setattr(self, "drag_from", self.pending.nearest(e.y)), add="+")
        self.pending.bind("<B1-Motion>", self.drag)
        self.add_button = ttk.Button(self, text="Add selected →", command=self.add)
        self.add_button.grid(row=2, column=0, sticky="w", pady=5)
        edit = ttk.Frame(self)
        edit.grid(row=2, column=1, sticky="w")
        self.edits = []
        for text, offset in (("Move up", -1), ("Move down", 1), ("Remove", 0)):
            button = ttk.Button(edit, text=text, command=lambda d=offset: self.edit(d))
            button.pack(side="left", padx=(0, 4))
            self.edits.append(button)
        bar = ttk.Frame(self)
        bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.start = ttk.Button(bar, text="Run queue", style="Accent.TButton", command=start)
        self.start.pack(side="left")
        self.sync_group = ttk.Combobox(bar, state="readonly", values=[ALL], width=16)
        self.sync_group.current(0)
        self.sync_group.pack(side="left", padx=(10, 4))
        self.sync = ttk.Button(bar, text="Sync", command=sync_all)
        self.sync.pack(side="left", padx=(0, 5))
        self.retry = ttk.Button(bar, text="Retry failed", command=self.retry_failed)
        self.retry.pack(side="left")
        self.full = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Full check (ignore Fast sync)", variable=self.full).pack(side="left", padx=(14, 0))
        self.stop = ttk.Button(bar, text="Stop queue", command=stop)
        self.stop.pack(side="right")
        ttk.Label(self, text="Last run", style="Section.TLabel").grid(row=4, column=0, sticky="w", pady=(16, 6))
        self.summary_note = tk.StringVar(value="Results show here after a queue runs.")
        ttk.Label(self, textvariable=self.summary_note, style="Muted.TLabel").grid(row=4, column=1, sticky="e", pady=(16, 6))
        table = ttk.Frame(self)
        table.grid(row=5, column=0, columnspan=2, sticky="ew")
        columns = (("item", "Item", 360, "w"), ("new", "New", 70, "e"), ("had", "Already had", 100, "e"),
                   ("result", "Result", 200, "w"))
        self.summary = ttk.Treeview(table, columns=[c[0] for c in columns], show="headings", height=5,
                                    selectmode="none")
        for key, title, width, anchor in columns:
            self.summary.heading(key, text=title, anchor=anchor)
            self.summary.column(key, width=width, anchor=anchor, stretch=key in ("item", "result"))
        scroll = ttk.Scrollbar(table, command=self.summary.yview)
        self.summary.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.summary.pack(fill="x", expand=True)
        self.restore()

    def make_list(self, title, column, mode):
        ttk.Label(self, text=title, style="Section.TLabel").grid(row=0, column=column, sticky="w", pady=(0, 6))
        frame = ttk.Frame(self)
        frame.grid(row=1, column=column, sticky="ew", padx=(0, 8))
        box = tk.Listbox(frame, height=7, width=12, selectmode=mode, exportselection=False,
                         font=("Segoe UI", 10))
        self.lists.append(box)
        scroll = ttk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        box.pack(fill="both", expand=True, ipadx=4, ipady=4)
        return box

    def restore(self):
        try:
            saved = [Profile.from_dict(item) for item in read_json(QUEUE, [])]
        except (ValueError, TypeError, AttributeError):
            saved = []
            self.write("The saved queue couldn't be read and was cleared.")
        self.set_items(saved)

    def store(self):
        try:
            write_json(QUEUE, [asdict(p) for p in self.items])
        except OSError as exc:
            self.write(f"Couldn't save the queue: {exc}")

    def set_items(self, items):
        self.items = list(items)
        self.pending.delete(0, "end")
        for p in self.items:
            self.pending.insert("end", p.label)
        self.store()
        self.controls()

    def refresh(self, profiles, status=None):
        self.profiles = profiles
        status = status or {}
        self.names = list(profiles)
        self.library.delete(0, "end")
        for name in self.names:
            info = status.get(name) or {}
            when = ago(info.get("when"))
            mark = "" if not when else ("  ✓ " if info.get("ok") else "  ✗ ") + when
            if (info.get("streak") or 0) >= 3:
                mark += f"  ⚠ failed {info['streak']} runs in a row"
            self.library.insert("end", f"{name}{'   ·' + mark if mark else ''}")
        groups = sorted({p.group for p in profiles.values() if p.group}, key=str.casefold)
        current = self.sync_group.get()
        self.sync_group.configure(values=[ALL, *groups])
        if current not in (ALL, *groups):
            self.sync_group.current(0)
        self.controls()

    def double_click(self, event=None):
        """Adds the preset to the run order, or opens it for fixing when it keeps failing."""
        selection = self.library.curselection()
        if selection and "⚠" in self.library.get(selection[0]) and self.on_failing:
            self.on_failing(self.names[selection[0]])
        else:
            self.add()

    def chosen_group(self):
        value = self.sync_group.get()
        return None if value in ("", ALL) else value

    def drag(self, event):
        if self.running or self.drag_from is None:
            return
        target = self.pending.nearest(event.y)
        if target == self.drag_from or not 0 <= target < len(self.items):
            return
        items = list(self.items)
        items.insert(target, items.pop(self.drag_from))
        self.set_items(items)
        self.pending.selection_set(target)
        self.drag_from = target
        self.controls()

    def add(self):
        if self.running:
            return
        self.set_items(self.items + [self.profiles[self.names[i]] for i in self.library.curselection()])

    def retry_failed(self):
        if self.running or not self.failed:
            return
        failed, self.failed = self.failed, []
        self.set_items(self.items + failed)

    def edit(self, offset):
        selection = self.pending.curselection()
        if self.running or not selection:
            return
        i = selection[0]
        target = i + offset
        if not 0 <= target < len(self.items):
            return
        items = list(self.items)
        p = items.pop(i)
        if offset:
            items.insert(target, p)
        self.set_items(items)
        if self.items:
            self.pending.selection_set(min(target, len(self.items) - 1))
        self.controls()

    def take(self):
        self.pending.delete(0)
        p = self.items.pop(0)
        self.store()
        return p

    def add_items(self, items):
        if not self.running:
            self.set_items(self.items + list(items))

    def clear_summary(self):
        self.summary.delete(*self.summary.get_children())
        self.summary_note.set("Running…")

    def add_result(self, label, new, had, result, tag):
        self.summary.insert("", "end", values=(label, new, had, result), tags=(tag,))
        self.summary.yview_moveto(1)

    def push_front(self, p):
        self.set_items([p] + self.items)

    def controls(self):
        selected = self.pending.curselection()
        i = selected[0] if selected else -1
        idle = not self.running
        enabled = [bool(self.library.curselection()) and idle, i > 0 and idle,
                   0 <= i < len(self.items) - 1 and idle, i >= 0 and idle,
                   bool(self.items) and not self.locked, bool(self.profiles) and not self.locked,
                   bool(self.failed) and idle, self.running]
        for button, active in zip([self.add_button, *self.edits, self.start, self.sync, self.retry, self.stop], enabled):
            button.configure(state="normal" if active else "disabled")
