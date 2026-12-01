"""Pause, resume or stop a downloader and its child processes on Windows."""
import ctypes
import subprocess
from ctypes import wintypes

TH32CS_SNAPPROCESS = 0x2
PROCESS_SUSPEND_RESUME = 0x0800
kernel32 = ctypes.windll.kernel32
ntdll = ctypes.windll.ntdll
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
ntdll.NtSuspendProcess.argtypes = [wintypes.HANDLE]
ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def tree(pid):
    """pid and all its descendants."""
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    children = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    found, pending = [], [pid]
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.append(current)
        pending.extend(children.get(current, []))
    return found


def set_paused(pid, paused):
    action = ntdll.NtSuspendProcess if paused else ntdll.NtResumeProcess
    for member in tree(pid):
        handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, member)
        if handle:
            try:
                action(handle)
            finally:
                kernel32.CloseHandle(handle)


def kill_tree(proc):
    if proc and proc.poll() is None:
        stopped = subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                 capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if stopped.returncode and proc.poll() is None:
            proc.kill()
