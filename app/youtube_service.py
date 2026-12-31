from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from .config import BOOKMARKS_FILE, SETTINGS_FILE, get_env_youtube_api_key

YT_DATA_API_BASE = "https://www.googleapis.com/youtube/v3"
_YT_IO_LOCK = threading.Lock()


def _load_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def get_youtube_api_key() -> str:
    with _YT_IO_LOCK:
        settings = _load_json(SETTINGS_FILE, {})
    saved_key = str(settings.get("youtube_api_key", "")).strip()
    return saved_key or get_env_youtube_api_key()


def set_youtube_api_key(api_key: str) -> None:
    with _YT_IO_LOCK:
        settings = _load_json(SETTINGS_FILE, {})
        settings["youtube_api_key"] = api_key.strip()
        _save_json(SETTINGS_FILE, settings)


def get_youtube_status() -> dict[str, Any]:
    api_key = get_youtube_api_key()
    has_ytmusicapi = False
    try:
        import ytmusicapi  # noqa: F401

        has_ytmusicapi = True
    except Exception:
        pass
    has_yt_dlp = False
    try:
        import yt_dlp  # noqa: F401

        has_yt_dlp = True
    except Exception:
        pass
    from .separator import get_ffmpeg_binary

    download_available = has_yt_dlp and get_ffmpeg_binary() is not None
    return {
        "has_api_key": bool(api_key),
        "has_ytmusicapi": has_ytmusicapi,
        "has_yt_dlp": has_yt_dlp,
        "download_available": download_available,
        "mode": "youtube_data_api_v3" if api_key else ("ytmusicapi" if has_ytmusicapi else "unconfigured"),
        "metadata_only": not download_available,
    }


def _build_track(
    video_id: str,
    title: str,
    artist: str = "",
    album: str = "",
    duration: str = "",
    thumbnail: str = "",
    source: str = "youtube",
) -> dict[str, Any]:
    if not thumbnail and video_id:
        thumbnail = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return {
        "video_id": video_id,
        "title": title,
        "artist": artist,
        "album": album,
        "duration": duration,
        "thumbnail": thumbnail,
        "source": source,
        "yt_music_url": f"https://music.youtube.com/watch?v={video_id}",
        "youtube_url": f"https://www.youtube.com/watch?v={video_id}",
        "embed_url": f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0&modestbranding=1",
    }


def _parse_iso_duration(iso: str) -> str:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", iso or "")
    if not m:
        return ""
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    if h:
        return f"{h}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def extract_playlist_id(url_or_id: str) -> str:
    text = url_or_id.strip()
    if not text:
        return ""
    if "://" in text or "list=" in text:
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
        if qs.get("list"):
            return qs["list"][0]
    return text


def _search_via_data_api(query: str, api_key: str, limit: int = 12) -> list[dict[str, Any]]:
    with httpx.Client(timeout=12.0) as client:
        r = client.get(
            f"{YT_DATA_API_BASE}/search",
            params={
                "part": "snippet",
                "type": "video",
                "videoCategoryId": "10",  # Music
                "maxResults": min(25, max(1, limit)),
                "q": query,
                "key": api_key,
            },
        )
        r.raise_for_status()
        items = r.json().get("items", [])
        video_ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]

        durations: dict[str, str] = {}
        if video_ids:
            vr = client.get(
                f"{YT_DATA_API_BASE}/videos",
                params={
                    "part": "contentDetails",
                    "id": ",".join(video_ids),
                    "key": api_key,
                },
            )
            if vr.is_success:
                for v in vr.json().get("items", []):
                    durations[v["id"]] = _parse_iso_duration(
                        v.get("contentDetails", {}).get("duration", "")
                    )

        results = []
        for it in items:
            vid = it.get("id", {}).get("videoId", "")
            sn = it.get("snippet", {})
            thumbs = sn.get("thumbnails", {})
            thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
            results.append(
                _build_track(
                    video_id=vid,
                    title=sn.get("title", "Untitled"),
                    artist=sn.get("channelTitle", ""),
                    duration=durations.get(vid, ""),
                    thumbnail=thumb,
                    source="youtube_data_api_v3",
                )
            )
        return results


