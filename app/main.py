from __future__ import annotations

import hmac
import ipaddress
import os
import re
import shutil
import uuid as _uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .cloud_service import (
    delete_cloud_track,
    get_cloud_access_pin,
    get_cloud_status,
    list_cloud_tracks,
    publish_job_to_cloud,
)
from .config import (
    ALLOWED_BG_IMAGE_EXTENSIONS,
    ALLOWED_BG_VIDEO_EXTENSIONS,
    ALLOWED_EXTENSIONS,
    IS_VERCEL,
    JOBS_DIR,
    MAX_BG_UPLOAD_BYTES,
    MAX_BG_UPLOAD_MB,
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_MB,
    STATIC_DIR,
    VIDEOS_DIR,
)
from .lyrics_service import (
    align_plain_lyrics_to_lrc,
    detect_whisper_available,
    generate_whisper_lrc,
    romanize_lrc_lines,
    search_lrclib,
)
from .video_service import (
    delete_video_job,
    detect_video_capabilities,
    extract_pitch_bars_for_job,
    get_job_preview_data,
    get_video_job,
    list_video_jobs,
    start_video_job,
)
from .separator import (
    create_playlist,
    create_upload_path,
    delete_job,
    delete_playlist,
    detect_ai_capabilities,
    encode_mp3,
    get_job,
    list_jobs,
    list_playlists,
    rename_playlist,
    set_job_folder,
    start_separation_job,
)
from .youtube_service import (
    add_bookmark,
    download_youtube_mp3,
    fetch_playlist,
    get_youtube_status,
    list_bookmarks,
    remove_bookmark,
    search_tracks,
    set_youtube_api_key,
)
from app.rvc_service import (
    delete_rvc_model,
    detect_rvc_capabilities,
    import_rvc_model_from_upload,
    import_rvc_model_from_url,
    list_rvc_models,
    run_rvc_voice_cover,
)

app = FastAPI(title="PROJECT RUKA", version="1.1.0")

_DEFAULT_ALLOWED_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1",
    "http://localhost",
]
_EXTRA_ALLOWED_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.environ.get("ALLOWED_ORIGINS", "").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(_DEFAULT_ALLOWED_ORIGINS + _EXTRA_ALLOWED_ORIGINS)),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Ruka-Pin", "ngrok-skip-browser-warning"],
)


class YouTubeSettingsBody(BaseModel):
    api_key: str = ""


class BookmarkBody(BaseModel):
    video_id: str
    title: str
    artist: str = ""
    album: str = ""
    duration: str = ""
    thumbnail: str = ""
    source: str = "youtube"


class PlaylistBody(BaseModel):
    name: str


class JobFolderBody(BaseModel):
    folder_id: str | None = None


class WhisperLyricsBody(BaseModel):
    language: str = ""
    model_size: str = "small"


class SaveLyricsBody(BaseModel):
    lrc: str = ""
    offset: float | None = None


class RomanizeLyricsBody(BaseModel):
    lines: list[str] = []


class AlignLyricsBody(BaseModel):
    timed_lrc: str = ""
    plain_lyrics: str = ""
    mode: str = "smart"


class PublishCloudBody(BaseModel):
    lrc: str = ""
    folder_name: str = ""
    lrc_offset: float = 0.0
    published_by: str = ""


_LOCAL_CLIENT_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _is_local_host(host: str) -> bool:
    clean = (host or "").strip().strip("[]").split("%", 1)[0]
    if not clean:
        return False
    if clean in _LOCAL_CLIENT_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(clean)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _content_disposition_attachment(name: str, ext: str) -> dict[str, str]:
    """Build an RFC 5987 HTTP-safe Content-Disposition header supporting Unicode titles (e.g. Japanese)."""
    clean_name = (name or "download").replace('"', "_").replace("\r", "").replace("\n", "")
    full_utf8 = f"{clean_name}.{ext}"
    ascii_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", clean_name).strip("._-") or "download"
    return {
        "Content-Disposition": (
            f'attachment; filename="{ascii_stem}.{ext}"; filename*=UTF-8\'\'{quote(full_utf8)}'
        )
    }


