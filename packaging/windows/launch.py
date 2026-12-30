import sys
import webbrowser

import uvicorn


class Studio(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started and "--no-browser" not in sys.argv:
            webbrowser.open("http://127.0.0.1:8000/")


if __name__ == "__main__":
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
