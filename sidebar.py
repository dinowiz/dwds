"""Left-hand navigation that replaces the notebook's tab strip. The notebook still holds the pages,
so everything that calls notebook.select() (shortcuts, links, the tray) keeps working."""
import tkinter as tk

import theme


class Sidebar(tk.Frame):
    def __init__(self, parent, notebook, items, footer="", on_account=lambda: None):
        """items: (page widget, icon key, label) in display order."""
        super().__init__(parent, width=188, bd=0, highlightthickness=0)
        self.pack_propagate(False)
        self.notebook = notebook
        self.p = None
        self.rows = []  # (page, frame, icon label, text label)
        self.hovered = None
        for page, icon, label in items:
            row = tk.Frame(self, cursor="hand2", padx=12, pady=8)
            row.pack(fill="x", padx=(0, 14), pady=1)
            glyph = tk.Label(row, text=theme.ICON.get(icon, ""), width=2, anchor="w")
            glyph.pack(side="left")
            text = tk.Label(row, text=label, anchor="w", font=("Segoe UI Semibold", 10))
            text.pack(side="left", fill="x", expand=True, padx=(8, 0))
            for widget in (row, glyph, text):
                widget.bind("<Button-1>", lambda e, pg=page: self.notebook.select(pg))
                widget.bind("<Enter>", lambda e, r=row: self.hover(r))
                widget.bind("<Leave>", lambda e: self.hover(None))
            self.rows.append((page, row, glyph, text))
        self.footer = tk.Label(self, text=footer, anchor="w", justify="left", font=("Segoe UI", 8))
        self.footer.pack(side="bottom", fill="x", padx=(12, 14), pady=(0, 4))
        # Deezer account: avatar, name and plan; click to open the sign-in dialog.
        self.account = tk.Label(self, text="Not signed in to Deezer", anchor="w", justify="left", compound="left",
                                font=("Segoe UI", 9), cursor="hand2", padx=10, pady=8)
        self.account.pack(side="bottom", fill="x", padx=(0, 14), pady=(0, 10))
        self.account.bind("<Button-1>", lambda e: on_account())
        self.account_warn = False
        notebook.bind("<<NotebookTabChanged>>", lambda e: self.refresh(), add="+")

    def hover(self, row):
        self.hovered = row
        self.refresh()

    def refresh(self):
        """Highlights the open page. Labels follow the notebook's tab text, so badges like 'Tools •' show."""
        if not self.p:
            return
        p = self.p
        current = self.notebook.select()
        for page, row, glyph, text in self.rows:
            selected = str(page) == current
            bg = p["accent_soft"] if selected else p["hover"] if row is self.hovered else p["bg"]
            fg = p["accent_text"] if selected else p["ink"] if row is self.hovered else p["muted"]
            label = self.notebook.tab(page, "text")
            for widget in (row, glyph, text):
                widget.configure(bg=bg)
            glyph.configure(fg=fg, font=(theme.ICON_FAMILY, 12))
            text.configure(fg=p["ink"] if selected else fg, text=label)

    def set_account(self, text, image, warn):
        self.account_warn = warn
        self.account.configure(text=text, image=image or "", padx=10 if image else 10)
        self.account.configure(compound="left" if image else "none")
        if image:
            self.account.configure(text="  " + text.replace("\n", "\n  "))
        if self.p:
            self.recolor(self.p)

    def recolor(self, p):
        self.p = p
        self.configure(bg=p["bg"])
        self.footer.configure(bg=p["bg"], fg=p["disabled"])
        self.account.configure(bg=p["raised"], fg=p["warning"] if self.account_warn else p["ink"],
                               activebackground=p["hover"])
        self.refresh()
