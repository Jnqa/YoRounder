"""Build on the target OS with PyInstaller installed."""
import sys
import platform
import tkinterdnd2
import subprocess
from pathlib import Path

import tkinter

# PyInstaller silently omits tkinter when Tcl cannot initialize.
tkinter.Tcl().eval("info library")
options = ["--clean", "--icon", "icon.png", "--add-data", "icon.png:.", "--windowed", "--noconfirm", "--name", "YoRounder", "--collect-all",
           "imageio_ffmpeg", "--collect-all", "aiogram"]
# Only ship the native drag-and-drop extensions for the target system.
dnd = Path(tkinterdnd2.__file__).parent / "tkdnd"
target = {"win32": "win", "darwin": "osx"}.get(sys.platform, "linux")
arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(
    platform.machine().lower(), platform.machine().lower())
for folder in dnd.glob(f"{target}-{arch}*"):
    options += ["--add-data", f"{folder}:tkinterdnd2/tkdnd/{folder.name}"]
if sys.platform == "win32":
    options.append("--onefile")
subprocess.run([sys.executable, "-m", "PyInstaller", *options, "desktop.py"],
               cwd=Path(__file__).resolve().parent, check=True)
