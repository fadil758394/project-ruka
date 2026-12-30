from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
STORAGE_DIR = (
    Path(os.environ.get("TMPDIR", "/tmp")) / "karaokesynth_storage"
    if IS_VERCEL
    else BASE_DIR / "storage"
)
UPLOADS_DIR = STORAGE_DIR / "uploads"
JOBS_DIR = STORAGE_DIR / "jobs"
RVC_MODELS_DIR = (
    Path(os.environ["RVC_MODELS_DIR"]).expanduser()
    if os.environ.get("RVC_MODELS_DIR", "").strip()
    else STORAGE_DIR / "rvc_models"
)
JOBS_INDEX_FILE = STORAGE_DIR / "jobs.json"
PLAYLISTS_FILE = STORAGE_DIR / "playlists.json"
BOOKMARKS_FILE = STORAGE_DIR / "bookmarks.json"
SETTINGS_FILE = STORAGE_DIR / "settings.json"

ALLOWED_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".wma", ".webm"}
MAX_UPLOAD_MB = 250
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

for _d in (STORAGE_DIR, UPLOADS_DIR, JOBS_DIR, RVC_MODELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def get_env_youtube_api_key() -> str:
    """Return YOUTUBE_API_KEY from environment or optional .env file."""
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if key:
        return key

    env_path = BASE_DIR / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "YOUTUBE_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""
