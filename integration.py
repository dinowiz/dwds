"""Windows integration that points at this copy of DWDS: the dwds: browser link and starting with Windows."""
import winreg
from urllib.parse import unquote

from profiles import ROOT, is_url

EXE = ROOT / "DWDS.exe"
PROTOCOL_KEY = r"Software\Classes\dwds"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DWDS"
# A bookmark with this address sends the current page to DWDS.
BOOKMARKLET = "javascript:location.href='dwds:'+encodeURIComponent(location.href)"


def _set(path, name, value):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _get(path, name=""):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def register_protocol():
    _set(PROTOCOL_KEY, "", "URL:DWDS link")
    _set(PROTOCOL_KEY, "URL Protocol", "")
    _set(PROTOCOL_KEY + r"\DefaultIcon", "", f'"{EXE}",0')
    _set(PROTOCOL_KEY + r"\shell\open\command", "", f'"{EXE}" "%1"')


def protocol_state():
    """'here', 'elsewhere' (another DWDS copy) or None."""
    command = _get(PROTOCOL_KEY + r"\shell\open\command")
    if not command:
        return None
    return "here" if str(EXE).lower() in command.lower() else "elsewhere"


def parse_link(arg):
    """'dwds:https%3A%2F%2F…' → 'https://…', or None."""
    if not arg.lower().startswith("dwds:"):
        return None
    url = unquote(arg[5:].lstrip("/"))
    return url if is_url(url) else None


def set_startup(enabled):
    if enabled:
        _set(RUN_KEY, RUN_NAME, f'"{EXE}" --tray')
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
    except FileNotFoundError:
        pass


def startup_state():
    value = _get(RUN_KEY, RUN_NAME)
    if not value:
        return None
    return "here" if str(EXE).lower() in value.lower() else "elsewhere"