def _is_proxied_request(request: Request) -> bool:
    return bool(
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for")
        or request.headers.get("forwarded")
        or request.headers.get("x-real-ip")
    )


def _is_local_request(request: Request) -> bool:
    if IS_VERCEL or _is_proxied_request(request):
        return False
    host = request.client.host if request.client else ""
    return _is_local_host(host)


@app.get("/api/health")
def health(request: Request) -> dict[str, Any]:
    return {
        "status": "ok",
        "ai": {**detect_ai_capabilities(), "whisper_available": detect_whisper_available()},
        "rvc": detect_rvc_capabilities(),
        "video": detect_video_capabilities(),
        "youtube": get_youtube_status(),
        "cloud": get_cloud_status(),
        "deployment": {
            "is_vercel": IS_VERCEL,
            "studio_upload_enabled": not IS_VERCEL,
            "video_render_enabled": not IS_VERCEL,
            "can_edit_api_key": _is_local_request(request),
            "can_publish_cloud": not IS_VERCEL,
            "max_upload_mb": MAX_UPLOAD_MB,
        },
    }


# ---------- Local Audio Separation API ----------


@app.get("/api/jobs")
def api_list_jobs() -> dict[str, Any]:
    return {"jobs": list_jobs()}


@app.get("/api/playlists")
def api_list_playlists() -> dict[str, Any]:
    return {"playlists": list_playlists()}


@app.post("/api/playlists")
def api_create_playlist(body: PlaylistBody) -> dict[str, Any]:
    try:
        item = create_playlist(body.name)
        return {"playlist": item, "playlists": list_playlists()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/playlists/{playlist_id}")
def api_rename_playlist(playlist_id: str, body: PlaylistBody) -> dict[str, Any]:
    try:
        item = rename_playlist(playlist_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="Folder not found")
    return {"playlist": item, "playlists": list_playlists()}


@app.delete("/api/playlists/{playlist_id}")
def api_delete_playlist(playlist_id: str) -> dict[str, Any]:
    if not delete_playlist(playlist_id):
        raise HTTPException(status_code=404, detail="Folder not found")
    return {"deleted": True, "playlists": list_playlists()}


@app.patch("/api/jobs/{job_id}/folder")
def api_set_job_folder(job_id: str, body: JobFolderBody) -> dict[str, Any]:
    try:
        job = set_job_folder(job_id, body.folder_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str) -> dict[str, Any]:
    if not delete_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"deleted": True, "id": job_id}


@app.post("/api/separate")
async def api_separate(
    file: UploadFile = File(...),
    engine: str = Form("fast_dsp"),
    mode: str = Form("2stems"),
    model_name: str = Form("htdemucs"),
    strength: float = Form(0.88),
    low_cut_hz: float = Form(150.0),
    high_cut_hz: float = Form(6500.0),
    folder_id: str = Form(""),
) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail=(
                "Local AI Studio separation is disabled on Vercel Serverless "
                "(4.5 MB upload limit & ephemeral storage). Run locally via setup_and_run.bat "
                "or use Live Tab Reducer + YouTube Music Hub."
            ),
        )

    filename = file.filename or "audio.wav"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    if engine not in {"fast_dsp", "demucs"}:
        raise HTTPException(status_code=400, detail="engine must be 'fast_dsp' or 'demucs'")

    if mode not in {"2stems", "4stems"}:
        mode = "2stems"

    if model_name not in {"htdemucs", "htdemucs_ft", "mdx_extra"}:
        model_name = "htdemucs"

    if engine == "demucs":
        caps = detect_ai_capabilities()
        if not caps["demucs_available"]:
            raise HTTPException(
                status_code=400,
                detail="Demucs AI engine is not installed yet. Run install_ai.bat or switch to Fast DSP.",
            )

    upload_path = create_upload_path(filename)
    total_bytes = 0
    try:
        with upload_path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds {MAX_UPLOAD_MB} MB upload limit.",
                    )
                out.write(chunk)
    except HTTPException:
        if upload_path.exists():
            upload_path.unlink(missing_ok=True)
        raise

    if total_bytes == 0:
        upload_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    job = start_separation_job(
        original_filename=filename,
        upload_path=upload_path,
        engine=engine,
        mode=mode,
        model_name=model_name,
        strength=max(0.1, min(1.0, strength)),
        low_cut_hz=max(60.0, min(400.0, low_cut_hz)),
        high_cut_hz=max(2000.0, min(12000.0, high_cut_hz)),
        folder_id=folder_id or None,
    )
    return job


