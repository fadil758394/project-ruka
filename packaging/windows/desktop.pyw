"""Console-free Windows launcher. Only stop a server owned by this window."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import traceback
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CHECK = "--check" in sys.argv
TITLE = "Project Ruka Studio" + (" - Test" if CHECK else "")
PORT = 18762 if CHECK else 8000
URL = f"http://127.0.0.1:{PORT}/"


def running():
    try:
        with urlopen(URL, timeout=3) as response:
            if b"<title>PROJECT RUKA" not in response.read(8192):
                raise RuntimeError(f"Port {PORT} is in use by another application.")
            return True
    except URLError as exc:
        if getattr(exc.reason, "winerror", None) == 10061:
            return False
        raise


def studio(menu_factory=None, profile=None):
    # Both Python versions supply their own native cffi extension.
    sys.path.append(str(ROOT / "desktop"))
    import uvicorn
    import webview

    server = None
    loaded = threading.Event()
    try:
        if not running():
            server = uvicorn.Server(uvicorn.Config(
                "app.main:app", host="127.0.0.1", port=PORT, log_config=None))
            worker = threading.Thread(target=server.run, daemon=True)
            worker.start()
            for _ in range(1200):
                if server.started or not worker.is_alive():
                    break
                time.sleep(.1)
            if not server.started or not running():
                raise RuntimeError("Studio server did not start.")
            print("Started server", PORT, sys.executable)
        else:
            print("Reusing running studio", PORT)

        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window(TITLE, URL, width=1220, height=810,
                                       min_size=(780, 540), background_color="#0f172a")

        def on_load():
            if window.evaluate_js("!!document.getElementById('engineSelect')"):
                loaded.set()
                print("Studio loaded")
            if CHECK:
                window.destroy()

        window.events.loaded += on_load
        if menu_factory:
            window.menu = menu_factory(window)
        webview.start(gui="edgechromium", private_mode=False,
                      storage_path=str(profile or ROOT / "storage" / "webview"),
                      icon=str(ROOT / "Ruka.ico"))
        if CHECK and not loaded.is_set():
            raise RuntimeError("Studio controls missing")
    finally:
        if server:
            server.should_exit = True
            worker.join(timeout=15)
            print("Server stopped", not worker.is_alive())


def main():
    os.chdir(ROOT)
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    existing = user.FindWindowW(None, TITLE)
    if existing:
        user.ShowWindow(ctypes.c_void_p(existing), 9)
        user.SetForegroundWindow(ctypes.c_void_p(existing))
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ProjectRuka.Studio")
    ai = ROOT / "ai-v2"
    if "--ai-runtime" not in sys.argv and (ai / "ready").is_file():
        target = (ai / "ready").read_text().strip()
        if target in {"cpu", "cu126", "cu128"}:
            python = ai / target / "Scripts" / "pythonw.exe"
            if python.is_file():
                try:
                    result = subprocess.run([python, "-EsB", __file__, "--ai-runtime", *sys.argv[1:]])
                    if result.returncode == 0:
                        return
                except OSError:
                    traceback.print_exc()
                print("AI launch failed, retrying with offline runtime")
    studio()


if __name__ == "__main__":
    sys.stdout = sys.stderr = open(ROOT / ("desktop-check.log" if CHECK else "desktop.log"),
                                   "a" if "--ai-runtime" in sys.argv else "w",
                                   encoding="utf-8", buffering=1)
    try:
        main()
    except Exception as exc:
        traceback.print_exc()
        if not CHECK and "--ai-runtime" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(
                0, f"{exc}\nCheck Microsoft Edge WebView2 or open Project Ruka Browser from Start.\n"
                f"Details: {ROOT / 'desktop.log'}", TITLE, 16)
        sys.exit(1)
