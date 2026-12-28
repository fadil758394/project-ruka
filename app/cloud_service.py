from __future__ import annotations

import importlib.util
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import BASE_DIR
from .separator import encode_mp3

FIRESTORE_COLLECTION = "ruka_tracks"


def _read_dotenv() -> dict[str, str]:
    env_path = BASE_DIR / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _get_env(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    return _read_dotenv().get(name, default).strip()


def get_cloud_access_pin() -> str:
    return _get_env("CLOUD_ACCESS_PIN", "")


def _get_supabase_key() -> str:
    return _get_env("SUPABASE_SECRET_KEY") or _get_env("SUPABASE_SERVICE_ROLE_KEY")


def _supabase_auth_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    key = _get_supabase_key()
    headers = {"apikey": key}
    # New sb_secret_* keys are opaque (not JWTs) and must be sent via apikey only;
    # legacy service_role JWTs (eyJ...) still use Authorization: Bearer.
    if key and not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    if extra:
        headers.update(extra)
    return headers


def _supabase_configured() -> bool:
    return bool(_get_env("SUPABASE_URL") and _get_supabase_key())


def _r2_configured() -> bool:
    return all(
        bool(_get_env(k))
        for k in (
            "R2_ACCOUNT_ID",
            "R2_ACCESS_KEY_ID",
            "R2_SECRET_ACCESS_KEY",
            "R2_BUCKET_NAME",
            "R2_PUBLIC_URL",
        )
    )


def get_cloud_status() -> dict[str, Any]:
    project_id = _get_env("FIREBASE_PROJECT_ID")
    sb_ready = _supabase_configured()
    r2_ready = _r2_configured()
    has_boto3 = importlib.util.find_spec("boto3") is not None
    storage_backend = "supabase" if sb_ready else ("r2" if (r2_ready and has_boto3) else "none")
    return {
        "configured": bool(project_id),
        "publish_configured": bool(project_id and storage_backend != "none"),
        "storage_backend": storage_backend,
        "supabase_configured": sb_ready,
        "r2_configured": r2_ready,
        "has_boto3": has_boto3,
        "pin_required": bool(get_cloud_access_pin()),
        "publisher_name": _get_env("CLOUD_PUBLISHER_NAME", ""),
    }


def _firestore_base_url(project_id: str) -> str:
    return (
        f"https://firestore.googleapis.com/v1/projects/{project_id}"
        f"/databases/(default)/documents/{FIRESTORE_COLLECTION}"
    )


def _firestore_auth_headers_and_params(require_service_account: bool = False) -> tuple[dict[str, str], dict[str, str]]:
    """Use local Service Account Bearer token when configured; fall back to FIREBASE_API_KEY for reads."""
    headers: dict[str, str] = {}
    params: dict[str, str] = {}

    sa_path_raw = _get_env("FIREBASE_SERVICE_ACCOUNT_JSON") or _get_env("GOOGLE_APPLICATION_CREDENTIALS")
    if sa_path_raw:
        sa_path = Path(sa_path_raw)
        if not sa_path.is_absolute():
            sa_path = (BASE_DIR / sa_path).resolve()
        if sa_path.exists():
            try:
                from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore
                from google.oauth2 import service_account  # type: ignore

                creds = service_account.Credentials.from_service_account_file(
                    str(sa_path),
                    scopes=["https://www.googleapis.com/auth/datastore"],
                )
                creds.refresh(GoogleAuthRequest())
                if creds.token:
                    headers["Authorization"] = f"Bearer {creds.token}"
                    return headers, params
            except ImportError as exc:
                if require_service_account:
                    raise RuntimeError(
                        "Package 'google-auth' belum terpasang. Jalankan: pip install google-auth"
                    ) from exc
            except Exception as exc:
                if require_service_account:
                    raise RuntimeError(
                        f"Gagal memuat Firebase Service Account ({sa_path.name}): {exc}"
                    ) from exc
        elif require_service_account:
            raise RuntimeError(
                f"File Firebase Service Account tidak ditemukan: {sa_path_raw}"
            )
    elif require_service_account:
        raise RuntimeError(
            "FIREBASE_SERVICE_ACCOUNT_JSON belum diset di .env (diperlukan untuk publish/delete ke Firestore)."
        )

    api_key = _get_env("FIREBASE_API_KEY")
    if api_key:
        params["key"] = api_key
    return headers, params


def _to_fs_fields(data: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for k, v in data.items():
        if v is None:
            fields[k] = {"nullValue": None}
        elif isinstance(v, bool):
            fields[k] = {"booleanValue": v}
        elif isinstance(v, int):
            fields[k] = {"integerValue": str(v)}
        elif isinstance(v, float):
            fields[k] = {"doubleValue": v}
        else:
            fields[k] = {"stringValue": str(v)}
    return fields


def _from_fs_doc(doc: dict[str, Any]) -> dict[str, Any]:
    name = doc.get("name", "")
    doc_id = name.rsplit("/", 1)[-1] if "/" in name else ""
    raw_fields = doc.get("fields") or {}
    out: dict[str, Any] = {"id": doc_id}
    for k, typed in raw_fields.items():
        if not isinstance(typed, dict):
            continue
        if "stringValue" in typed:
            out[k] = typed["stringValue"]
        elif "doubleValue" in typed:
            out[k] = float(typed["doubleValue"])
        elif "integerValue" in typed:
            out[k] = int(typed["integerValue"])
        elif "booleanValue" in typed:
            out[k] = bool(typed["booleanValue"])
        elif "nullValue" in typed:
            out[k] = None
    return out


def list_cloud_tracks() -> list[dict[str, Any]]:
    """Fetch published karaoke tracks from Firebase Firestore (works on Vercel & localhost)."""
    project_id = _get_env("FIREBASE_PROJECT_ID")
    if not project_id:
        return []

    headers, params = _firestore_auth_headers_and_params()
    params["pageSize"] = "200"
    url = _firestore_base_url(project_id)

    with httpx.Client(timeout=15.0) as client:
        resp = client.get(url, headers=headers, params=params)
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        payload = resp.json()

    docs = payload.get("documents") or []
    tracks = [_from_fs_doc(d) for d in docs if isinstance(d, dict)]
    tracks.sort(key=lambda t: str(t.get("published_at") or ""), reverse=True)
    return tracks


def _upload_to_supabase(local_file: Path, object_key: str) -> str:
    base_url = _get_env("SUPABASE_URL").rstrip("/")
    bucket = _get_env("SUPABASE_BUCKET", "ruka-stems")
    upload_url = f"{base_url}/storage/v1/object/{bucket}/{object_key}"
    headers = _supabase_auth_headers(
        {
            "Content-Type": "audio/mpeg",
            "x-upsert": "true",
        }
    )
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(upload_url, headers=headers, content=local_file.read_bytes())
        resp.raise_for_status()
    return f"{base_url}/storage/v1/object/public/{bucket}/{object_key}"


def _delete_from_supabase(keys: list[str]) -> None:
    base_url = _get_env("SUPABASE_URL").rstrip("/")
    bucket = _get_env("SUPABASE_BUCKET", "ruka-stems")
    if not (base_url and _get_supabase_key()):
        return
    headers = _supabase_auth_headers()
    with httpx.Client(timeout=20.0) as client:
        client.request(
            "DELETE",
            f"{base_url}/storage/v1/object/{bucket}",
            headers=headers,
            json={"prefixes": keys},
        )


def _get_r2_client():
    import boto3  # type: ignore

    account_id = _get_env("R2_ACCOUNT_ID")
    access_key = _get_env("R2_ACCESS_KEY_ID")
    secret_key = _get_env("R2_SECRET_ACCESS_KEY")
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
    )


def _upload_to_r2(local_file: Path, object_key: str) -> str:
    if importlib.util.find_spec("boto3") is None:
        raise RuntimeError(
            "boto3 belum terpasang di .venv. Jalankan: .venv\\Scripts\\python.exe -m pip install boto3"
        )
    bucket = _get_env("R2_BUCKET_NAME")
    public_url = _get_env("R2_PUBLIC_URL").rstrip("/")
    s3 = _get_r2_client()
    s3.upload_file(
        str(local_file),
        bucket,
        object_key,
        ExtraArgs={"ContentType": "audio/mpeg", "CacheControl": "public, max-age=31536000"},
    )
    return f"{public_url}/{object_key}"


def _upload_stem(local_file: Path, object_key: str) -> str:
    if _supabase_configured():
        return _upload_to_supabase(local_file, object_key)
    if _r2_configured():
        return _upload_to_r2(local_file, object_key)
    raise RuntimeError(
        "Storage audio belum dikonfigurasi. Isi SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY (gratis tanpa kartu kredit) atau kunci R2 di .env."
    )


def publish_job_to_cloud(
    job: dict[str, Any],
    job_dir: Path,
    lrc_text: str = "",
    folder_name: str = "",
    lrc_offset: float = 0.0,
    published_by: str = "",
) -> dict[str, Any]:
    """Encode stems to MP3, upload to Supabase Storage (or Cloudflare R2), and save metadata to Firestore."""
    project_id = _get_env("FIREBASE_PROJECT_ID")
    if not project_id:
        raise RuntimeError("Lengkapi FIREBASE_PROJECT_ID di .env sebelum publish.")

    job_id = str(job["id"])
    stems = job.get("stems") or {}
    inst_wav = job_dir / stems["instrumental"] if stems.get("instrumental") else None
    if not inst_wav or not inst_wav.exists():
        raise RuntimeError("Instrumental stem file not found on disk.")

    inst_mp3 = job_dir / "instrumental.mp3"
    if not inst_mp3.exists():
        if not encode_mp3(inst_wav, inst_mp3, bitrate="160k"):
            raise RuntimeError("Gagal encode instrumental.mp3 (pastikan ffmpeg/imageio-ffmpeg tersedia).")

    voc_mp3: Path | None = None
    if stems.get("vocals"):
        voc_wav = job_dir / stems["vocals"]
        if voc_wav.exists():
            cand = job_dir / "vocals.mp3"
            if not cand.exists():
                encode_mp3(voc_wav, cand, bitrate="128k")
            if cand.exists():
                voc_mp3 = cand

    orig_mp3: Path | None = None
    orig_wav = (job_dir / stems["original"]) if stems.get("original") else (job_dir / "original.wav")
    if orig_wav.exists():
        cand_orig = job_dir / "original.mp3"
        if not cand_orig.exists():
            encode_mp3(orig_wav, cand_orig, bitrate="160k")
        if cand_orig.exists():
            orig_mp3 = cand_orig

    disk_lrc = job_dir / "lyrics.lrc"
    clean_lrc = (lrc_text or "").strip()
    if clean_lrc:
        disk_lrc.write_text(clean_lrc, encoding="utf-8")
    elif disk_lrc.exists():
        clean_lrc = disk_lrc.read_text(encoding="utf-8", errors="ignore").strip()

    inst_url = _upload_stem(inst_mp3, f"tracks/{job_id}/instrumental.mp3")
    voc_url = ""
    if voc_mp3 and voc_mp3.exists():
        voc_url = _upload_stem(voc_mp3, f"tracks/{job_id}/vocals.mp3")
    orig_url = ""
    if orig_mp3 and orig_mp3.exists():
        orig_url = _upload_stem(orig_mp3, f"tracks/{job_id}/original.mp3")

    track_doc = {
        "title": str(job.get("title") or "Untitled"),
        "engine": str(job.get("engine") or "demucs"),
        "model_name": str(job.get("model_name") or ""),
        "folder_name": str(folder_name or ""),
        "duration_sec": float(job.get("duration_sec") or 0.0),
        "instrumental_url": inst_url,
        "vocals_url": voc_url,
        "original_url": orig_url,
        "lrc": clean_lrc,
        "lrc_offset": round(float(lrc_offset or 0.0), 2),
        "published_by": (published_by or _get_env("CLOUD_PUBLISHER_NAME", "")).strip(),
        "published_at": datetime.now(timezone.utc).isoformat(),
    }

    headers, params = _firestore_auth_headers_and_params(require_service_account=True)
    doc_url = f"{_firestore_base_url(project_id)}/{job_id}"
    with httpx.Client(timeout=15.0) as client:
        resp = client.patch(
            doc_url,
            headers=headers,
            params=params,
            json={"fields": _to_fs_fields(track_doc)},
        )
        resp.raise_for_status()

    return {"id": job_id, **track_doc}


def delete_cloud_track(track_id: str) -> bool:
    """Remove track metadata from Firestore and delete its MP3 stems from Supabase Storage or R2."""
    project_id = _get_env("FIREBASE_PROJECT_ID")
    if not project_id:
        raise RuntimeError("FIREBASE_PROJECT_ID belum dikonfigurasi.")

    headers, params = _firestore_auth_headers_and_params(require_service_account=True)
    doc_url = f"{_firestore_base_url(project_id)}/{track_id}"
    with httpx.Client(timeout=15.0) as client:
        resp = client.delete(doc_url, headers=headers, params=params)
        if resp.status_code not in (200, 204, 404):
            resp.raise_for_status()

    keys = [f"tracks/{track_id}/instrumental.mp3", f"tracks/{track_id}/vocals.mp3", f"tracks/{track_id}/original.mp3"]
    if _supabase_configured():
        try:
            _delete_from_supabase(keys)
        except Exception:
            pass
    elif _r2_configured() and importlib.util.find_spec("boto3") is not None:
        try:
            s3 = _get_r2_client()
            bucket = _get_env("R2_BUCKET_NAME")
            for k in keys:
                s3.delete_object(Bucket=bucket, Key=k)
        except Exception:
            pass

    return True