@app.get("/api/jobs/{job_id}/stems/{stem_name}")
def api_get_stem(
    job_id: str,
    stem_name: str,
    format: str = Query("wav", pattern="^(wav|mp3)$"),
    download: bool = Query(False),
):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    stem_file = job.get("stems", {}).get(stem_name)
    if not stem_file:
        raise HTTPException(status_code=404, detail=f"Stem '{stem_name}' not available")

    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    wav_path = (job_dir / stem_file).resolve()
    if not wav_path.is_relative_to(jobs_root):
        raise HTTPException(status_code=400, detail="Invalid stem path")
    if not wav_path.exists():
        raise HTTPException(status_code=404, detail="Stem file missing on disk")

    safe_title = job.get("title", "track")
    if format == "mp3":
        mp3_path = job_dir / f"{stem_name}.mp3"
        if not mp3_path.exists():
            ok = encode_mp3(wav_path, mp3_path)
            if not ok:
                raise HTTPException(
                    status_code=501,
                    detail="MP3 export requires ffmpeg (install imageio-ffmpeg or system ffmpeg). Download WAV instead.",
                )
        headers = _content_disposition_attachment(f"{safe_title}_{stem_name}", "mp3") if download else None
        return FileResponse(mp3_path, media_type="audio/mpeg", headers=headers)

    headers = _content_disposition_attachment(f"{safe_title}_{stem_name}", "wav") if download else None
    return FileResponse(wav_path, media_type="audio/wav", headers=headers)


# ---------- YouTube Music Metadata Hub API ----------


@app.get("/api/youtube/status")
def api_youtube_status() -> dict[str, Any]:
    return get_youtube_status()


@app.post("/api/youtube/settings")
def api_youtube_settings(body: YouTubeSettingsBody, request: Request) -> dict[str, Any]:
    if not _is_local_request(request):
        raise HTTPException(
            status_code=403,
            detail="Updating YOUTUBE_API_KEY via UI is restricted to localhost. Set YOUTUBE_API_KEY in environment variables instead.",
        )
    set_youtube_api_key(body.api_key)
    return get_youtube_status()


