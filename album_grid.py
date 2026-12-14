"""Scrollable album covers backed by the Deezer result list."""
import tkinter as tk
from tkinter import font, ttk

import theme

SIZE = 128


class AlbumGrid(ttk.Frame):
    def __init__(self, parent, table, show_art, navigate):
        super().__init__(parent)
        self.table = table
        self.show_art = show_art
        self.navigate = navigate
        self.rows = {}
        self.show_artist = False
        self.row_ids = []
        self.images = {}
        self.visible_art = {}
        self.columns = 1
        self.pending = None
        self.title = font.Font(self, family="Segoe UI", size=10, weight="bold")
        self.subtitle = font.Font(self, family="Segoe UI", size=9)
        self.text_height = 26 + self.title.metrics("linespace") + self.subtitle.metrics("linespace")
        self.size = SIZE
        self.height = self.size + self.text_height
        self.canvas = c = tk.Canvas(self, bd=0, highlightthickness=1, takefocus=True, yscrollincrement=0)
        self.scroll = ttk.Scrollbar(self, command=c.yview)
        c.configure(yscrollcommand=self.scrolled)
        self.scroll.pack(side="right", fill="y")
        c.pack(fill="both", expand=True)
        self.recolor(theme.palette("light", theme.ACCENTS["Teal"]))
        c.bind("<Configure>", self.resize)
        c.bind("<MouseWheel>", lambda e: c.yview_scroll(-int(e.delta / 120) or (-1 if e.delta > 0 else 1), "units"))
        c.bind("<Button-1>", self.click)
        c.bind("<Motion>", lambda e: c.configure(cursor="hand2" if self.hit(e) else ""))
        for key in ("Left", "Right", "Up", "Down", "Home", "End"):
            c.bind(f"<{key}>", self.move)

    def recolor(self, palette):
        self.p = palette
        self.canvas.configure(bg=palette["surface"], highlightbackground=palette["border"],
                              highlightcolor=palette["accent_text"])
        self.schedule()

    def scrolled(self, start, end):
        self.scroll.set(start, end)
        self.schedule()

    def schedule(self):
        if self.pending is None and self.winfo_manager():
            self.pending = self.after_idle(self.draw)

    def clear(self):
        self.rows = {}
        self.row_ids = []
        self.canvas.delete("all")
        self.images.clear()
        self.visible_art.clear()

    def display(self, rows, keys, show_artist):
        self.show_artist = show_artist
        self.rows = rows
        self.row_ids = list(keys)
        self.resize()

    def resize(self, event=None):
        width = self.canvas.winfo_width()
        available = self.canvas.winfo_height() - self.text_height
        self.size = next((size for size in (SIZE, 108, 88, 68) if available >= size), 56)
        self.height = self.size + self.text_height
        self.columns = max(1, width // (SIZE + 38))
        self.width = max(1, width / self.columns)
        self.total = ((len(self.row_ids) + self.columns - 1) // self.columns) * self.height
        self.canvas.configure(scrollregion=(0, 0, width, self.total))
        self.schedule()

    def place_art(self, key, image, size):
        if size == self.size and key in self.images:
            self.visible_art[key] = image
            self.canvas.itemconfigure(self.images[key], image=image)

    @staticmethod
    def shorten(text, face, width):
        if face.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if face.measure(text[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…"

    def draw(self):
        self.pending = None
        c, p = self.canvas, self.p
        c.delete("all")
        self.images.clear()
        self.visible_art.clear()
        if not self.winfo_manager():
            return
        first = max(0, int(c.canvasy(0) // self.height))
        last = int(c.canvasy(c.winfo_height()) // self.height) + 1
        selected = self.table.selection()
        for i in range(first * self.columns, min(last * self.columns, len(self.row_ids))):
            key = self.row_ids[i]
            item = self.rows[key]
            x = (i % self.columns + .5) * self.width
            y = i // self.columns * self.height + 8
            half = self.width / 2 - 5
            if key in selected:
                c.create_rectangle(x-half, y-5, x+half, y+self.height-12, fill=p["accent_soft"],
                                   outline=p["accent_text"])
            c.create_rectangle(x-self.size/2, y, x+self.size/2, y+self.size, fill=p["raised"], outline=p["border"])
            c.create_text(x, y+self.size/2, text="♪", fill=p["muted"], font=("Segoe UI", 24))
            self.images[key] = c.create_image(x, y, anchor="n")
            self.show_art(("grid", key, self.size), item.entry.cover, self.size)
            y += self.size + 5
            c.create_text(x, y, anchor="n", text=self.shorten(item.entry.title, self.title, self.width-18),
                          fill=p["ink"], font=self.title)
            caption = item.credit if self.show_artist else item.release
            c.create_text(x, y + self.title.metrics("linespace"), anchor="n",
                          text=self.shorten(caption, self.subtitle, self.width-18),
                          fill=p["accent_text"] if self.show_artist else p["muted"], font=self.subtitle)

    def hit(self, event):
        y = self.canvas.canvasy(event.y)
        index = int(y // self.height) * self.columns + int(event.x // self.width)
        return self.row_ids[index] if 0 <= index < len(self.row_ids) else None

    def click(self, event):
        key = self.hit(event)
        if key:
            self.canvas.focus_set()
            self.select(key)
            item = self.rows[key]
            if event.state & 5:
                return
            local_y = self.canvas.canvasy(event.y) % self.height
            if local_y >= self.size + 13 + self.title.metrics("linespace") and self.show_artist and item.artist:
                self.navigate(item, artist=True)
            else:
                self.navigate(item)

    def select(self, key):
        self.table.selection_set(key)
        self.table.focus(key)
        self.schedule()

    def move(self, event):
        if not self.row_ids:
            return "break"
        current = self.table.focus()
        i = self.row_ids.index(current) if current in self.row_ids else 0
        delta = {"Left": -1, "Right": 1, "Up": -self.columns, "Down": self.columns,
                 "Home": -len(self.row_ids), "End": len(self.row_ids)}
        i = max(0, min(len(self.row_ids)-1, i + delta[event.keysym]))
        self.select(self.row_ids[i])
        self.see(self.row_ids[i])
        return "break"

    def see(self, key):
        self.update_idletasks()
        top = self.row_ids.index(key) // self.columns * self.height
        bottom = top + self.height
        if top < self.canvas.canvasy(0):
            self.canvas.yview_moveto(top / self.total)
        elif bottom > self.canvas.canvasy(self.canvas.winfo_height()):
            self.canvas.yview_moveto((bottom - self.canvas.winfo_height()) / self.total)
