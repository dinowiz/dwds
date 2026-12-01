"""Makes the DWiz Download Studio (DWDS) folder self-contained.

Run with an installed Python that has Tk (not the bundled runtime):
    py -3 build\\build.py
It copies that Python into runtime\\, compiles DWDS.exe with icon.ico and downloads any
missing tools into bin\\ (yt-dlp, FFmpeg/ffprobe and Deno, each checked against its release
SHA-256). Add --no-tools to skip the downloads.
"""
import shutil
import struct
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
RUNTIME = APP / "runtime"
SOURCE = Path(sys.base_prefix)
SKIP_LIB = {"site-packages", "test", "idlelib", "turtledemo", "ensurepip", "venv", "lib2to3", "pydoc_data",
            "__phello__", "_pyrepl", "tkinter/test", "unittest"}
SKIP_TCL = {"demos", "images"}
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def copy_runtime():
    if RUNTIME.resolve() == SOURCE.resolve():
        raise SystemExit("Run this with an installed Python, not the bundled runtime.")
    shutil.rmtree(RUNTIME, ignore_errors=True)
    RUNTIME.mkdir()
    version = f"python{sys.version_info.major}{sys.version_info.minor}"
    for name in ("python.exe", "pythonw.exe", "python3.dll", f"{version}.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt"):
        if (SOURCE / name).exists():
            shutil.copy2(SOURCE / name, RUNTIME / name)
    shutil.copytree(SOURCE / "DLLs", RUNTIME / "DLLs",
                    ignore=lambda d, names: [n for n in names if n.startswith("_test") or n.endswith((".ico", ".cat"))])

    def lib_filter(directory, names):
        rel = Path(directory).relative_to(SOURCE / "Lib").as_posix()
        return [n for n in names if (n if rel == "." else f"{rel}/{n}") in SKIP_LIB or n.endswith(".exe")]
    shutil.copytree(SOURCE / "Lib", RUNTIME / "Lib", ignore=lib_filter)
    shutil.copytree(SOURCE / "tcl", RUNTIME / "tcl", ignore=lambda d, names: [n for n in names if n in SKIP_TCL])
    # Isolated mode: ignore the PC's installed Python, user site-packages and PYTHON* variables,
    # and let studio.pyw import its modules from the app folder.
    (RUNTIME / f"{version}._pth").write_text("Lib\nDLLs\n..\n", encoding="utf-8")


def draw(size):
    """Fallback icon (teal tile, white arrow) for when icon.ico is missing. Returns BGRA rows, top first."""
    def inside(x, y):
        r = 0.22
        cx, cy = min(max(x, r), 1 - r), min(max(y, r), 1 - r)
        if (x - cx) ** 2 + (y - cy) ** 2 > r * r:
            return 0
        if 0.43 <= x <= 0.57 and 0.18 <= y <= 0.5:
            return 2
        if 0.48 <= y <= 0.7 and abs(x - 0.5) <= (0.7 - y) * 1.15:
            return 2
        if 0.25 <= x <= 0.75 and 0.77 <= y <= 0.85:
            return 2
        return 1
    rows, n = [], 4
    for py in range(size):
        row = bytearray()
        for px in range(size):
            tile = white = 0
            for sy in range(n):
                for sx in range(n):
                    v = inside((px + (sx + 0.5) / n) / size, (py + (sy + 0.5) / n) / size)
                    tile += v > 0
                    white += v == 2
            alpha = tile / n / n
            if not tile:
                row += b"\0\0\0\0"
                continue
            w = white / tile
            r, g, b = (round(c0 + (255 - c0) * w) for c0 in (0x00, 0x6d, 0x65))
            row += bytes((b, g, r, round(alpha * 255)))
        rows.append(bytes(row))
    return rows


def write_icon(path):
    images = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        rows = draw(size)
        mask_row = ((size + 31) // 32) * 4
        header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
        images.append((size, header + b"".join(reversed(rows)) + b"\0" * mask_row * size))
    offset = 6 + 16 * len(images)
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    for size, data in images:
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for _, data in images:
        out += data
    path.write_bytes(out)


def build_launcher():
    if not CSC.exists():
        raise SystemExit(f"C# compiler not found at {CSC}")
    subprocess.run([str(CSC), "/nologo", "/target:winexe", "/optimize+", f"/win32icon:{APP / 'icon.ico'}",
                    "/r:System.Windows.Forms.dll", f"/out:{APP / 'DWDS.exe'}",
                    str(APP / "build" / "launcher.cs")], check=True)


def fetch_tools():
    """Downloads whichever tools bin\\ is missing, with the same verified updater the app uses."""
    sys.path.insert(0, str(APP))
    from updates import DENO, TOOLS, update
    bin_dir = APP / "bin"
    missing = [name for name in (*TOOLS, DENO) if not (bin_dir / name).exists()]
    if TOOLS[1] in missing or TOOLS[2] in missing:  # FFmpeg and ffprobe come in one archive
        missing = [n for n in missing if n not in TOOLS[1:]] + list(TOOLS[1:])
    if missing:
        print("Downloading " + ", ".join(missing))
        update(missing, lambda line: print("  " + line) if not line.endswith("0%") else None, root=bin_dir)
    else:
        print("bin\\ already has every tool.")


if __name__ == "__main__":
    copy_runtime()
    if not (APP / "icon.ico").exists():  # the real icon is made by build\\make_icon.py
        write_icon(APP / "icon.ico")
    build_launcher()
    if "--no-tools" not in sys.argv:
        fetch_tools()
    size = sum(f.stat().st_size for f in RUNTIME.rglob("*") if f.is_file())
    print(f"Runtime {size / 1048576:.0f} MB. Launcher: {APP / 'DWDS.exe'}")