@app.get("/api/youtube/search")
def api_youtube_search(q: str = Query(..., min_length=1), limit: int = Query(12, ge=1, le=25)) -> dict[str, Any]:
    try:
        return search_tracks(q, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/youtube/playlist")
def api_youtube_playlist(url: str = Query(..., min_length=3), limit: int = Query(50, ge=1, le=50)) -> dict[str, Any]:
    try:
        return fetch_playlist(url, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/youtube/download/{video_id}")
def api_youtube_download(
    video_id: str,
    background_tasks: BackgroundTasks,
) -> FileResponse:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="YouTube MP3 download is available only on the local/persistent server.",
        )
    try:
        result = download_youtube_mp3(video_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    background_tasks.add_task(
        shutil.rmtree,
        result["temp_dir"],
        True,
    )
    return FileResponse(
        result["path"],
        media_type="audio/mpeg",
        filename=result["download_name"],
    )


class YouTubeSeparateBody(BaseModel):
    video_id: str
    engine: str = "demucs"
    mode: str = "2stems"
    model_name: str = "htdemucs"
    strength: float = 0.88
    low_cut_hz: float = 150.0
    high_cut_hz: float = 6500.0
    folder_id: str = ""


@app.post("/api/youtube/separate")
def api_youtube_separate(body: YouTubeSeparateBody) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="YouTube-to-AI separation is available only on the local/GPU backend server.",
        )

    engine = body.engine if body.engine in {"fast_dsp", "demucs"} else "fast_dsp"
    mode = body.mode if body.mode in {"2stems", "4stems"} else "2stems"
    model_name = body.model_name if body.model_name in {"htdemucs", "htdemucs_ft", "mdx_extra"} else "htdemucs"

    if engine == "demucs":
        caps = detect_ai_capabilities()
        if not caps["demucs_available"]:
            engine = "fast_dsp"
            mode = "2stems"

    try:
        result = download_youtube_mp3(body.video_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    upload_path = create_upload_path(result["download_name"])
    try:
        shutil.copy2(result["path"], upload_path)
    finally:
        shutil.rmtree(result["temp_dir"], ignore_errors=True)

    return start_separation_job(
        original_filename=result["download_name"],
        upload_path=upload_path,
        engine=engine,
        mode=mode,
        model_name=model_name,
        strength=max(0.1, min(1.0, body.strength)),
        low_cut_hz=max(60.0, min(400.0, body.low_cut_hz)),
        high_cut_hz=max(2000.0, min(12000.0, body.high_cut_hz)),
        folder_id=body.folder_id or None,
    )


# ---------- RVC Voice Cover API ----------


class RvcImportUrlBody(BaseModel):
    name: str
    url: str


class RvcConvertBody(BaseModel):
    model_id: str
    f0_up_key: int = 0
    f0_method: str = "rmvpe"
    index_rate: float = 0.75


@app.get("/api/rvc/models")
def api_list_rvc_models() -> dict[str, Any]:
    return {
        "models": list_rvc_models(),
        **detect_rvc_capabilities(),
    }


@app.post("/api/rvc/models/import-url")
def api_import_rvc_url(body: RvcImportUrlBody) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="Import model RVC hanya tersedia di backend GPU (Google Colab / PC lokal).",
        )
    try:
        model = import_rvc_model_from_url(body.name, body.url)
        return {"model": model, "models": list_rvc_models()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


MAX_RVC_UPLOAD_MB = 500
MAX_RVC_UPLOAD_BYTES = MAX_RVC_UPLOAD_MB * 1024 * 1024


@app.post("/api/rvc/models/upload")
async def api_upload_rvc_model(
    file: UploadFile = File(...),
    name: str = Form(""),
) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="Upload model RVC hanya tersedia di backend GPU (Google Colab / PC lokal).",
        )
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > MAX_RVC_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File model RVC melebihi batas {MAX_RVC_UPLOAD_MB} MB.",
            )
        chunks.append(chunk)
    content = b"".join(chunks)
    try:
        model = import_rvc_model_from_upload(name, file.filename or "model.zip", content)
        return {"model": model, "models": list_rvc_models()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.delete("/api/rvc/models/{model_id}")
def api_delete_rvc_model(model_id: str) -> dict[str, Any]:
    if not delete_rvc_model(model_id):
        raise HTTPException(status_code=404, detail="RVC model not found")
    return {"deleted": True, "models": list_rvc_models()}


@app.post("/api/jobs/{job_id}/rvc")
def api_run_rvc_cover(job_id: str, body: RvcConvertBody) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="Konversi RVC hanya tersedia di backend GPU (Google Colab / PC lokal).",
        )
    try:
        updated_job = run_rvc_voice_cover(
            job_id=job_id,
            model_id=body.model_id,
            f0_up_key=body.f0_up_key,
            f0_method=body.f0_method,
            index_rate=body.index_rate,
        )
        return {"job": updated_job}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/youtube/bookmarks")
def api_list_bookmarks() -> dict[str, Any]:
    return {"bookmarks": list_bookmarks()}