def _search_via_ytmusicapi(query: str, limit: int = 12) -> list[dict[str, Any]]:
    from ytmusicapi import YTMusic  # type: ignore

    yt = YTMusic()
    raw = yt.search(query, filter="songs", limit=limit)
    results: list[dict[str, Any]] = []
    for item in raw:
        vid = item.get("videoId")
        if not vid:
            continue
        artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name"))
        album = (item.get("album") or {}).get("name", "") if isinstance(item.get("album"), dict) else ""
        thumbs = item.get("thumbnails") or []
        thumb = thumbs[-1].get("url", "") if thumbs else ""
        results.append(
            _build_track(
                video_id=vid,
                title=item.get("title", "Untitled"),
                artist=artists,
                album=album,
                duration=item.get("duration", ""),
                thumbnail=thumb,
                source="ytmusicapi",
            )
        )
    return results


def search_tracks(query: str, limit: int = 12) -> dict[str, Any]:
    q = query.strip()
    if not q:
        return {"source": "none", "tracks": []}

    api_key = get_youtube_api_key()
    if api_key:
        try:
            tracks = _search_via_data_api(q, api_key, limit=limit)
            return {"source": "youtube_data_api_v3", "tracks": tracks}
        except Exception as exc:
            # Fall through to ytmusicapi if available
            api_err = str(exc)
    else:
        api_err = None

    try:
        tracks = _search_via_ytmusicapi(q, limit=limit)
        result: dict[str, Any] = {"source": "ytmusicapi", "tracks": tracks}
        if api_err:
            result["warning"] = f"YouTube Data API v3 gagal ({api_err}); memakai fallback ytmusicapi."
        return result
    except Exception as yt_err:
        detail = api_err or str(yt_err)
        raise RuntimeError(
            "Could not fetch YouTube Music metadata. Add a YouTube Data API v3 key in Settings or install ytmusicapi. "
            f"Details: {detail}"
        ) from yt_err


def _playlist_via_data_api(playlist_id: str, api_key: str, limit: int = 50) -> dict[str, Any]:
    with httpx.Client(timeout=15.0) as client:
        meta_r = client.get(
            f"{YT_DATA_API_BASE}/playlists",
            params={"part": "snippet", "id": playlist_id, "key": api_key},
        )
        title = "YouTube Playlist"
        if meta_r.is_success:
            items = meta_r.json().get("items", [])
            if items:
                title = items[0].get("snippet", {}).get("title", title)

        r = client.get(
            f"{YT_DATA_API_BASE}/playlistItems",
            params={
                "part": "snippet",
                "playlistId": playlist_id,
                "maxResults": min(50, max(1, limit)),
                "key": api_key,
            },
        )
        r.raise_for_status()
        tracks = []
        for it in r.json().get("items", []):
            sn = it.get("snippet", {})
            res_id = sn.get("resourceId", {})
            vid = res_id.get("videoId", "")
            if not vid:
                continue
            thumbs = sn.get("thumbnails", {})
            thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
            tracks.append(
                _build_track(
                    video_id=vid,
                    title=sn.get("title", "Untitled"),
                    artist=sn.get("videoOwnerChannelTitle", sn.get("channelTitle", "")),
                    thumbnail=thumb,
                    source="youtube_data_api_v3",
                )
            )
        return {"playlist_id": playlist_id, "title": title, "source": "youtube_data_api_v3", "tracks": tracks}


def _playlist_via_ytmusicapi(playlist_id: str, limit: int = 50) -> dict[str, Any]:
    from ytmusicapi import YTMusic  # type: ignore

    yt = YTMusic()
    pl = yt.get_playlist(playlist_id, limit=limit)
    tracks = []
    for item in pl.get("tracks", [])[:limit]:
        vid = item.get("videoId")
        if not vid:
            continue
        artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name"))
        album = (item.get("album") or {}).get("name", "") if isinstance(item.get("album"), dict) else ""
        thumbs = item.get("thumbnails") or []
        thumb = thumbs[-1].get("url", "") if thumbs else ""
        tracks.append(
            _build_track(
                video_id=vid,
                title=item.get("title", "Untitled"),
                artist=artists,
                album=album,
                duration=item.get("duration", ""),
                thumbnail=thumb,
                source="ytmusicapi",
            )
        )
    return {
        "playlist_id": playlist_id,
        "title": pl.get("title", "YouTube Music Playlist"),
        "source": "ytmusicapi",
        "tracks": tracks,
    }


