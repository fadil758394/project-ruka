from __future__ import annotations

from .ai_profile import adaptive, profile

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .config import JOBS_DIR, JOBS_INDEX_FILE, PLAYLISTS_FILE, UPLOADS_DIR
from .notifications import notify_desktop

_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_PLAYLISTS_LOCK = threading.Lock()
_PLAYLISTS: dict[str, dict[str, Any]] = {}
_SEPARATION_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ruka-sep")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_jobs_index() -> None:
    if not JOBS_INDEX_FILE.exists():
        return
    try:
        data = json.loads(JOBS_INDEX_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            with _JOBS_LOCK:
                for job_id, job in data.items():
                    if job.get("status") in {"queued", "processing"}:
                        job["status"] = "failed"
                        job["error"] = "Interrupted when server restarted."
                    _JOBS[job_id] = job
    except Exception:
        pass


def _save_jobs_index() -> None:
    with _JOBS_LOCK:
        snapshot = dict(_JOBS)
    try:
        JOBS_INDEX_FILE.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    except Exception:
        pass


_load_jobs_index()


def _load_playlists() -> None:
    if not PLAYLISTS_FILE.exists():
        return
    try:
        data = json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            with _PLAYLISTS_LOCK:
                _PLAYLISTS.update(data)
    except Exception:
        pass


def _save_playlists() -> None:
    with _PLAYLISTS_LOCK:
        snapshot = dict(_PLAYLISTS)
    try:
        PLAYLISTS_FILE.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


_load_playlists()


def list_playlists() -> list[dict[str, Any]]:
    with _PLAYLISTS_LOCK:
        items = list(_PLAYLISTS.values())
    items.sort(key=lambda p: p.get("created_at", ""))
    return items


def create_playlist(name: str) -> dict[str, Any]:
    clean = name.strip()[:60]
    if not clean:
        raise ValueError("Folder name cannot be empty.")
    pid = uuid.uuid4().hex[:10]
    item = {
        "id": pid,
        "name": clean,
        "created_at": _now_iso(),
    }
    with _PLAYLISTS_LOCK:
        _PLAYLISTS[pid] = item
    _save_playlists()
    return dict(item)


def rename_playlist(playlist_id: str, name: str) -> dict[str, Any] | None:
    clean = name.strip()[:60]
    if not clean:
        raise ValueError("Folder name cannot be empty.")
    with _PLAYLISTS_LOCK:
        item = _PLAYLISTS.get(playlist_id)
        if not item:
            return None
        item["name"] = clean
        updated = dict(item)
    _save_playlists()
    return updated


def delete_playlist(playlist_id: str) -> bool:
    with _PLAYLISTS_LOCK:
        removed = _PLAYLISTS.pop(playlist_id, None)
    if not removed:
        return False
    _save_playlists()
    # Keep all songs safe by moving them back to Unsorted (folder_id = None)
    changed = False
    with _JOBS_LOCK:
        for job in _JOBS.values():
            if job.get("folder_id") == playlist_id:
                job["folder_id"] = None
                job["updated_at"] = _now_iso()
                changed = True
    if changed:
        _save_jobs_index()
    return True


def set_job_folder(job_id: str, folder_id: str | None) -> dict[str, Any] | None:
    clean_folder = (folder_id or "").strip() or None
    if clean_folder is not None:
        with _PLAYLISTS_LOCK:
            if clean_folder not in _PLAYLISTS:
                raise ValueError("Folder not found.")
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        job["folder_id"] = clean_folder
        job["updated_at"] = _now_iso()
        updated = dict(job)
    _save_jobs_index()
    return updated


def get_ffmpeg_binary() -> str | None:
    """Return system ffmpeg path or bundled imageio-ffmpeg binary if available."""
    sys_ffmpeg = shutil.which("ffmpeg")
    if sys_ffmpeg:
        return sys_ffmpeg
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def detect_ai_capabilities() -> dict[str, Any]:
    """Check whether Demucs and PyTorch/CUDA are installed and ready."""
    has_torch = importlib.util.find_spec("torch") is not None
    has_demucs = importlib.util.find_spec("demucs") is not None
    cuda_available = False
    gpu_name = None
    torch_version = None

    if has_torch:
        try:
            import torch  # type: ignore

            torch_version = getattr(torch, "__version__", None)
            cuda_available = bool(torch.cuda.is_available())
            if cuda_available:
                gpu_name = torch.cuda.get_device_name(0)
        except Exception:
            pass

    return {
        "demucs_available": has_torch and has_demucs,
        "torch_installed": has_torch,
        "demucs_installed": has_demucs,
        "torch_version": torch_version,
        "cuda_available": cuda_available,
        **profile(),
        "gpu_name": gpu_name,
        "ffmpeg_available": get_ffmpeg_binary() is not None,
    }


def list_jobs() -> list[dict[str, Any]]:
    with _JOBS_LOCK:
        items = list(_JOBS.values())
    items.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    return items


def get_job(job_id: str) -> dict[str, Any] | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None


def delete_job(job_id: str) -> bool:
    with _JOBS_LOCK:
        job = _JOBS.pop(job_id, None)
    if not job:
        return False
    _save_jobs_index()

    job_dir = JOBS_DIR / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    upload_path = job.get("upload_path")
    if upload_path and Path(upload_path).exists():
        try:
            Path(upload_path).unlink()
        except Exception:
            pass
    return True


def _update_job(job_id: str, **updates: Any) -> None:
    with _JOBS_LOCK:
        if job_id not in _JOBS:
            return
        _JOBS[job_id].update(updates)
        _JOBS[job_id]["updated_at"] = _now_iso()
    _save_jobs_index()


def add_job_stems(
    job_id: str,
    new_stems: dict[str, str],
    rvc_meta: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        merged = dict(job.get("stems") or {})
        merged.update(new_stems)
        job["stems"] = merged
        if rvc_meta is not None:
            job["rvc"] = rvc_meta
        job["updated_at"] = _now_iso()
        snapshot = dict(job)
    _save_jobs_index()
    return snapshot


def _safe_stem_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "_", name).strip(" ._")
    return cleaned[:80] or "track"


def decode_to_stereo_wav(input_path: Path, output_wav: Path, target_sr: int = 44100) -> tuple[np.ndarray, int]:
    """Decode an audio file into a float32 stereo WAV (shape: [samples, 2])."""
    try:
        audio, sr = sf.read(str(input_path), dtype="float32", always_2d=True)
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif audio.shape[1] > 2:
            audio = audio[:, :2]
        if sr != target_sr:
            # Polyphase resample per channel
            gcd = np.gcd(sr, target_sr)
            up = target_sr // gcd
            down = sr // gcd
            left = signal.resample_poly(audio[:, 0], up, down).astype(np.float32)
            right = signal.resample_poly(audio[:, 1], up, down).astype(np.float32)
            audio = np.stack([left, right], axis=1)
            sr = target_sr
        sf.write(str(output_wav), np.clip(audio, -1.0, 1.0), sr, subtype="PCM_16")
        return audio, sr
    except Exception as sf_err:
        ffmpeg = get_ffmpeg_binary()
        if not ffmpeg:
            raise RuntimeError(
                f"Could not decode '{input_path.name}'. Install ffmpeg or imageio-ffmpeg. ({sf_err})"
            ) from sf_err
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(target_sr),
            "-f",
            "wav",
            "-acodec",
            "pcm_s16le",
            str(output_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not output_wav.exists():
            raise RuntimeError(f"Audio conversion failed: {proc.stderr[-400:]}")
        audio, sr = sf.read(str(output_wav), dtype="float32", always_2d=True)
        if audio.shape[1] == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif audio.shape[1] > 2:
            audio = audio[:, :2]
        return audio, sr


def encode_mp3(input_wav: Path, output_mp3: Path, bitrate: str = "256k") -> bool:
    """Convert WAV to MP3 using ffmpeg if available."""
    ffmpeg = get_ffmpeg_binary()
    if not ffmpeg:
        return False
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(input_wav),
        "-codec:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        str(output_mp3),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode == 0 and output_mp3.exists()


def _safe_peak_normalize(audio: np.ndarray, ceiling: float = 0.96) -> np.ndarray:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > ceiling and peak > 1e-8:
        audio = audio * (ceiling / peak)
    return np.clip(audio, -1.0, 1.0).astype(np.float32)


def run_fast_dsp_separation(
    audio: np.ndarray,
    sr: int,
    job_dir: Path,
    strength: float = 0.88,
    low_cut_hz: float = 150.0,
    high_cut_hz: float = 6500.0,
    progress_cb=None,
) -> dict[str, str]:
    """Frequency-selective STFT Mid-Side vocal remover.

    Preserves sub-bass (< low_cut_hz) and airy stereo highs (> high_cut_hz)
    while softly attenuating center-panned vocal energy in the vocal band.
    """
    if progress_cb:
        progress_cb(25, "Analyzing stereo spectrum (STFT)...")

    left = audio[:, 0]
    right = audio[:, 1]
    mid = 0.5 * (left + right)
    side = 0.5 * (left - right)

    nperseg = 4096
    noverlap = 3072
    freqs, _, z_mid = signal.stft(mid, fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap)
    _, _, z_side = signal.stft(side, fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap)

    if progress_cb:
        progress_cb(50, "Suppressing center-channel vocal mask...")

    mag_mid = np.abs(z_mid)
    mag_side = np.abs(z_side)
    eps = 1e-9

    # Estimate how strongly each time-frequency bin is panned to the center.
    center_ratio = mag_mid / (mag_mid + mag_side * 1.15 + eps)
    # Sharpen center dominance so stereo instruments stay intact while vocals drop cleanly.
    pan_mask = np.clip((center_ratio - 0.42) / 0.38, 0.0, 1.0) ** 1.35

    # Smooth frequency weighting: keep sub-bass intact and fade gently past high_cut_hz.
    freq_weight = np.zeros_like(freqs, dtype=np.float32)
    low_t0 = max(60.0, low_cut_hz * 0.65)
    low_t1 = max(low_t0 + 20.0, low_cut_hz)
    high_t0 = max(low_t1 + 500.0, high_cut_hz)
    high_t1 = min(sr * 0.49, high_cut_hz * 1.45)

    rise = (freqs >= low_t0) & (freqs < low_t1)
    flat = (freqs >= low_t1) & (freqs <= high_t0)
    fall = (freqs > high_t0) & (freqs <= high_t1)

    freq_weight[rise] = 0.5 * (1.0 - np.cos(np.pi * (freqs[rise] - low_t0) / (low_t1 - low_t0)))
    freq_weight[flat] = 1.0
    if np.any(fall) and high_t1 > high_t0:
        freq_weight[fall] = 0.5 * (1.0 + np.cos(np.pi * (freqs[fall] - high_t0) / (high_t1 - high_t0)))

    # Smooth temporal mask slightly to reduce musical noise.
    vocal_mask = pan_mask * freq_weight[:, None] * float(np.clip(strength, 0.1, 1.0))
    # 1D smoothing across time frames
    kernel = np.array([0.2, 0.6, 0.2], dtype=np.float32)
    vocal_mask = np.apply_along_axis(lambda row: np.convolve(row, kernel, mode="same"), 1, vocal_mask)

    if progress_cb:
        progress_cb(75, "Reconstructing instrumental and vocal stems...")

    z_vocal = z_mid * vocal_mask
    _, vocal_mono = signal.istft(z_vocal, fs=sr, window="hann", nperseg=nperseg, noverlap=noverlap)

    target_len = audio.shape[0]
    if vocal_mono.shape[0] < target_len:
        vocal_mono = np.pad(vocal_mono, (0, target_len - vocal_mono.shape[0]))
    else:
        vocal_mono = vocal_mono[:target_len]

    vocal_stereo = np.stack([vocal_mono, vocal_mono], axis=1).astype(np.float32)
    instrumental = audio - vocal_stereo

    # Gentle high-pass cleanup on isolated vocal stem for preview clarity.
    sos = signal.butter(2, max(60.0, low_cut_hz * 0.7), btype="highpass", fs=sr, output="sos")
    vocal_stereo_clean = signal.sosfiltfilt(sos, vocal_stereo, axis=0).astype(np.float32)

    instrumental_path = job_dir / "instrumental.wav"
    vocals_path = job_dir / "vocals.wav"

    sf.write(str(instrumental_path), _safe_peak_normalize(instrumental), sr, subtype="PCM_16")
    sf.write(str(vocals_path), _safe_peak_normalize(vocal_stereo_clean), sr, subtype="PCM_16")

    return {
        "instrumental": instrumental_path.name,
        "vocals": vocals_path.name,
    }


@adaptive
def run_demucs_separation(
    input_wav: Path,
    job_dir: Path,
    model_name: str = "htdemucs",
    two_stems: bool = True,
    progress_cb=None,
) -> dict[str, str]:
    """Run Meta Demucs AI stem separation via Python API with soundfile I/O.

    Avoids requiring global ffmpeg/ffprobe on PATH and works cleanly across
    PyTorch/torchaudio versions on Windows.
    """
    caps = detect_ai_capabilities()
    if not caps["demucs_available"]:
        raise RuntimeError(
            "Demucs AI engine is not installed yet. Run install_ai.bat or choose the Fast DSP engine."
        )

    import torch  # type: ignore
    from demucs.apply import apply_model  # type: ignore
    from demucs.pretrained import get_model  # type: ignore

    device = caps["device"]
    if progress_cb:
        progress_cb(12, f"Loading Demucs ({model_name}) on {device.upper()}...")

    model = get_model(model_name)
    model.to(device)
    model.eval()
    target_sr = int(getattr(model, "samplerate", 44100))

    audio, sr = sf.read(str(input_wav), dtype="float32", always_2d=True)
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    elif audio.shape[1] > 2:
        audio = audio[:, :2]
    if sr != target_sr:
        gcd = int(np.gcd(sr, target_sr))
        up = target_sr // gcd
        down = sr // gcd
        left = signal.resample_poly(audio[:, 0], up, down).astype(np.float32)
        right = signal.resample_poly(audio[:, 1], up, down).astype(np.float32)
        audio = np.stack([left, right], axis=1)
        sr = target_sr

    # Shape expected by Demucs: [batch=1, channels=2, samples]
    wav = torch.from_numpy(audio.T.copy()).float()
    ref = wav.mean(0)
    ref_mean = ref.mean()
    ref_std = ref.std().clamp(min=1e-8)
    wav_norm = ((wav - ref_mean) / ref_std).unsqueeze(0)

    total_samples = max(1, wav.shape[1])
    segment_sec = min(caps["segment"], float(getattr(model, "segment", 7.8) or 7.8))
    est_chunks = max(1, int(np.ceil((total_samples / float(sr)) / max(1.0, segment_sec * 0.75))))
    seen_chunks = {"n": 0}

    def _on_chunk(state: dict[str, Any]) -> None:
        if state.get("state") == "end":
            seen_chunks["n"] += 1
            frac = min(1.0, seen_chunks["n"] / float(est_chunks))
            if progress_cb:
                mapped = 20 + int(frac * 72)
                progress_cb(mapped, f"AI separating on {device.upper()}... {int(frac * 100)}%")

    if progress_cb:
        progress_cb(20, f"AI separating on {device.upper()}...")

    import inspect
    supports_callback = "callback" in inspect.signature(apply_model).parameters
    with torch.no_grad():
        sources = apply_model(
            model,
            wav_norm,
            shifts=1,
            split=True,
            overlap=0.25,
            progress=False,
            device=device,
            segment=segment_sec,
            **({"callback": _on_chunk} if supports_callback else {}),
        )[0]

    sources = (sources.cpu() * ref_std) + ref_mean
    source_names = list(model.sources)

    del model, wav_norm
    if device == "cuda" and torch.cuda.is_available():
        torch.cuda.empty_cache()

    if progress_cb:
        progress_cb(94, "Writing stem WAV files...")

    stems: dict[str, str] = {}
    name_to_arr: dict[str, np.ndarray] = {}
    for idx, sname in enumerate(source_names):
        name_to_arr[sname] = sources[idx].numpy().T.astype(np.float32)

    vocals_arr = name_to_arr.get("vocals")
    if vocals_arr is not None:
        dst_v = job_dir / "vocals.wav"
        sf.write(str(dst_v), _safe_peak_normalize(vocals_arr), sr, subtype="PCM_16")
        stems["vocals"] = dst_v.name

    inst_parts = [arr for sname, arr in name_to_arr.items() if sname != "vocals"]
    if inst_parts:
        inst_mix = np.sum(inst_parts, axis=0)
        dst_i = job_dir / "instrumental.wav"
        sf.write(str(dst_i), _safe_peak_normalize(inst_mix), sr, subtype="PCM_16")
        stems = {"instrumental": dst_i.name, **stems}

    if not two_stems:
        for sname, arr in name_to_arr.items():
            if sname == "vocals":
                continue
            dst_s = job_dir / f"{sname}.wav"
            sf.write(str(dst_s), _safe_peak_normalize(arr), sr, subtype="PCM_16")
            stems[sname] = dst_s.name

    return stems


def start_separation_job(
    original_filename: str,
    upload_path: Path,
    engine: str = "fast_dsp",
    mode: str = "2stems",
    model_name: str = "htdemucs",
    strength: float = 0.88,
    low_cut_hz: float = 150.0,
    high_cut_hz: float = 6500.0,
    folder_id: str | None = None,
) -> dict[str, Any]:
    """Create and launch a background vocal separation job."""
    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    clean_folder = (folder_id or "").strip() or None
    if clean_folder is not None:
        with _PLAYLISTS_LOCK:
            if clean_folder not in _PLAYLISTS:
                clean_folder = None

    title = _safe_stem_name(Path(original_filename).stem)
    job: dict[str, Any] = {
        "id": job_id,
        "title": title,
        "original_filename": original_filename,
        "upload_path": str(upload_path),
        "folder_id": clean_folder,
        "engine": engine,
        "mode": mode,
        "model_name": model_name,
        "strength": strength,
        "low_cut_hz": low_cut_hz,
        "high_cut_hz": high_cut_hz,
        "status": "queued",
        "progress": 0,
        "message": "Queued...",
        "error": None,
        "duration_sec": None,
        "sample_rate": 44100,
        "stems": {},
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }

    with _JOBS_LOCK:
        active_count = sum(
            1 for j in _JOBS.values() if j.get("status") in {"queued", "processing"}
        )
        if active_count > 0:
            job["message"] = f"Queued (position #{active_count + 1})..."
        _JOBS[job_id] = job
    _save_jobs_index()

    _SEPARATION_EXECUTOR.submit(_execute_job, job_id)
    return dict(job)


def _execute_job(job_id: str) -> None:
    started = time.perf_counter()
    job = get_job(job_id)
    if not job:
        return

    job_dir = JOBS_DIR / job_id
    upload_path = Path(job["upload_path"])
    original_wav = job_dir / "original.wav"

    def progress_cb(pct: int, msg: str) -> None:
        _update_job(job_id, progress=pct, message=msg)

    try:
        _update_job(job_id, status="processing", progress=5, message="Decoding audio file...")
        audio, sr = decode_to_stereo_wav(upload_path, original_wav, target_sr=44100)
        duration_sec = round(float(audio.shape[0]) / float(sr), 2)
        _update_job(job_id, duration_sec=duration_sec, sample_rate=sr)

        if job["engine"] == "demucs":
            stems = run_demucs_separation(
                original_wav,
                job_dir,
                model_name=job.get("model_name", "htdemucs"),
                two_stems=(job.get("mode", "2stems") != "4stems"),
                progress_cb=progress_cb,
            )
        else:
            stems = run_fast_dsp_separation(
                audio,
                sr,
                job_dir,
                strength=float(job.get("strength", 0.88)),
                low_cut_hz=float(job.get("low_cut_hz", 150.0)),
                high_cut_hz=float(job.get("high_cut_hz", 6500.0)),
                progress_cb=progress_cb,
            )

        all_stems = {**stems, "original": original_wav.name}
        elapsed = round(time.perf_counter() - started, 1)
        _update_job(
            job_id,
            status="completed",
            progress=100,
            message=f"Completed in {elapsed}s",
            elapsed_sec=elapsed,
            stems=all_stems,
        )
        notify_desktop(
            "Instrumental Ready — PROJECT RUKA",
            f"{job.get('title', 'Track')} finished in {elapsed}s.",
        )
    except Exception as exc:
        _update_job(
            job_id,
            status="failed",
            message="Separation failed",
            error=str(exc),
        )
        notify_desktop(
            "Separation Failed — PROJECT RUKA",
            f"{job.get('title', 'Track')}: {str(exc)[:120]}",
        )


def create_upload_path(filename: str) -> Path:
    ext = Path(filename).suffix.lower() or ".wav"
    safe = _safe_stem_name(Path(filename).stem)
    return UPLOADS_DIR / f"{uuid.uuid4().hex[:10]}_{safe}{ext}"