@app.post("/api/youtube/bookmarks")
def api_add_bookmark(body: BookmarkBody) -> dict[str, Any]:
    try:
        return {"bookmarks": add_bookmark(body.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/youtube/bookmarks/{video_id}")
def api_remove_bookmark(video_id: str) -> dict[str, Any]:
    return {"bookmarks": remove_bookmark(video_id)}


# ---------- Synced Lyrics API (LRCLIB + Local Whisper AI) ----------


@app.post("/api/lyrics/romanize")
def api_romanize_lyrics(body: RomanizeLyricsBody) -> dict[str, Any]:
    return romanize_lrc_lines(body.lines[:500])


@app.post("/api/lyrics/align")
def api_align_lyrics(body: AlignLyricsBody) -> dict[str, Any]:
    if len(body.timed_lrc) > 150_000 or len(body.plain_lyrics) > 150_000:
        raise HTTPException(status_code=413, detail="Lyrics payload exceeds 150 KB limit.")
    mode = "index" if body.mode == "index" else "smart"
    try:
        return align_plain_lyrics_to_lrc(body.timed_lrc, body.plain_lyrics, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/lyrics/search")
def api_search_lyrics(
    q: str = Query(..., min_length=1),
    duration: float | None = Query(None, ge=0),
) -> dict[str, Any]:
    try:
        return search_lrclib(q, duration_sec=duration)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LRCLIB search failed: {exc}") from exc


@app.get("/api/jobs/{job_id}/lyrics")
def api_get_job_lyrics(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    jobs_root = JOBS_DIR.resolve()
    lrc_path = (JOBS_DIR / job_id / "lyrics.lrc").resolve()
    if not lrc_path.is_relative_to(jobs_root) or not lrc_path.exists():
        return {"lrc": None}
    return {"lrc": lrc_path.read_text(encoding="utf-8", errors="ignore"), "source": "saved"}


@app.put("/api/jobs/{job_id}/lyrics")
def api_save_job_lyrics(job_id: str, body: SaveLyricsBody) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(status_code=501, detail="Saving local lyrics requires the local backend.")
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    if not job_dir.is_relative_to(jobs_root) or not job_dir.exists():
        raise HTTPException(status_code=404, detail="Job directory missing on disk.")
    lrc_path = job_dir / "lyrics.lrc"
    offset_path = job_dir / "lyrics.offset"
    if body.offset is not None and not -3600 <= body.offset <= 3600:
        raise HTTPException(status_code=400, detail="Invalid lyrics offset")
    clean = (body.lrc or "").strip()
    if clean:
        lrc_path.write_text(clean, encoding="utf-8")
    elif lrc_path.exists():
        lrc_path.unlink()
    if clean and body.offset is not None:
        offset_path.write_text(str(body.offset), encoding="ascii")
    elif not clean:
        offset_path.unlink(missing_ok=True)
    return {"saved": True, "has_lrc": bool(clean)}


@app.post("/api/jobs/{job_id}/lyrics/whisper")
def api_generate_whisper_lyrics(job_id: str, body: WhisperLyricsBody) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="Whisper AI lyrics generation is disabled on Vercel Serverless. Connect to your local GPU backend via Backend URL.",
        )

    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    stems = job.get("stems") or {}
    stem_file = stems.get("vocals") or stems.get("original")
    if not stem_file:
        raise HTTPException(status_code=400, detail="No vocal or original stem available for transcription.")

    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    audio_path = (job_dir / stem_file).resolve()
    if not audio_path.is_relative_to(jobs_root) or not audio_path.exists():
        raise HTTPException(status_code=404, detail="Audio stem file missing on disk.")

    try:
        result = generate_whisper_lrc(
            audio_path,
            language=body.language or None,
            model_size=body.model_size or "small",
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Whisper transcription failed: {exc}") from exc

    if result.get("lrc"):
        (job_dir / "lyrics.lrc").write_text(result["lrc"], encoding="utf-8")

    return result


# ---------- Cloud Karaoke Library API (Firestore + Cloudflare R2) ----------


def _check_cloud_pin(request: Request) -> None:
    expected = get_cloud_access_pin()
    if not expected:
        return
    if _is_local_request(request):
        return
    provided = (request.headers.get("x-ruka-pin") or "").strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Cloud Library PIN required.")


@app.get("/api/cloud/tracks")
def api_list_cloud_tracks(request: Request) -> dict[str, Any]:
    _check_cloud_pin(request)
    try:
        return {"tracks": list_cloud_tracks(), "status": get_cloud_status()}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load Cloud Library: {exc}") from exc


def _authorize_cloud_write(request: Request, action: str) -> None:
    if IS_VERCEL:
        raise HTTPException(
            status_code=403,
            detail=f"{action} cannot run on Vercel directly. Open http://127.0.0.1:8000 on your laptop or connect your local GPU via 🔌 Backend.",
        )
    if _is_local_request(request):
        return
    expected = get_cloud_access_pin()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail=f"Remote {action.lower()} requires CLOUD_ACCESS_PIN to be configured on the backend.",
        )
    provided = (request.headers.get("x-ruka-pin") or "").strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail=f"Cloud Library PIN required for remote {action.lower()}.",
        )


@app.post("/api/jobs/{job_id}/publish")
def api_publish_job(job_id: str, body: PublishCloudBody, request: Request) -> dict[str, Any]:
    _authorize_cloud_write(request, "Publishing")

    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Only completed jobs can be published.")

    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    if not job_dir.is_relative_to(jobs_root) or not job_dir.exists():
        raise HTTPException(status_code=404, detail="Job directory missing on disk.")

    try:
        track = publish_job_to_cloud(
            job=job,
            job_dir=job_dir,
            lrc_text=body.lrc,
            folder_name=body.folder_name,
            lrc_offset=body.lrc_offset,
            published_by=body.published_by,
        )
        return {"published": True, "track": track}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Cloud publish failed: {exc}") from exc


@app.delete("/api/cloud/tracks/{track_id}")
def api_delete_cloud_track(track_id: str, request: Request) -> dict[str, Any]:
    _authorize_cloud_write(request, "Deleting")
    try:
        delete_cloud_track(track_id)
        return {"deleted": True, "id": track_id}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Cloud delete failed: {exc}") from exc


# ---------- YouTube Lyrics Video Studio API ----------


@app.get("/api/video/capabilities")
def api_video_capabilities() -> dict[str, Any]:
    return {
        **detect_video_capabilities(),
        "enabled": not IS_VERCEL,
        "max_bg_upload_mb": MAX_BG_UPLOAD_MB,
    }


@app.get("/api/video/jobs")
def api_list_video_jobs() -> dict[str, Any]:
    return {"videos": list_video_jobs(public=True)}


@app.get("/api/video/jobs/{video_id}")
def api_get_video_job(video_id: str) -> dict[str, Any]:
    rec = get_video_job(video_id, public=True)
    if not rec:
        raise HTTPException(status_code=404, detail="Video job not found")
    return rec


@app.delete("/api/video/jobs/{video_id}")
def api_delete_video_job(video_id: str) -> dict[str, Any]:
    if not delete_video_job(video_id):
        raise HTTPException(status_code=404, detail="Video job not found")
    return {"deleted": True, "id": video_id}


@app.get("/api/video/source/{job_id}")
def api_video_source_info(job_id: str) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(status_code=501, detail="Video studio requires the local server.")
    try:
        return get_job_preview_data(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/jobs/{job_id}/pitch-guide")
def api_job_pitch_guide(job_id: str) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(status_code=501, detail="Pitch guide extraction requires the local server.")
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    jobs_root = JOBS_DIR.resolve()
    job_dir = (JOBS_DIR / job_id).resolve()
    if not job_dir.is_relative_to(jobs_root) or not job_dir.exists():
        raise HTTPException(status_code=404, detail="Job directory missing")
    bars = extract_pitch_bars_for_job(job_dir)
    return {"job_id": job_id, "bars": bars}


@app.post("/api/video/render")
async def api_render_video(
    job_id: str = Form(...),
    title: str = Form(""),
    artist: str = Form(""),
    channel_name: str = Form(""),
    lrc_text: str = Form(""),
    romaji_text: str = Form(""),
    translation_text: str = Form(""),
    lrc_offset: float = Form(0.0),
    audio_mode: str = Form("instrumental"),
    guide_vocal_pct: float = Form(15.0),
    key_shift: int = Form(0),
    format_id: str = Form("youtube_1080p"),
    fps: int = Form(30),
    theme_id: str = Form("midnight_neon"),
    font_name: str = Form("Meiryo"),
    karaoke_style: str = Form("sweep"),
    visualizer: str = Form("wave"),
    lyric_scale: float = Form(1.0),
    show_romaji: bool = Form(True),
    show_prev_next: bool = Form(True),
    show_title_card: bool = Form(True),
    show_countdown: bool = Form(True),
    show_pitch_guide: bool = Form(True),
    bg_blur: int = Form(0),
    bg_dim: float = Form(0.25),
    bg_file: UploadFile | None = File(None),
) -> dict[str, Any]:
    if IS_VERCEL:
        raise HTTPException(
            status_code=501,
            detail="Lyrics video rendering requires the local FFmpeg backend (run setup_and_run.bat).",
        )

    bg_tmp: Path | None = None
    bg_is_video = False
    if bg_file is not None and bg_file.filename:
        ext = Path(bg_file.filename).suffix.lower()
        if ext in ALLOWED_BG_IMAGE_EXTENSIONS:
            bg_is_video = False
        elif ext in ALLOWED_BG_VIDEO_EXTENSIONS:
            bg_is_video = True
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unsupported background format '{ext}'. "
                    f"Allowed images: {', '.join(sorted(ALLOWED_BG_IMAGE_EXTENSIONS))}; "
                    f"videos: {', '.join(sorted(ALLOWED_BG_VIDEO_EXTENSIONS))}"
                ),
            )
        bg_tmp = VIDEOS_DIR / f"_bg_{_uuid.uuid4().hex[:10]}{ext}"
        total = 0
        try:
            with bg_tmp.open("wb") as out:
                while chunk := await bg_file.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_BG_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"Background file exceeds {MAX_BG_UPLOAD_MB} MB limit.",
                        )
                    out.write(chunk)
        except HTTPException:
            bg_tmp.unlink(missing_ok=True)
            raise
        if total == 0:
            bg_tmp.unlink(missing_ok=True)
            bg_tmp = None

    try:
        return start_video_job(
            job_id=job_id,
            title=title,
            artist=artist,
            channel_name=channel_name,
            lrc_text=lrc_text,
            romaji_text=romaji_text,
            translation_text=translation_text,
            lrc_offset=max(-3600.0, min(3600.0, float(lrc_offset))),
            audio_mode=audio_mode,
            guide_vocal_pct=max(0.0, min(100.0, float(guide_vocal_pct))),
            key_shift=max(-6, min(6, int(key_shift))),
            format_id=format_id,
            fps=fps,
            theme_id=theme_id,
            font_name=font_name,
            karaoke_style=karaoke_style,
            visualizer=visualizer,
            lyric_scale=max(0.7, min(1.5, float(lyric_scale))),
            show_romaji=show_romaji,
            show_prev_next=show_prev_next,
            show_title_card=show_title_card,
            show_countdown=show_countdown,
            show_pitch_guide=show_pitch_guide,
            bg_upload_path=bg_tmp,
            bg_is_video=bg_is_video,
            bg_blur=bg_blur,
            bg_dim=bg_dim,
        )
    except ValueError as exc:
        if bg_tmp and bg_tmp.exists():
            bg_tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        if bg_tmp and bg_tmp.exists():
            bg_tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/video/jobs/{video_id}/file/{kind}")
