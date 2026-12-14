"""Colour palettes and ttk styling for light, dark and accent colours."""
import ctypes
import winreg

ACCENTS = {
    "Teal": "#0f766e",
    "Ocean": "#1d4ed8",
    "Violet": "#6d28d9",
    "Rose": "#be123c",
    "Ember": "#c2410c",
    "Forest": "#15803d",
    "Graphite": "#475569",
}
ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
ICON_FAMILY = "Segoe UI Symbol"  # replaced by the first installed icon font in style()
# Segoe Fluent / MDL2 glyphs used across the app.
ICON = dict(deezer="\ue8d6", quick="\ue945", presets="\ue8f1", queue="\ue8fd", tools="\ue90f",
            settings="\ue713", search="\ue721", back="\ue72b", play="\ue768", pause="\ue769",
            stop="\ue71a", close="\ue711", folder="\ue8b7", check="\ue73e", warning="\ue7ba",
            download="\ue896", music="\ue8d6", chevron_down="\ue70d", chevron_up="\ue70e")
MODES = (("Light", "light"), ("Dark", "dark"), ("Match Windows", "system"))

LIGHT = dict(bg="#eef2f5", surface="#ffffff", raised="#f4f7f9", hover="#e7edf1", ink="#13222a", muted="#5a6b74",
             border="#d3dce2", field="#ffffff", disabled="#9aa8b0", log_bg="#0f1b21", log_fg="#d7e6e1",
             log_dim="#8199a3", shade="#0f1b21")
DARK = dict(bg="#0d1216", surface="#151c21", raised="#1c252b", hover="#243039", ink="#e2e9ed", muted="#94a5ae",
            border="#29353d", field="#10171b", disabled="#55646c", log_bg="#0a0f12", log_fg="#cfe0da",
            log_dim="#6f8791", shade="#05080a")


def mix(a, b, amount):
    """Blend colour a towards b by amount (0..1)."""
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(pa, pb))


