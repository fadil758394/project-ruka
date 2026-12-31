"""Source desktop entry point. Only the owner checkout contains this module."""
import ctypes
import os
from pathlib import Path
import runpy
import sys
import traceback

root = Path(__file__).resolve().parents[1]
local = root / "outputs/DesktopApp"
local.mkdir(parents=True, exist_ok=True)
os.chdir(root)
sys.path[:0] = [str(root), str(root / ".venv/desktop")]
sys.stdout = sys.stderr = open(local / "desktop.log", "w", encoding="utf8", buffering=1)

try:
    from tools.owner_menu import owner_menu
    studio = runpy.run_path(str(root / "packaging/windows/desktop.pyw"))
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    existing = user.FindWindowW(None, studio["TITLE"])
    if existing:
        user.ShowWindow(ctypes.c_void_p(existing), 9)
        user.SetForegroundWindow(ctypes.c_void_p(existing))
    else:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ProjectRuka.LocalStudio")
        studio["studio"](menu_factory=owner_menu, profile=local / "profile")
except Exception:
    traceback.print_exc()
    ctypes.windll.user32.MessageBoxW(0, "Startup failed. Check outputs/DesktopApp/desktop.log.", "Project Ruka", 16)
    sys.exit(1)
