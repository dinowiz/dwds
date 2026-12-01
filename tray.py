"""A hidden Win32 window that gives DWDS a system tray icon and lets a second launch
(a browser "Send to DWDS" link, the nightly task, or a double-click) hand work to the open app.

It is created on the Tk thread, so Tk's own message loop delivers its messages.
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

CLASS = "DWDS.MessageWindow"
MAGIC = 0x44574453  # "DWDS": marks our WM_COPYDATA messages
WM_NULL, WM_COPYDATA, WM_APP = 0x0000, 0x004A, 0x8000
WM_TRAY = WM_APP + 1
WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
SMTO_ABORTIFHUNG = 0x2
MENU = ((1, "Open DWDS"), (2, "Sync all presets"), (3, "Download copied link"), None, (9, "Quit DWDS"))
ACTIONS = {1: "open", 2: "sync", 3: "paste", 9: "quit"}


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID), ("hBalloonIcon", wintypes.HICON)]


class COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [("dwData", ctypes.c_size_t), ("cbData", wintypes.DWORD), ("lpData", ctypes.c_void_p)]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = LRESULT
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, ctypes.c_void_p]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class MessageWindow:
    def __init__(self, on_message, on_tray, icon_path, tip):
        self.on_message, self.on_tray = on_message, on_tray
        self.proc = WNDPROC(self._proc)  # must stay referenced while the window exists
        instance = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self.proc
        wc.hInstance = instance
        wc.lpszClassName = CLASS
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, CLASS, "DWDS", 0, 0, 0, 0, 0, None, None, instance, None)
        if not self.hwnd:
            raise ctypes.WinError()
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.icon = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        self.tip = tip
        self.icon_shown = False

    def _data(self):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(data)
        data.hWnd = self.hwnd
        data.uID = 1
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self.icon
        data.szTip = self.tip[:127]
        return data

    def show_icon(self, show):
        data = self._data()
        if show:
            if not shell32.Shell_NotifyIconW(NIM_MODIFY if self.icon_shown else NIM_ADD, ctypes.byref(data)):
                shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data))
        elif self.icon_shown:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
        self.icon_shown = show

    def set_tip(self, tip):
        self.tip = tip
        if self.icon_shown:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._data()))

    def menu(self):
        handle = user32.CreatePopupMenu()
        try:
            for item in MENU:
                if item is None:
                    user32.AppendMenuW(handle, MF_SEPARATOR, 0, None)
                else:
                    user32.AppendMenuW(handle, MF_STRING, item[0], item[1])
            point = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(point))
            user32.SetForegroundWindow(self.hwnd)  # lets the menu close when clicking elsewhere
            choice = user32.TrackPopupMenu(handle, TPM_RIGHTBUTTON | TPM_RETURNCMD, point.x, point.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            return ACTIONS.get(choice)
        finally:
            user32.DestroyMenu(handle)

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_COPYDATA:
                data = ctypes.cast(lparam, ctypes.POINTER(COPYDATASTRUCT)).contents
                if data.dwData == MAGIC and data.lpData:
                    self.on_message(ctypes.wstring_at(data.lpData, data.cbData // 2).rstrip("\0"))
                    return 1
            elif msg == WM_TRAY:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    self.on_tray("open")
                elif event == WM_RBUTTONUP:
                    action = self.menu()
                    if action:
                        self.on_tray(action)
                return 0
            elif msg == self.taskbar_created and self.icon_shown:
                self.icon_shown = False  # Explorer restarted: add the icon again
                self.show_icon(True)
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def close(self):
        self.show_icon(False)
        user32.DestroyWindow(self.hwnd)


def send(text):
    """Hands text to an already-open DWDS. Returns False when none is running."""
    hwnd = user32.FindWindowW(CLASS, None)
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    user32.AllowSetForegroundWindow(pid.value)  # so the open app may come to the front
    buffer = ctypes.create_unicode_buffer(text)
    data = COPYDATASTRUCT(MAGIC, ctypes.sizeof(buffer), ctypes.cast(buffer, ctypes.c_void_p))
    result = ctypes.c_size_t()
    sent = user32.SendMessageTimeoutW(hwnd, WM_COPYDATA, 0, ctypes.addressof(data), SMTO_ABORTIFHUNG, 5000,
                                      ctypes.byref(result))
    return bool(sent) and result.value == 1
