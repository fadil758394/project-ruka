"""Local-only publisher. Never expose this tool or its credentials through HTTP."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.separator import get_ffmpeg_binary

KEYS = ROOT / "ruka-cloud-keys"
BUCKET = "ruka-friends"
WEEK = 7 * 86400


class Library:
    def __init__(self):
        settings = {}
        for line in (KEYS / ".env").read_text(encoding="utf-8-sig").splitlines():
            name, _, value = line.partition("=")
            settings[name.strip()] = value.strip().strip(chr(34)).strip("'")
        origin = settings["SUPABASE_URL"].rstrip("/")
        if not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co", origin):
            raise ValueError("Invalid Supabase origin")
        self.base = origin + "/storage/v1"
        key = settings["SUPABASE_SECRET_KEY"]
        self.headers = {"apikey": key}
        if not key.startswith("sb_"):
            self.headers["Authorization"] = "Bearer " + key

    def request(self, method, path, **kwargs):
        r = httpx.request(method, self.base + path, headers=self.headers, timeout=120, **kwargs)
        if not r.is_success:
            raise RuntimeError(f"Storage returned HTTP {r.status_code}")
        return r

    def check(self):
        if self.request("GET", "/bucket/" + BUCKET).json().get("public") is not False:
            raise RuntimeError("Bucket must be private")

    def upload(self, path, data, kind):
        response = httpx.post(f"{self.base}/object/{BUCKET}/{path}", content=data,
                              headers={**self.headers, "Content-Type": kind, "Cache-Control": "0"},
                              timeout=180)
        if not response.is_success:
            raise RuntimeError(f"Upload returned HTTP {response.status_code}")

    def sign(self, path):
        endpoint = f"/object/sign/{BUCKET}/{path}"
        signed = self.request("POST", endpoint, json={"expiresIn": WEEK}).json()["signedURL"]
        if not signed.startswith(endpoint + "?token="):
            raise RuntimeError("Unexpected signed path")
        return self.base + signed

    def revoke(self, group):
        if not re.fullmatch("[0-9a-f]{32}", group):
            raise ValueError("Unknown invite")
        record = KEYS / f"invite-{group}.json"
        count = json.loads(record.read_text())["count"]
        files = [f"{group}/library.json"] + [f"{group}/{i}.mp3" for i in range(count)]
        self.request("DELETE", f"/object/{BUCKET}", json={"prefixes": files})
        record.unlink()

    def create(self, tracks):
        self.check()
        group = secrets.token_hex(16)
        record = KEYS / f"invite-{group}.json"
        expiry = datetime.now(timezone.utc) + timedelta(seconds=WEEK)
        record.write_text(json.dumps({"count": len(tracks), "expires": expiry.isoformat()}))
        items = []
        try:
            for i, (title, source) in enumerate(tracks):
                with tempfile.TemporaryDirectory() as folder:
                    mp3 = Path(folder) / "instrumental.mp3"
                    subprocess.run([get_ffmpeg_binary(), "-nostdin", "-v", "error",
                                    "-i", str(source), "-map", "0:a:0", "-map_metadata", "-1",
                                    "-map_chapters", "-1", "-b:a", "160k", str(mp3)],
                                   capture_output=True, check=True)
                    path = f"{group}/{i}.mp3"
                    self.upload(path, mp3.read_bytes(), "audio/mpeg")
                    items.append({"title": title, "instrumental_url": self.sign(path)})
            catalog = f"{group}/library.json"
            self.upload(catalog, json.dumps({"tracks": items, "expires": int(expiry.timestamp())}).encode(), "application/json")
            return group, self.sign(catalog)
        except Exception:
            self.revoke(group)
            raise


def main():
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    window = tk.Tk()
    window.title("Project Ruka | Private library owner")
    window.geometry("640x550")
    tk.Label(window, text="Select instrumentals to share for seven days", font=("Segoe UI", 14)).pack(pady=8)
    tk.Label(window, text="Only the titles you approve and instrumental MP3s will be uploaded.\nAnyone with the link can play, save or forward them. Share only authorized tracks.").pack()
    songs = tk.Listbox(window, selectmode="extended", exportselection=False, width=78)
    songs.pack(pady=8)
    paths = []
    index = ROOT / "storage/jobs.json"
    jobs = json.loads(index.read_text(encoding="utf8")) if index.exists() else {}
    for uid, job in jobs.items():
        if not re.fullmatch("[a-f0-9]{12}", uid) or job.get("status") != "completed":
            continue
        file = ROOT / "storage/jobs" / uid / "instrumental.wav"
        if file.is_file():
            paths.append(file)
            songs.insert("end", job.get("title") or "Untitled")
    if not paths:
        songs.insert("end", "Process a track in the local studio, then reopen this tool.")
    links = tk.Listbox(window, width=78, height=5, exportselection=False)
    groups = []

    def refresh():
        links.delete(0, "end")
        groups.clear()
        for file in sorted(KEYS.glob("invite-*.json")):
            data = json.loads(file.read_text())
            groups.append(file.stem[7:])
            links.insert("end", f"{groups[-1][:8]}    {data['count']} tracks    expires {data['expires'][:16]} UTC")

    def perform(action):
        try:
            action()
        except Exception as exc:
            messagebox.showerror("Storage error", f"{type(exc).__name__}. Check your connection and private bucket.")
        finally:
            refresh()

    def copy(link):
        window.clipboard_clear()
        window.clipboard_append(link)
        messagebox.showinfo("Private invite", "Link copied. Send privately and clear the clipboard. Saved or cached copies may survive revocation.")

    def publish():
        selected = songs.curselection()
        if not paths or not selected:
            return
        tracks = []
        for i in selected:
            title = simpledialog.askstring("Shared title", "Check the title for private details:", initialvalue=songs.get(i))
            if not title or not title.strip():
                return
            tracks.append((title.strip()[:120], paths[i]))
        if messagebox.askyesno("Confirm upload", f"Share {len(tracks)} instrumentals via a new seven-day link?"):
            group, link = Library().create(tracks)
            window.title(f"Project Ruka | Latest invite {group[:8]}")
            copy(link)

    def revoke():
        if links.curselection() and messagebox.askyesno("Revoke", "Delete this invite and its shared copies? Local files stay unchanged."):
            Library().revoke(groups[links.curselection()[0]])

    tk.Button(window, text="Create invite and copy link", command=lambda: perform(publish)).pack()
    tk.Label(window, text="Revoke to delete stored copies. Cached and downloaded files may remain.").pack(pady=10)
    links.pack()
    tk.Button(window, text="Revoke selected invite and remove shared copies", command=lambda: perform(revoke)).pack(pady=8)
    refresh()
    window.mainloop()


if __name__ == "__main__":
    main()
