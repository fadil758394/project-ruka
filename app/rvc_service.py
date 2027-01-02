from __future__ import annotations

from .ai_profile import adaptive, profile

import importlib.util
import io
import ipaddress
import json
import re
import shutil
import socket
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import numpy as np
import soundfile as sf

from app.config import JOBS_DIR, RVC_MODELS_DIR
from app.separator import add_job_stems, get_job

_RVC_LOCK = threading.Lock()
_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_GDRIVE_FILE_RE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=)([a-zA-Z0-9_-]+)")


def _slugify(name: str) -> str:
    slug = _SAFE_SLUG_RE.sub("-", (name or "").strip().lower()).strip("-")
    return (slug[:48] or "rvc-model")


def detect_rvc_capabilities() -> dict[str, Any]:
    rvc_available = importlib.util.find_spec("infer_rvc_python") is not None or importlib.util.find_spec("rvc_python") is not None
    models = list_rvc_models()
    return {
        "available": rvc_available,
        "models_count": len(models),
    }


def list_rvc_models() -> list[dict[str, Any]]:
    RVC_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    models: list[dict[str, Any]] = []
    for entry in sorted(RVC_MODELS_DIR.iterdir()):
        if not entry.is_dir():
            continue
        pth_files = sorted(entry.glob("*.pth"))
        if not pth_files:
            continue
        pth = pth_files[0]
        index_files = sorted(entry.glob("*.index"))
        meta_file = entry / "meta.json"
        display_name = entry.name
        source_url = ""
        created_at = ""
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                display_name = meta.get("name") or display_name
                source_url = meta.get("source_url") or ""
                created_at = meta.get("created_at") or ""
            except Exception:
                pass
        total_bytes = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
        models.append(
            {
                "id": entry.name,
                "name": display_name,
                "pth_file": pth.name,
                "index_file": index_files[0].name if index_files else None,
                "size_mb": round(total_bytes / (1024 * 1024), 1),
                "source_url": source_url,
                "created_at": created_at,
            }
        )
    return models


def _find_model_files(model_id: str) -> tuple[Path, Path | None, str]:
    safe_id = _slugify(model_id)
    model_dir = RVC_MODELS_DIR / safe_id
    if not model_dir.is_dir():
        raise ValueError(f"RVC model '{model_id}' not found.")
    pth_files = sorted(model_dir.glob("*.pth"))
    if not pth_files:
        raise ValueError(f"RVC model '{model_id}' has no .pth weight file.")
    index_files = sorted(model_dir.glob("*.index"))
    display_name = safe_id
    meta_file = model_dir / "meta.json"
    if meta_file.exists():
        try:
            display_name = json.loads(meta_file.read_text(encoding="utf-8")).get("name") or safe_id
        except Exception:
            pass
    return pth_files[0], (index_files[0] if index_files else None), display_name


