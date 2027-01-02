"""Local-only publisher. Never expose this tool or its credentials through HTTP."""
from datetime import datetime, timedelta, timezone
import csv
import os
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
from tools import invite_codes, shared_guide

KEYS = ROOT / "ruka-cloud-keys"
BUCKET = "ruka-friends"
CODES = "ruka-codes"
WEEK = 7 * 86400


def is_owner():
    """Authenticate the process account, never an ID supplied by the browser."""
    if os.name != "nt":
        return False
    try:
        expected = (KEYS / "owner.sid").read_text(encoding="ascii").strip()
        if not re.fullmatch(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+", expected):
            return False
        output = subprocess.check_output(
            [str(Path(os.environ["SystemRoot"]) / "System32/whoami.exe"), "/user", "/fo", "csv", "/nh"],
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=5,
        )
        actual = next(csv.reader([output.decode("ascii", errors="replace").strip()]))[-1]
        return actual == expected and (KEYS / ".env").is_file()
    except (OSError, subprocess.SubprocessError, UnicodeError, KeyError, IndexError, csv.Error):
        return False


def require_owner():
    if not is_owner():
        raise PermissionError("Only the enrolled Windows account can manage this library.")


def completed_tracks():
    require_owner()
    index = ROOT / "storage/jobs.json"
    jobs = json.loads(index.read_text(encoding="utf8")) if index.exists() else {}
    for uid, job in jobs.items():
        if not re.fullmatch("[a-f0-9]{12}", uid) or job.get("status") != "completed":
            continue
        file = ROOT / "storage/jobs" / uid / "instrumental.wav"
        if file.is_file() and file.resolve() == file:
            yield job.get("title") or "Untitled", file


class Library:
    def __init__(self):
        require_owner()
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

    def sign(self, path, seconds=WEEK):
        endpoint = f"/object/sign/{BUCKET}/{path}"
        signed = self.request("POST", endpoint, json={"expiresIn": seconds}).json()["signedURL"]
        if not signed.startswith(endpoint + "?token="):
            raise RuntimeError("Unexpected signed path")
        return self.base + signed

    def copy_code(self, group):
        require_owner()
        if not re.fullmatch("[0-9a-f]{32}", group):
            raise ValueError("Unknown invite")
        record = KEYS / f"invite-{group}.json"
        data = json.loads(record.read_text())
        expiry = datetime.fromisoformat(data["expires"])
        remaining = int((expiry - datetime.now(timezone.utc)).total_seconds())
        if remaining < 1:
            raise TimeoutError("Invite expired")
        self.check()
        if self.base != "https://unkvbzkhjlcacervpcpw.supabase.co/storage/v1":
            raise RuntimeError("Owner project does not match the listener configuration")
        if data.get("code"):
            return group, data["code"]
        code = invite_codes.generate()
        path = invite_codes.filename(code)
        signed = self.sign(f"{group}/library.json", remaining)
        payload = invite_codes.seal(code, signed)
        response = httpx.post(f"{self.base}/object/{CODES}/{path}", content=payload,
                              headers={**self.headers, "Content-Type": "application/octet-stream",
                                       "Cache-Control": "0"}, timeout=30)
        if not response.is_success:
            raise RuntimeError("Code registration failed")
        try:
            data["code"] = code
            temp = record.with_suffix(".tmp")
            temp.write_text(json.dumps(data))
            temp.replace(record)
        except Exception:
            self.request("DELETE", f"/object/{CODES}", json={"prefixes": [path]})
            raise
        return group, code

    def revoke(self, group):
        require_owner()
        if not re.fullmatch("[0-9a-f]{32}", group):
            raise ValueError("Unknown invite")
        record = KEYS / f"invite-{group}.json"
        data = json.loads(record.read_text())
        count = data["count"]
        files = [f"{group}/library.json"] + [f"{group}/{i}.mp3" for i in range(count)]
        self.request("DELETE", f"/object/{BUCKET}", json={"prefixes": files})
        if data.get("code"):
            filename = invite_codes.filename(data["code"])
            self.request("DELETE", f"/object/{CODES}", json={"prefixes": [filename]})
        record.unlink()

    def create(self, tracks, *, include_lyrics=False, include_guide=False):
        require_owner()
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
                                   capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    path = f"{group}/{i}.mp3"
                    self.upload(path, mp3.read_bytes(), "audio/mpeg")
                    extras = shared_guide.prepare(source.parent, include_lyrics, include_guide)
                    items.append({"title": title, "instrumental_url": self.sign(path), **extras})
            catalog = f"{group}/library.json"
            self.upload(catalog, json.dumps({"tracks": items, "expires": int(expiry.timestamp())}).encode(), "application/json")
            return self.copy_code(group)
        except Exception:
            self.revoke(group)
            raise