def api_get_video_file(
    video_id: str,
    kind: str,
    download: bool = Query(False),
):
    if kind not in {"mp4", "srt", "ass", "thumbnail", "metadata"}:
        raise HTTPException(status_code=400, detail="kind must be mp4, srt, ass, thumbnail, or metadata")
    rec = get_video_job(video_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Video job not found")
    filename = (rec.get("files") or {}).get(kind)
    if not filename:
        raise HTTPException(status_code=404, detail=f"File '{kind}' not available")

    videos_root = VIDEOS_DIR.resolve()
    target = (VIDEOS_DIR / video_id / filename).resolve()
    if not target.is_relative_to(videos_root) or not target.is_file():
        raise HTTPException(status_code=404, detail="File missing on disk")

    media_types = {
        "mp4": "video/mp4",
        "srt": "application/x-subrip; charset=utf-8",
        "ass": "text/plain; charset=utf-8",
        "thumbnail": "image/jpeg",
        "metadata": "text/plain; charset=utf-8",
    }
    ext = {"thumbnail": "jpg", "metadata": "txt"}.get(kind, kind)
    safe = rec.get("safe_name") or "lyrics_video"
    headers = _content_disposition_attachment(safe, ext) if download else None
    return FileResponse(target, media_type=media_types[kind], headers=headers)


# ---------- Static Frontend ----------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/sw.js")
def serve_service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")