def _extract_model_archive(
    archive_bytes: bytes,
    filename: str,
    model_name: str,
    source_url: str = "",
) -> dict[str, Any]:
    RVC_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    clean_name = (model_name or Path(filename).stem or "Anime Voice").strip()[:64]
    model_id = _slugify(clean_name)
    target_dir = RVC_MODELS_DIR / model_id

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    target_dir.mkdir(parents=True, exist_ok=True)

    lower_name = (filename or "").lower()
    saved_pth = False

    try:
        if lower_name.endswith(".pth") or (not zipfile.is_zipfile(io.BytesIO(archive_bytes)) and lower_name.endswith(".pth")):
            dst = target_dir / (Path(filename).name or f"{model_id}.pth")
            dst.write_bytes(archive_bytes)
            saved_pth = True
        elif zipfile.is_zipfile(io.BytesIO(archive_bytes)):
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    member_name = Path(member.filename).name
                    if not member_name or member_name.startswith(".") or "__MACOSX" in member.filename:
                        continue
                    ext = Path(member_name).suffix.lower()
                    if ext not in {".pth", ".index"}:
                        continue
                    # Safe flat extraction prevents zip-slip traversal
                    dst = (target_dir / member_name).resolve()
                    if dst.parent != target_dir.resolve():
                        continue
                    with zf.open(member) as src, dst.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    if ext == ".pth":
                        saved_pth = True
        else:
            raise ValueError("File harus berupa arsip .zip (berisi .pth + .index) atau file .pth langsung.")

        if not saved_pth:
            raise ValueError("Tidak ditemukan file .pth di dalam arsip model RVC.")

        meta = {
            "id": model_id,
            "name": clean_name,
            "source_url": source_url,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (target_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        shutil.rmtree(target_dir, ignore_errors=True)
        raise

    for item in list_rvc_models():
        if item["id"] == model_id:
            return item
    raise RuntimeError("Model gagal dimuat setelah diekstrak.")


_MAX_RVC_DOWNLOAD_BYTES = 500 * 1024 * 1024
_MAX_REDIRECTS = 5


def _validate_public_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL harus diawali http:// atau https:// dengan host yang valid.")
    if parsed.username or parsed.password:
        raise ValueError("URL tidak boleh mengandung kredensial.")
    host = parsed.hostname.strip().lower()
    if host in {"localhost"} or host.endswith(".local"):
        raise ValueError("URL lokal/privat tidak diizinkan.")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Host tidak dapat dijangkau: {host}") from exc
    if not infos:
        raise ValueError(f"Host tidak dapat di-resolve: {host}")
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
        except ValueError as exc:
            raise ValueError("Alamat IP host tidak valid.") from exc
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError("URL menuju jaringan lokal/privat/metadata tidak diizinkan.")
    return url


def _normalize_download_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url or not re.match(r"^https?://", url, re.IGNORECASE):
        raise ValueError("URL harus diawali http:// atau https://")
    # Convert Hugging Face /blob/ link to /resolve/ direct download link
    if "huggingface.co/" in url and "/blob/" in url:
        url = url.replace("/blob/", "/resolve/", 1)
    # Convert Google Drive share link to direct download link
    m = _GDRIVE_FILE_RE.search(url)
    if m:
        url = f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return _validate_public_url(url)


def import_rvc_model_from_url(name: str, url: str) -> dict[str, Any]:
    download_url = _normalize_download_url(url)
    content = b""
    content_disp = ""
    try:
        with httpx.Client(follow_redirects=False, timeout=180.0) as client:
            current_url = download_url
            for _ in range(_MAX_REDIRECTS + 1):
                _validate_public_url(current_url)
                with client.stream("GET", current_url) as resp:
                    if resp.is_redirect and resp.headers.get("location"):
                        current_url = urljoin(current_url, resp.headers["location"])
                        continue
                    resp.raise_for_status()
                    content_disp = resp.headers.get("content-disposition", "")
                    declared_len = resp.headers.get("content-length")
                    if declared_len and declared_len.isdigit() and int(declared_len) > _MAX_RVC_DOWNLOAD_BYTES:
                        raise ValueError("Ukuran file model RVC melebihi batas 500 MB.")
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                        total += len(chunk)
                        if total > _MAX_RVC_DOWNLOAD_BYTES:
                            raise ValueError("Ukuran file model RVC melebihi batas 500 MB.")
                        chunks.append(chunk)
                    content = b"".join(chunks)
                    download_url = current_url
                    break
            else:
                raise ValueError("Terlalu banyak redirect saat mengunduh model RVC.")
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Gagal mengunduh model RVC dari URL: {exc}") from exc

    if len(content) < 1024:
        raise ValueError("File yang diunduh terlalu kecil atau bukan file model RVC valid.")

    filename = ""
    cd_match = re.search(r'filename="?([^";]+)"?', content_disp)
    if cd_match:
        filename = cd_match.group(1).strip()
    if not filename:
        filename = Path(download_url.split("?", 1)[0]).name or "model.zip"

    return _extract_model_archive(content, filename, name, source_url=url.strip())


def import_rvc_model_from_upload(name: str, filename: str, content: bytes) -> dict[str, Any]:
    if not content:
        raise ValueError("File upload kosong.")
    return _extract_model_archive(content, filename, name)


def delete_rvc_model(model_id: str) -> bool:
    safe_id = _slugify(model_id)
    target = RVC_MODELS_DIR / safe_id
    if not target.is_dir():
        return False
    shutil.rmtree(target, ignore_errors=True)
    return True


def _mix_stems_to_cover(instrumental_path: Path, rvc_vocals_path: Path, out_path: Path) -> None:
    inst, sr_i = sf.read(str(instrumental_path), always_2d=True, dtype="float32")
    voc, sr_v = sf.read(str(rvc_vocals_path), always_2d=True, dtype="float32")

    if sr_v != sr_i:
        # Simple linear resample to match instrumental sample rate
        ratio = sr_i / float(sr_v)
        new_len = max(1, int(round(voc.shape[0] * ratio)))
        old_idx = np.linspace(0, voc.shape[0] - 1, num=voc.shape[0], dtype=np.float32)
        new_idx = np.linspace(0, voc.shape[0] - 1, num=new_len, dtype=np.float32)
        voc = np.stack([np.interp(new_idx, old_idx, voc[:, ch]) for ch in range(voc.shape[1])], axis=1).astype(np.float32)

    if voc.shape[1] == 1 and inst.shape[1] == 2:
        voc = np.repeat(voc, 2, axis=1)
    elif voc.shape[1] == 2 and inst.shape[1] == 1:
        inst = np.repeat(inst, 2, axis=1)

    max_len = max(inst.shape[0], voc.shape[0])
    mix = np.zeros((max_len, inst.shape[1]), dtype=np.float32)
    mix[: inst.shape[0]] += inst
    mix[: voc.shape[0]] += voc

    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0.98:
        mix = mix * (0.96 / peak)

    sf.write(str(out_path), mix, sr_i, subtype="PCM_16")


@adaptive
def run_rvc_voice_cover(
    job_id: str,
    model_id: str,
    f0_up_key: int = 0,
    f0_method: str = "rmvpe",
    index_rate: float = 0.75,
) -> dict[str, Any]:
    job = get_job(job_id)
    if not job or job.get("status") != "completed":
        raise ValueError("Job belum selesai atau tidak ditemukan.")

    stems = job.get("stems") or {}
    vocals_name = stems.get("vocals")
    if not vocals_name:
        raise ValueError("Track ini tidak memiliki stem 'vocals' untuk dikonversi RVC.")

    job_dir = JOBS_DIR / job_id
    vocals_path = job_dir / vocals_name
    if not vocals_path.exists():
        raise ValueError("File vocals.wav tidak ditemukan di server.")

    pth_path, index_path, display_name = _find_model_files(model_id)

    device = profile()["device"]
    safe_f0_method = f0_method if f0_method in {"rmvpe", "harvest", "pm", "crepe"} else "rmvpe"
    clamped_pitch = max(-12, min(12, int(f0_up_key)))
    clamped_index = max(0.0, min(1.0, float(index_rate)))

    rvc_vocals_path = job_dir / "rvc_vocals.wav"
    rvc_cover_path = job_dir / "rvc_cover.wav"

    with _RVC_LOCK:
        with tempfile.TemporaryDirectory(prefix="ruka_rvc_") as tmp_dir:
            tmp_out = Path(tmp_dir) / "rvc_out.wav"
            if importlib.util.find_spec("infer_rvc_python"):
                from infer_rvc_python import BaseLoader
                converter = BaseLoader(only_cpu=device == "cpu")
                try:
                    converter.apply_conf(
                        tag="studio", file_model=str(pth_path),
                        file_index=str(index_path) if index_path else "",
                        pitch_algo=safe_f0_method, pitch_lvl=clamped_pitch,
                        index_influence=clamped_index,
                    )
                    samples, rate = converter.generate_from_cache(audio_data=str(vocals_path), tag="studio")
                    sf.write(tmp_out, samples, rate)
                finally:
                    try:
                        converter.unload_models()
                    except Exception:
                        pass
            else:
                if not importlib.util.find_spec("rvc_python"):
                    raise RuntimeError("RVC is not installed. Run Project Ruka AI Setup.")
                from rvc_python.infer import RVCInference
                rvc = RVCInference(device="cuda:0" if device == "cuda" else "cpu")
                rvc.load_model(str(pth_path), index_path=str(index_path) if index_path else "")
                rvc.set_params(
                    f0up_key=clamped_pitch,
                    f0method=safe_f0_method,
                    index_rate=clamped_index,
                )
                rvc.infer_file(str(vocals_path), str(tmp_out))
            shutil.copy2(tmp_out, rvc_vocals_path)

    new_stems: dict[str, str] = {"rvc_vocals": rvc_vocals_path.name}
    inst_name = stems.get("instrumental")
    if inst_name and (job_dir / inst_name).exists():
        _mix_stems_to_cover(job_dir / inst_name, rvc_vocals_path, rvc_cover_path)
        new_stems["rvc_cover"] = rvc_cover_path.name

    updated = add_job_stems(
        job_id,
        new_stems,
        rvc_meta={
            "model_id": _slugify(model_id),
            "model_name": display_name,
            "f0_up_key": clamped_pitch,
            "f0_method": safe_f0_method,
            "index_rate": clamped_index,
        },
    )
    if not updated:
        raise RuntimeError("Gagal menyimpan hasil RVC ke metadata job.")
    return updated
