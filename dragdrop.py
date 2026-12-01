"""Lets a Tk window accept links dragged from a browser (or any dragged text) via Windows OLE.

Tk has no built-in drop support, so this registers a minimal IDropTarget COM object written
with ctypes. Dropped text is handed to a callback; the window keeps working if anything fails.
"""
import ctypes
from ctypes import wintypes

S_OK, E_NOINTERFACE = 0, 0x80004002
DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
CF_UNICODETEXT, TYMED_HGLOBAL, DVASPECT_CONTENT = 13, 1, 1

ole32 = ctypes.windll.ole32
kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
HRESULT = ctypes.c_long
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
ole32.RegisterDragDrop.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
ole32.RevokeDragDrop.argtypes = [ctypes.c_void_p]
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]


class FORMATETC(ctypes.Structure):
    _fields_ = [("cfFormat", wintypes.WORD), ("ptd", ctypes.c_void_p), ("dwAspect", wintypes.DWORD),
                ("lindex", wintypes.LONG), ("tymed", wintypes.DWORD)]


class STGMEDIUM(ctypes.Structure):
    _fields_ = [("tymed", wintypes.DWORD), ("hGlobal", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]


ole32.ReleaseStgMedium.argtypes = [ctypes.POINTER(STGMEDIUM)]
GetData = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(FORMATETC), ctypes.POINTER(STGMEDIUM))
QueryGetData = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(FORMATETC))

# IDropTarget methods. POINTL (two LONGs) is passed by value, which on x64 is one 64-bit integer.
QueryInterface = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
AddRef = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
DragEnter = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64,
                               ctypes.POINTER(wintypes.DWORD))
DragOver = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, ctypes.POINTER(wintypes.DWORD))
DragLeave = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p)


class VTable(ctypes.Structure):
    _fields_ = [("QueryInterface", QueryInterface), ("AddRef", AddRef), ("Release", AddRef),
                ("DragEnter", DragEnter), ("DragOver", DragOver), ("DragLeave", DragLeave), ("Drop", DragEnter)]


class DropTargetObject(ctypes.Structure):
    _fields_ = [("vtbl", ctypes.POINTER(VTable))]


def read_text(data_object):
    """Returns the text an IDataObject carries (link first, then plain text), or None."""
    if not data_object:
        return None
    vtbl = ctypes.cast(ctypes.cast(data_object, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    get_data, query = GetData(vtbl[3]), QueryGetData(vtbl[5])
    for fmt in (user32.RegisterClipboardFormatW("UniformResourceLocatorW"), CF_UNICODETEXT):
        etc = FORMATETC(fmt, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
        if query(data_object, ctypes.byref(etc)) != S_OK:
            continue
        medium = STGMEDIUM()
        if get_data(data_object, ctypes.byref(etc), ctypes.byref(medium)) != S_OK:
            continue
        try:
            pointer = kernel32.GlobalLock(medium.hGlobal)
            if pointer:
                try:
                    return ctypes.wstring_at(pointer)
                finally:
                    kernel32.GlobalUnlock(medium.hGlobal)
        finally:
            ole32.ReleaseStgMedium(ctypes.byref(medium))
    return None


class DropTarget:
    def __init__(self, hwnd, on_drop):
        self.hwnd = hwnd
        self.on_drop = on_drop
        self.accept = False
        # Keep every callback referenced for as long as the window lives.
        self.callbacks = VTable(QueryInterface(self._query), AddRef(lambda this: 1), AddRef(lambda this: 1),
                                DragEnter(self._enter), DragOver(self._over), DragLeave(self._leave),
                                DragEnter(self._drop))
        self.object = DropTargetObject(ctypes.pointer(self.callbacks))
        hr = ole32.OleInitialize(None)
        if hr not in (0, 1):  # S_OK or S_FALSE (already initialised on this thread)
            raise OSError(f"OleInitialize failed ({hr & 0xFFFFFFFF:#x})")
        hr = ole32.RegisterDragDrop(hwnd, ctypes.byref(self.object))
        if hr != S_OK:
            raise OSError(f"RegisterDragDrop failed ({hr & 0xFFFFFFFF:#x})")

    def _query(self, this, riid, out):
        out[0] = ctypes.addressof(self.object)
        return S_OK

    def _effect(self, effect):
        if effect:
            effect[0] = DROPEFFECT_COPY if self.accept else DROPEFFECT_NONE

    def _enter(self, this, data_object, keys, point, effect):
        try:
            self.accept = bool(read_text(data_object))
        except Exception:
            self.accept = False
        self._effect(effect)
        return S_OK

    def _over(self, this, keys, point, effect):
        self._effect(effect)
        return S_OK

    def _leave(self, this):
        self.accept = False
        return S_OK

    def _drop(self, this, data_object, keys, point, effect):
        try:
            text = read_text(data_object)
        except Exception:
            text = None
        self._effect(effect)
        if text:
            self.on_drop(text)
        self.accept = False
        return S_OK

    def revoke(self):
        ole32.RevokeDragDrop(self.hwnd)
