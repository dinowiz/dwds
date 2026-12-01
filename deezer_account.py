import ctypes
import json
import os
import queue
import re
import tempfile
import threading
import tkinter as tk
from ctypes import wintypes
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from tkinter import ttk

from profiles import ROOT


SECRET = ROOT / "deezer-account.dpapi"


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protect(data, *, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    output = Blob()
    api = ctypes.windll.crypt32
    operation = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise OSError("Windows could not unlock the saved sign-in." if decrypt else
                      "Windows could not protect the sign-in.")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def save_arl(value):
    encrypted = protect(value.encode("ascii"))
    with tempfile.NamedTemporaryFile(dir=SECRET.parent, delete=False) as stage:
        path = Path(stage.name)
        try:
            stage.write(encrypted)
            stage.close()
            os.replace(path, SECRET)
        finally:
            stage.close()
            path.unlink(missing_ok=True)


def saved_arl():
    try:
        data = SECRET.read_bytes()
    except FileNotFoundError:
        return ""
    return protect(data, decrypt=True).decode("ascii")


def discard_expired(value):
    if saved_arl() == value:
        SECRET.unlink(missing_ok=True)


def test_arl(value):
    return account(value) is not None


def account(value):
    """The signed-in account, or None when the ARL is invalid or expired:
    {"name", "hq": can get 320 kbps, "lossless": can get FLAC}. Free accounts only get 128 kbps."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        return None
    connection = HTTPSConnection("www.deezer.com", timeout=12)
    try:
        connection.request("POST", "/ajax/gw-light.php?method=deezer.getUserData&api_version=1.0&api_token=null&input=3",
                           body=b"{}", headers={"Cookie": "arl=" + value, "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("Account check unavailable")
        payload = json.load(response)
        user = payload["results"]["USER"]
        user_id = user["USER_ID"]
        if payload.get("error") or type(user_id) not in (int, str) or not re.fullmatch(r"[0-9]+", str(user_id)):
            raise ValueError("Unexpected account response")
        if int(user_id) <= 0:
            return None
        options = user.get("OPTIONS") if isinstance(user.get("OPTIONS"), dict) else {}
        picture = str(user.get("USER_PICTURE") or "")
        hq = bool(options.get("web_hq") or options.get("mobile_hq"))
        lossless = bool(options.get("web_lossless") or options.get("mobile_lossless"))
        return {"name": str(user.get("BLOG_NAME") or "Deezer user"), "hq": hq, "lossless": lossless,
                "plan": "HiFi" if lossless else "Premium" if hq else "Free",
                "picture": (f"https://cdn-images.dzcdn.net/images/user/{picture}/56x56-000000-80-0-0.jpg"
                            if re.fullmatch(r"[0-9a-f]{32}", picture) else "")}
    finally:
        connection.close()


def tier(info):
    """One line on what this account can download."""
    if info["lossless"]:
        return "This account can download FLAC and 320 kbps."
    if info["hq"]:
        return "This account can download 320 kbps (not FLAC)."
    return ("This is a free account, so Deezer only allows 128 kbps. "
            "Use an ARL from a Premium account for 320 kbps or FLAC.")


class AccountDialog(tk.Toplevel):
    def __init__(self, parent, current, forget_session):
        super().__init__(parent)
        self.title("Deezer sign-in")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.current = current
        self.forget_session = forget_session
        panel = ttk.Frame(self, padding=16)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Deezer ARL").pack(anchor="w")
        self.entry = ttk.Entry(panel, width=48, show="•", exportselection=False)
        self.entry.pack(fill="x", pady=(4, 8))
        self.note = ttk.Label(panel, wraplength=365, text=(
            "Saved on this PC. Test it, or paste a replacement." if SECRET.exists() else
            "Paste your ARL to save it for future downloads."))
        self.note.pack(anchor="w")
        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(12, 0))
        self.save = ttk.Button(actions, text="Test and save", style="Accent.TButton", command=lambda: self.check(True))
        self.test = ttk.Button(actions, text="Test sign-in", command=lambda: self.check(False))
        self.forget = ttk.Button(actions, text="Forget saved ARL", command=self.remove)
        for button in (self.save, self.test, self.forget):
            button.pack(side="left", padx=(0, 4))
        self.entry.bind("<Return>", lambda e: self.check(True))
        self.bind("<Escape>", lambda e: self.destroy())
        self.busy = False
        self.grab_set()
        self.entry.focus_set()

    def remove(self):
        try:
            SECRET.unlink(missing_ok=True)
        except OSError:
            self.note.configure(text="Couldn’t remove the saved sign-in. Check folder permissions.")
            return
        self.forget_session()
        self.entry.delete(0, "end")
        self.note.configure(text="Saved sign-in removed." if not os.environ.get("DEEZER_ARL") else
                            "Saved sign-in removed. Downloads can still use DEEZER_ARL.")

    def check(self, save):
        if self.busy:
            return
        value = self.entry.get().strip()
        if not value and not save:
            try:
                value = self.current()
            except (OSError, ValueError):
                self.note.configure(text="Couldn’t read the saved ARL. Paste a replacement.")
                return
        if not value:
            self.note.configure(text="Paste your Deezer ARL first.")
            self.entry.focus_set()
            return
        self.busy = True
        controls = (self.entry, self.save, self.test, self.forget)
        for control in controls:
            control.state(["disabled"])
        self.note.configure(text="Checking sign-in with Deezer…")
        results = queue.SimpleQueue()

        def worker():
            try:
                results.put(account(value))
            except (OSError, HTTPException, ValueError, KeyError, TypeError):
                results.put(False)

        def finish():
            try:
                valid = results.get_nowait()
            except queue.Empty:
                self.after(100, finish)
                return
            self.busy = False
            for control in controls:
                control.state(["!disabled"])
            if valid is False:
                note = "Couldn’t verify with Deezer. Try again."
            elif valid is None:
                note = "This ARL is invalid or expired. Paste a fresh one."
                try:
                    discard_expired(value)
                except (OSError, ValueError):
                    pass  # A replacement can still be tested when the old file is unreadable.
            elif save:
                try:
                    save_arl(value)
                    self.forget_session()
                    self.entry.delete(0, "end")
                    note = "Sign-in verified and saved for future downloads. " + tier(valid)
                except OSError:
                    note = "Sign-in verified. Couldn’t save it on this PC."
            else:
                note = "Sign-in verified. " + tier(valid)
            self.note.configure(text=note)

        threading.Thread(target=worker, daemon=True).start()
        self.after(100, finish)