def fetch_playlist(url_or_id: str, limit: int = 50) -> dict[str, Any]:
    playlist_id = extract_playlist_id(url_or_id)
    if not playlist_id:
        raise ValueError("Provide a valid YouTube Music / YouTube playlist URL or ID.")

    api_key = get_youtube_api_key()
    if api_key:
        try:
            return _playlist_via_data_api(playlist_id, api_key, limit=limit)
        except Exception as exc:
            api_err = str(exc)
    else:
        api_err = None

    try:
        result = _playlist_via_ytmusicapi(playlist_id, limit=limit)
        if api_err:
            result["warning"] = f"YouTube Data API v3 gagal ({api_err}); memakai fallback ytmusicapi."
        return result
    except Exception as yt_err:
        detail = api_err or str(yt_err)
        raise RuntimeError(f"Could not load playlist metadata: {detail}") from yt_err


def list_bookmarks() -> list[dict[str, Any]]:
    with _YT_IO_LOCK:
        data = _load_json(BOOKMARKS_FILE, [])
    return data if isinstance(data, list) else []


def add_bookmark(track: dict[str, Any]) -> list[dict[str, Any]]:
    vid = track.get("video_id", "")
    if not vid:
        raise ValueError("Track must include video_id.")
    item = _build_track(
        video_id=vid,
        title=str(track.get("title", "Untitled")),
        artist=str(track.get("artist", "")),
        album=str(track.get("album", "")),
        duration=str(track.get("duration", "")),
        thumbnail=str(track.get("thumbnail", "")),
        source=str(track.get("source", "bookmark")),
    )
    with _YT_IO_LOCK:
        raw = _load_json(BOOKMARKS_FILE, [])
        bookmarks = raw if isinstance(raw, list) else []
        bookmarks = [b for b in bookmarks if b.get("video_id") != vid]
        bookmarks.insert(0, item)
        _save_json(BOOKMARKS_FILE, bookmarks)
    return bookmarks


def remove_bookmark(video_id: str) -> list[dict[str, Any]]:
    with _YT_IO_LOCK:
        raw = _load_json(BOOKMARKS_FILE, [])
        bookmarks = [b for b in (raw if isinstance(raw, list) else []) if b.get("video_id") != video_id]
        _save_json(BOOKMARKS_FILE, bookmarks)
    return bookmarks


def download_youtube_mp3(video_id: str) -> dict[str, Any]:
    video_id = str(video_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Invalid YouTube video ID.")

    try:
        import yt_dlp
    except Exception as exc:
        raise RuntimeError("yt-dlp is not installed.") from exc

    from .separator import get_ffmpeg_binary

    ffmpeg = get_ffmpeg_binary()
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required for MP3 conversion.")

    temp_dir = tempfile.mkdtemp(prefix="ruka-youtube-")
    output_template = os.path.join(temp_dir, "%(title)s [%(id)s].%(ext)s")
    opts = {
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "ffmpeg_location": ffmpeg,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
    }

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}",
                download=True,
            )
            title = str(info.get("title") or video_id)
    except Exception as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        msg = str(exc)
        low = msg.lower()
        if "confirm you" in low and "bot" in low:
            raise RuntimeError(
                "YouTube memblokir download otomatis dari IP Google Colab (bot check). "
                "Upload file audio langsung dari perangkatmu atau jalankan backend di PC lokal."
            ) from exc
        raise RuntimeError(f"YouTube audio download failed: {msg}") from exc

    mp3_files = [
        path
        for path in Path(temp_dir).glob("*.mp3")
        if path.is_file()
    ]
    if not mp3_files:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RuntimeError("MP3 conversion finished without a usable output file.")

    mp3_path = mp3_files[0]
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .") or video_id
    download_name = f"{safe_title}.mp3"
    return {
        "path": mp3_path,
        "temp_dir": temp_dir,
        "download_name": download_name,
    }
