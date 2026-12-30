import subprocess
from pathlib import Path
import sys
import webbrowser

import uvicorn


class Studio(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started and "--no-browser" not in sys.argv:
            webbrowser.open("http://127.0.0.1:8000/")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    ai = root / "ai-v2"
    marker = ai / "ready"
    if "--ai-runtime" not in sys.argv and marker.is_file():
        target = marker.read_text().strip()
        if target in {"cpu", "cu126", "cu128"}:
            python = ai / target / "Scripts" / "python.exe"
            try:
                result = subprocess.run([python, "-EsB", __file__, "--ai-runtime", *sys.argv[1:]], cwd=root)
                if result.returncode == 0 or result.returncode == 0xC000013A:
                    sys.exit(0)
            except KeyboardInterrupt:
                sys.exit(0)
            except OSError as error:
                print(error)
            print("AI runtime unavailable. Starting Fast DSP.")
    print("Starting Project Ruka. Keep this window open. Press Ctrl+C to stop.")
    try:
        Studio(uvicorn.Config("app.main:app", host="127.0.0.1", port=8000)).run()
    except KeyboardInterrupt:
        pass
    except (Exception, SystemExit):
        import traceback
        traceback.print_exc()
        if sys.stdin.isatty():
            input("Check that port 8000 is free. Press Enter to close.")
        raise