def luminance(color):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(int(color[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def on_color(color):
    """White or near-black text, whichever reads better on color."""
    return "#ffffff" if luminance(color) < 0.4 else "#101418"


def windows_dark():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def palette(mode, accent):
    dark = mode == "dark" or (mode == "system" and windows_dark())
    p = dict(DARK if dark else LIGHT)
    p["dark"] = dark
    p["accent"] = accent
    p["accent_hover"] = mix(accent, "#000000", 0.16)
    p["accent_ink"] = on_color(accent)
    # Text links, focus rings and log highlights need to stay readable on both backgrounds.
    p["accent_text"] = mix(accent, "#ffffff", 0.45) if dark else accent
    p["accent_soft"] = mix(p["surface"], accent, 0.16 if dark else 0.10)
    p["header"] = mix(p["shade"], accent, 0.30)
    p["header_fg"] = "#ffffff"
    p["header_muted"] = mix("#ffffff", accent, 0.35)
    p["pill"] = mix(p["header"], "#ffffff", 0.10)
    p["log_ok"] = mix(accent, "#ffffff", 0.5)
    p["log_error"] = "#ff7b7b"
    p["log_warn"] = "#f2b45a"
    p["log_hint"] = "#8ec9ff"
    # Status colours for text on the normal (non-log) surfaces.
    p["danger"] = "#ff8a80" if dark else "#b42318"
    p["warning"] = "#f2b45a" if dark else "#9a5b06"
    p["success"] = "#6fdc8c" if dark else "#1a7f37"
    return p


def row_height(root):
    """Treeview rows sized to the text, so a larger text size doesn't clip them."""
    from tkinter import font
    return max(26, font.nametofont("TkDefaultFont", root).metrics("linespace") + 10)


def style(root, s, p):
    """Applies palette p to every ttk style the app uses."""
    global ICON_FAMILY
    from tkinter import font as tkfont
    installed = set(tkfont.families(root))
    ICON_FAMILY = next((f for f in ICON_FONTS if f in installed), ICON_FAMILY)
    font = ("Segoe UI", 10)
    s.theme_use("clam")
    s.configure(".", background=p["surface"], foreground=p["ink"], fieldbackground=p["field"],
                bordercolor=p["border"], lightcolor=p["surface"], darkcolor=p["surface"],
                troughcolor=p["raised"], focuscolor=p["accent"], selectbackground=p["accent"],
                selectforeground=p["accent_ink"], insertcolor=p["ink"], arrowcolor=p["muted"], font=font)
    s.map(".", foreground=[("disabled", p["disabled"])])
    s.configure("TFrame", background=p["surface"])
    s.configure("Bg.TFrame", background=p["bg"])
    s.configure("TLabel", background=p["surface"], foreground=p["ink"])
    s.configure("Muted.TLabel", foreground=p["muted"])
    s.configure("Section.TLabel", font=("Segoe UI Semibold", 12))
    s.configure("Accent.TLabel", foreground=p["accent_text"])
    s.configure("Bg.TLabel", background=p["bg"])
    s.configure("BgSection.TLabel", background=p["bg"], font=("Segoe UI Semibold", 12))
    s.configure("BgMuted.TLabel", background=p["bg"], foreground=p["muted"])
    button = dict(background=p["raised"], foreground=p["ink"], bordercolor=p["border"],
                  lightcolor=p["raised"], darkcolor=p["raised"], padding=(10, 5), relief="flat")
    s.configure("TButton", **button)
    s.map("TButton", background=[("disabled", p["surface"]), ("pressed", p["border"]), ("active", p["hover"])],
          lightcolor=[("active", p["hover"])], darkcolor=[("active", p["hover"])],
          bordercolor=[("focus", p["accent"])])
    s.configure("Accent.TButton", background=p["accent"], foreground=p["accent_ink"], bordercolor=p["accent"],
                lightcolor=p["accent"], darkcolor=p["accent"])
    s.map("Accent.TButton",
          background=[("disabled", p["raised"]), ("pressed", p["accent_hover"]), ("active", p["accent_hover"])],
          foreground=[("disabled", p["disabled"])],
          bordercolor=[("disabled", p["border"]), ("focus", p["accent_hover"])],
          lightcolor=[("disabled", p["raised"]), ("active", p["accent_hover"])],
          darkcolor=[("disabled", p["raised"]), ("active", p["accent_hover"])])
    s.configure("Bg.TButton", background=p["bg"], lightcolor=p["bg"], darkcolor=p["bg"])
    field = dict(fieldbackground=p["field"], foreground=p["ink"], bordercolor=p["border"],
                 lightcolor=p["field"], darkcolor=p["field"], insertcolor=p["ink"], padding=(6, 4))
    s.configure("TEntry", **field)
    s.map("TEntry", bordercolor=[("focus", p["accent"])], lightcolor=[("focus", p["accent"])])
    s.configure("TCombobox", **field, background=p["field"], arrowcolor=p["muted"], arrowsize=14)
    s.map("TCombobox", fieldbackground=[("readonly", p["field"])], background=[("active", p["hover"])],
          selectbackground=[("readonly", p["field"])], selectforeground=[("readonly", p["ink"])],
          bordercolor=[("focus", p["accent"])], lightcolor=[("focus", p["accent"])],
          arrowcolor=[("disabled", p["disabled"])])
    check = dict(background=p["surface"], foreground=p["ink"], indicatorbackground=p["field"],
                 indicatorforeground=p["accent_ink"], indicatormargin=(0, 0, 6, 0), upperbordercolor=p["border"],
                 lowerbordercolor=p["border"])
    for name in ("TCheckbutton", "TRadiobutton"):
        s.configure(name, **check)
        s.map(name, background=[("active", p["surface"])],
              indicatorbackground=[("selected", p["accent"]), ("active", p["hover"])],
              upperbordercolor=[("selected", p["accent"])], lowerbordercolor=[("selected", p["accent"])])
    s.configure("TNotebook", background=p["bg"], bordercolor=p["border"], lightcolor=p["surface"],
                darkcolor=p["surface"], tabmargins=(0, 0, 0, 0))
    s.configure("TNotebook.Tab", background=p["bg"], foreground=p["muted"], bordercolor=p["bg"],
                lightcolor=p["bg"], darkcolor=p["bg"], padding=(20, 9), font=("Segoe UI Semibold", 10))
    s.map("TNotebook.Tab", background=[("selected", p["surface"]), ("active", p["hover"])],
          foreground=[("selected", p["accent_text"]), ("active", p["ink"])],
          bordercolor=[("selected", p["border"])], lightcolor=[("selected", p["accent"])],
          expand=[("selected", (0, 2, 0, 0))])
    s.configure("Accent.Horizontal.TProgressbar", background=p["accent"], troughcolor=p["raised"],
                bordercolor=p["bg"], lightcolor=p["accent"], darkcolor=p["accent"], thickness=8)
    for orient in ("Vertical", "Horizontal"):
        s.configure(f"{orient}.TScrollbar", background=p["raised"], troughcolor=p["surface"],
                    bordercolor=p["surface"], lightcolor=p["raised"], darkcolor=p["raised"],
                    arrowcolor=p["muted"], gripcount=0)
        s.map(f"{orient}.TScrollbar", background=[("active", p["hover"])])
    s.configure("Log.Vertical.TScrollbar", background=mix(p["log_bg"], "#ffffff", 0.12), troughcolor=p["log_bg"],
                bordercolor=p["log_bg"], lightcolor=mix(p["log_bg"], "#ffffff", 0.12),
                darkcolor=mix(p["log_bg"], "#ffffff", 0.12), arrowcolor=p["log_dim"])
    s.configure("TSeparator", background=p["border"])
    s.configure("Treeview", background=p["field"], fieldbackground=p["field"], foreground=p["ink"],
                bordercolor=p["border"], lightcolor=p["field"], darkcolor=p["field"], rowheight=row_height(root))
    s.map("Treeview", background=[("selected", p["accent_soft"])], foreground=[("selected", p["ink"])])
    s.configure("Treeview.Heading", background=p["raised"], foreground=p["ink"], bordercolor=p["border"],
                lightcolor=p["raised"], darkcolor=p["raised"], relief="flat", padding=(8, 5),
                font=("Segoe UI Semibold", 9))
    s.map("Treeview.Heading", background=[("active", p["hover"])])
    s.configure("Mini.TLabel", font=("Segoe UI Semibold", 10))
    # --- Modern layout pieces -------------------------------------------------------------
    # Pages: a notebook whose tab strip is hidden; the sidebar switches pages instead.
    s.layout("Pages.TNotebook.Tab", [])
    s.configure("Pages.TNotebook", background=p["bg"], bordercolor=p["border"], lightcolor=p["surface"],
                darkcolor=p["surface"], tabmargins=0, borderwidth=0)
    # Pill toggles (segmented filters): radio buttons drawn without the round indicator.
    s.layout("Pill.TRadiobutton", [("Radiobutton.padding", {"sticky": "nswe", "children": [
        ("Radiobutton.label", {"sticky": "nswe"})]})])
    s.configure("Pill.TRadiobutton", background=p["raised"], foreground=p["muted"], padding=(12, 5),
                font=("Segoe UI Semibold", 9), anchor="center")
    s.map("Pill.TRadiobutton", background=[("selected", p["accent"]), ("active", p["hover"])],
          foreground=[("selected", p["accent_ink"]), ("disabled", p["disabled"]), ("active", p["ink"])])
    s.configure("Title.TLabel", font=("Segoe UI Semibold", 15))
    s.configure("Small.TLabel", foreground=p["muted"], font=("Segoe UI", 9))
    s.configure("Warn.TLabel", foreground=p["warning"])
    s.configure("Link.TLabel", foreground=p["accent_text"], font=("Segoe UI Semibold", 9))
    s.configure("Icon.TLabel", font=(ICON_FAMILY, 12), foreground=p["muted"])
    s.configure("Icon.TButton", font=(ICON_FAMILY, 11), padding=(8, 6))
    s.configure("Card.TFrame", background=p["raised"])
    for name in ("Card.TLabel", "CardTitle.TLabel", "CardSmall.TLabel", "CardIcon.TLabel"):
        s.configure(name, background=p["raised"])
    s.configure("CardTitle.TLabel", font=("Segoe UI Semibold", 11))
    s.configure("CardSmall.TLabel", foreground=p["muted"], font=("Segoe UI", 9))
    s.configure("CardIcon.TLabel", foreground=p["accent_text"], font=(ICON_FAMILY, 14))
    s.configure("CardIcon.TButton", font=(ICON_FAMILY, 11), padding=(8, 5), background=p["raised"],
                lightcolor=p["raised"], darkcolor=p["raised"], bordercolor=p["raised"])
    s.map("CardIcon.TButton", background=[("active", p["hover"])], bordercolor=[("active", p["border"])])
    s.configure("Link.TButton", foreground=p["accent_text"], background=p["raised"],
                lightcolor=p["raised"], darkcolor=p["raised"], bordercolor=p["raised"],
                padding=(0, 0), font=("Segoe UI", 9, "underline"))
    s.map("Link.TButton", background=[("active", p["hover"])],
          bordercolor=[("focus", p["accent_text"])])
    s.configure("Art.Treeview", rowheight=max(40, row_height(root)))
    s.configure("Player.Horizontal.TProgressbar", background=p["accent"], troughcolor=p["border"],
                bordercolor=p["raised"], lightcolor=p["accent"], darkcolor=p["accent"], thickness=4)
    s.configure("Thumbs.Treeview", rowheight=max(36, row_height(root)))
    s.configure("Bg.TCheckbutton", background=p["bg"])
    s.map("Bg.TCheckbutton", background=[("active", p["bg"])])
    # Drop-down lists of comboboxes are plain Tk listboxes.
    for key, value in (("background", p["field"]), ("foreground", p["ink"]),
                       ("selectBackground", p["accent"]), ("selectForeground", p["accent_ink"])):
        root.option_add(f"*TCombobox*Listbox.{key}", value)
    root.configure(bg=p["bg"])


def listbox(widget, p):
    widget.configure(bg=p["field"], fg=p["ink"], selectbackground=p["accent"], selectforeground=p["accent_ink"],
                     highlightthickness=1, highlightbackground=p["border"], highlightcolor=p["accent"],
                     relief="flat", bd=0, activestyle="none", disabledforeground=p["disabled"])


def text(widget, p):
    widget.configure(bg=p["field"], fg=p["ink"], insertbackground=p["ink"], selectbackground=p["accent"],
                     selectforeground=p["accent_ink"], highlightthickness=1, highlightbackground=p["border"],
                     highlightcolor=p["accent"], relief="flat", bd=0)


def popdowns(root, p):
    """Recolours drop-down lists that Tk already created."""
    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == "TCombobox":
                try:
                    pop = root.tk.call("ttk::combobox::PopdownWindow", child)
                    root.tk.call(f"{pop}.f.l", "configure", "-background", p["field"], "-foreground", p["ink"],
                                 "-selectbackground", p["accent"], "-selectforeground", p["accent_ink"])
                except Exception:
                    pass
            walk(child)
    walk(root)


def title_bar(window, p):
    """Windows 11 title bar in the header colour (dark-mode flag as fallback on Windows 10)."""
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        dwm = ctypes.windll.dwmapi
        flag = ctypes.c_int(1 if p["dark"] else 0)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(flag), 4)

        def colorref(color):
            return ctypes.c_int(int(color[5:7] + color[3:5] + color[1:3], 16))
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref(p["header"])), 4)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(colorref(p["header_fg"])), 4)
    except (AttributeError, OSError):
        pass
