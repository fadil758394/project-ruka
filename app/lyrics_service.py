from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import soundfile as sf
from scipy import signal

LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
LRCLIB_USER_AGENT = "PROJECT-RUKA/1.2 (https://github.com/fadil758394/project-ruka)"


def detect_whisper_available() -> bool:
    """Return True when faster-whisper is installed in the active Python environment."""
    return importlib.util.find_spec("faster_whisper") is not None


def format_lrc_timestamp(seconds: float) -> str:
    """Format seconds into standard LRC timestamp [mm:ss.xx]."""
    sec = max(0.0, float(seconds))
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"[{mins:02d}:{rem:05.2f}]"


def _load_mono_16k(audio_path: Path) -> np.ndarray:
    """Decode WAV/audio into 16 kHz mono float32 numpy array (bypasses PyAV metadata_errors bug)."""
    data, in_sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1).astype(np.float32)
    if in_sr != 16000:
        gcd = int(np.gcd(in_sr, 16000))
        mono = signal.resample_poly(mono, 16000 // gcd, in_sr // gcd).astype(np.float32)
    return np.ascontiguousarray(mono, dtype=np.float32)


def search_lrclib(query: str, duration_sec: float | None = None) -> dict[str, Any]:
    """Search LRCLIB for synced (.lrc) lyrics by track title / artist."""
    q = (query or "").strip()
    if not q:
        return {"query": "", "matches": [], "best": None}

    headers = {"User-Agent": LRCLIB_USER_AGENT}
    with httpx.Client(timeout=12.0, headers=headers) as client:
        resp = client.get(LRCLIB_SEARCH_URL, params={"q": q})
        resp.raise_for_status()
        raw_items = resp.json()

    if not isinstance(raw_items, list):
        return {"query": q, "matches": [], "best": None}

    matches: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        synced = (item.get("syncedLyrics") or "").strip()
        plain = (item.get("plainLyrics") or "").strip()
        if not synced and not plain:
            continue
        matches.append(
            {
                "id": item.get("id"),
                "trackName": item.get("trackName") or "",
                "artistName": item.get("artistName") or "",
                "albumName": item.get("albumName") or "",
                "duration": item.get("duration"),
                "syncedLyrics": synced or None,
                "plainLyrics": plain or None,
            }
        )

    def _score(entry: dict[str, Any]) -> tuple[int, float]:
        has_synced = 0 if entry.get("syncedLyrics") else 1
        dur = entry.get("duration")
        if duration_sec is not None and isinstance(dur, (int, float)):
            diff = abs(float(dur) - float(duration_sec))
        else:
            diff = 9999.0
        return (has_synced, diff)

    matches.sort(key=_score)
    best = next((m for m in matches if m.get("syncedLyrics")), None)
    return {
        "query": q,
        "matches": matches[:10],
        "best": best,
    }


def generate_whisper_lrc(
    audio_path: Path,
    language: str | None = None,
    model_size: str = "small",
) -> dict[str, Any]:
    """Transcribe an audio stem (ideally vocals.wav) into a synced .lrc string using faster-whisper."""
    if not detect_whisper_available():
        raise RuntimeError(
            "faster-whisper belum terpasang di .venv. Jalankan: .venv\\Scripts\\python.exe -m pip install faster-whisper"
        )

    if model_size not in {"tiny", "base", "small", "medium", "large-v3"}:
        model_size = "small"

    clean_lang = (language or "").strip().lower() or None
    audio_16k = _load_mono_16k(audio_path)

    device = "cpu"
    compute_type = "int8"
    has_cuda = False
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            device = "cuda"
            compute_type = "float16"
            has_cuda = True
    except Exception:
        pass

    from faster_whisper import WhisperModel  # type: ignore

    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    try:
        segments, info = model.transcribe(
            audio_16k,
            language=clean_lang,
            vad_filter=True,
            beam_size=5,
        )
        lrc_lines: list[str] = []
        for seg in segments:
            text = (seg.text or "").strip()
            if not text:
                continue
            lrc_lines.append(f"{format_lrc_timestamp(seg.start)} {text}")
        detected_lang = getattr(info, "language", None) or clean_lang or "auto"
    finally:
        del model
        if has_cuda:
            try:
                import torch  # type: ignore

                torch.cuda.empty_cache()
            except Exception:
                pass

    return {
        "lrc": "\n".join(lrc_lines),
        "lines": len(lrc_lines),
        "language": detected_lang,
        "model": model_size,
        "device": device,
        "source": "whisper",
    }