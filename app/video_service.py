from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .config import JOBS_DIR, VIDEO_INDEX_FILE, VIDEOS_DIR
from .lyrics_service import romanize_japanese_line
from .notifications import notify_desktop
from .separator import get_ffmpeg_binary, get_job

_VIDEO_LOCK = threading.Lock()
_VIDEO_JOBS: dict[str, dict[str, Any]] = {}
_RENDER_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ruka-video")
_CAPS_CACHE: dict[str, Any] | None = None

_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_LRC_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_META_RE = re.compile(r"^\s*\[([a-zA-Z]+):([^\]]*)\]\s*$")
_TIME_US_RE = re.compile(r"out_time_us=(\d+)")

VIDEO_FORMATS: dict[str, dict[str, Any]] = {
    "youtube_1080p": {
        "id": "youtube_1080p",
        "label": "YouTube 1080p (1920×1080 · 16:9)",
        "width": 1920,
        "height": 1080,
        "aspect": "16:9",
    },
    "youtube_720p": {
        "id": "youtube_720p",
        "label": "YouTube 720p Fast (1280×720 · 16:9)",
        "width": 1280,
        "height": 720,
        "aspect": "16:9",
    },
    "shorts_1080x1920": {
        "id": "shorts_1080x1920",
        "label": "YouTube Shorts / Reels (1080×1920 · 9:16)",
        "width": 1080,
        "height": 1920,
        "aspect": "9:16",
    },
}

VIDEO_THEMES: dict[str, dict[str, Any]] = {
    "midnight_neon": {
        "id": "midnight_neon",
        "label": "Midnight Neon",
        "bg_top": "#070b18",
        "bg_mid": "#111b3a",
        "bg_bottom": "#080d1e",
        "glow_a": "#0ea5e9",
        "glow_b": "#7c3aed",
        "accent": "#38bdf8",
        "accent_alt": "#a78bfa",
        "text_primary": "#f8fafc",
        "text_romaji": "#bae6fd",
        "text_dim": "#94a3b8",
        "outline": "#050914",
        "pitch_active": "#fde047",
        "pitch_bar": "#38bdf8",
        "vis_color": "#38bdf8",
    },
    "sakura_night": {
        "id": "sakura_night",
        "label": "Sakura Night",
        "bg_top": "#120818",
        "bg_mid": "#2b1332",
        "bg_bottom": "#0f0916",
        "glow_a": "#ec4899",
        "glow_b": "#8b5cf6",
        "accent": "#f472b6",
        "accent_alt": "#fbcfe8",
        "text_primary": "#fff1f2",
        "text_romaji": "#fbcfe8",
        "text_dim": "#c4b5c9",
        "outline": "#140714",
        "pitch_active": "#fde68a",
        "pitch_bar": "#f472b6",
        "vis_color": "#f472b6",
    },
    "sunset_glow": {
        "id": "sunset_glow",
        "label": "Sunset Glow",
        "bg_top": "#160c14",
        "bg_mid": "#3b1c24",
        "bg_bottom": "#120b10",
        "glow_a": "#f97316",
        "glow_b": "#f59e0b",
        "accent": "#fbbf24",
        "accent_alt": "#fb923c",
        "text_primary": "#fffbeb",
        "text_romaji": "#fde68a",
        "text_dim": "#d6b8a8",
        "outline": "#180a08",
        "pitch_active": "#67e8f9",
        "pitch_bar": "#fbbf24",
        "vis_color": "#fb923c",
    },
    "emerald_lofi": {
        "id": "emerald_lofi",
        "label": "Emerald Lo-Fi",
        "bg_top": "#071312",
        "bg_mid": "#0f2e2b",
        "bg_bottom": "#061010",
        "glow_a": "#10b981",
        "glow_b": "#06b6d4",
        "accent": "#34d399",
        "accent_alt": "#6ee7b7",
        "text_primary": "#ecfdf5",
        "text_romaji": "#a7f3d0",
        "text_dim": "#90b8ab",
        "outline": "#051210",
        "pitch_active": "#fde047",
        "pitch_bar": "#34d399",
        "vis_color": "#34d399",
    },
    "studio_minimal": {
        "id": "studio_minimal",
        "label": "Studio Minimal",
        "bg_top": "#090a0d",
        "bg_mid": "#191c24",
        "bg_bottom": "#090a0d",
        "glow_a": "#64748b",
        "glow_b": "#334155",
        "accent": "#ffffff",
        "accent_alt": "#cbd5e1",
        "text_primary": "#ffffff",
        "text_romaji": "#cbd5e1",
        "text_dim": "#94a3b8",
        "outline": "#000000",
        "pitch_active": "#38bdf8",
        "pitch_bar": "#e2e8f0",
        "vis_color": "#e2e8f0",
    },
}

DEFAULT_FONTS = [
    {"id": "Meiryo", "label": "Meiryo (Clean JP + EN)"},
    {"id": "Yu Gothic", "label": "Yu Gothic (Modern JP)"},
    {"id": "Noto Sans JP", "label": "Noto Sans JP"},
    {"id": "Segoe UI", "label": "Segoe UI (Sharp Latin)"},
    {"id": "Arial", "label": "Arial (Universal)"},
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^\w\-. ]+", "_", text or "").strip(" ._")
    return cleaned[:80] or "lyrics_video"


def _load_video_index() -> None:
    if not VIDEO_INDEX_FILE.exists():
        return
    try:
        data = json.loads(VIDEO_INDEX_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            with _VIDEO_LOCK:
                for vid, job in data.items():
                    if job.get("status") in {"queued", "rendering"}:
                        job["status"] = "failed"
                        job["error"] = "Interrupted when server restarted."
                    _VIDEO_JOBS[vid] = job
    except Exception:
        pass


def _save_video_index() -> None:
    with _VIDEO_LOCK:
        snapshot = dict(_VIDEO_JOBS)
    try:
        VIDEO_INDEX_FILE.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


_load_video_index()


def _probe_nvenc(ffmpeg: str) -> bool:
    """Verify h264_nvenc actually initializes on the current GPU (not just listed)."""
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1:r=30",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


def detect_video_capabilities(force_refresh: bool = False) -> dict[str, Any]:
    global _CAPS_CACHE
    if _CAPS_CACHE is not None and not force_refresh:
        return dict(_CAPS_CACHE)

    ffmpeg = get_ffmpeg_binary()
    has_nvenc = False
    has_ass = False
    has_rubberband = False
    if ffmpeg:
        try:
            flt = subprocess.run(
                [ffmpeg, "-hide_banner", "-filters"],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            has_ass = any(" ass " in line for line in flt.splitlines())
            has_rubberband = any(" rubberband " in line for line in flt.splitlines())
        except Exception:
            pass
        has_nvenc = _probe_nvenc(ffmpeg)

    node = shutil.which("node.exe") or shutil.which("node")
    pitch_script = Path(__file__).resolve().parent.parent / "tools" / "pitch.cjs"
    caps = {
        "ffmpeg_available": bool(ffmpeg),
        "ass_available": has_ass,
        "nvenc_available": has_nvenc,
        "rubberband_available": has_rubberband,
        "encoder": "h264_nvenc" if has_nvenc else "libx264",
        "pitch_guide_available": bool(ffmpeg and node and pitch_script.is_file()),
        "themes": list(VIDEO_THEMES.values()),
        "formats": list(VIDEO_FORMATS.values()),
        "fonts": DEFAULT_FONTS,
    }
    _CAPS_CACHE = caps
    return dict(caps)


def _public_video_record(rec: dict[str, Any]) -> dict[str, Any]:
    out = dict(rec)
    out.pop("lrc_text", None)
    out.pop("romaji_text", None)
    out.pop("translation_text", None)
    out.pop("bg_custom", None)
    return out


def list_video_jobs(public: bool = False) -> list[dict[str, Any]]:
    with _VIDEO_LOCK:
        items = list(_VIDEO_JOBS.values())
    items.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    return [_public_video_record(j) for j in items] if public else [dict(j) for j in items]


def get_video_job(video_id: str, public: bool = False) -> dict[str, Any] | None:
    with _VIDEO_LOCK:
        job = _VIDEO_JOBS.get(video_id)
        if not job:
            return None
        return _public_video_record(job) if public else dict(job)


_ALLOWED_FONT_NAMES = {f["id"] for f in DEFAULT_FONTS}


def _sanitize_font_name(font_name: str | None) -> str:
    candidate = (font_name or "").strip()
    return candidate if candidate in _ALLOWED_FONT_NAMES else "Meiryo"


def delete_video_job(video_id: str) -> bool:
    with _VIDEO_LOCK:
        job = _VIDEO_JOBS.pop(video_id, None)
    if not job:
        return False
    _save_video_index()
    videos_root = VIDEOS_DIR.resolve()
    vdir = (VIDEOS_DIR / video_id).resolve()
    if vdir.is_relative_to(videos_root) and vdir != videos_root and vdir.exists():
        shutil.rmtree(vdir, ignore_errors=True)
    return True


def _update_video_job(video_id: str, **updates: Any) -> None:
    with _VIDEO_LOCK:
        if video_id not in _VIDEO_JOBS:
            return
        _VIDEO_JOBS[video_id].update(updates)
        _VIDEO_JOBS[video_id]["updated_at"] = _now_iso()
    _save_video_index()


# ---------- LRC / SRT / Pitch Guide Helpers ----------


def has_japanese(text: str) -> bool:
    return bool(_JP_CHAR_RE.search(text or ""))


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    s = (hex_color or "#ffffff").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (255, 255, 255)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def hex_to_ass(hex_color: str, alpha: int = 0) -> str:
    """Convert #RRGGBB + alpha (0 opaque .. 255 transparent) to ASS &HAABBGGRR."""
    r, g, b = _hex_to_rgb(hex_color)
    a = max(0, min(255, int(alpha)))
    return f"&H{a:02X}{b:02X}{g:02X}{r:02X}"


def hex_to_ass_bgr(hex_color: str) -> str:
    """Convert #RRGGBB to ASS inline color override &HBBGGRR& (no alpha)."""
    r, g, b = _hex_to_rgb(hex_color)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def _escape_ass_text(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "/")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\r", "")
        .replace("\n", "\\N")
        .strip()
    )


def _fmt_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(float(seconds) * 100)))
    h = cs_total // 360000
    m = (cs_total % 360000) // 6000
    s = (cs_total % 6000) // 100
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    h = ms_total // 3600000
    m = (ms_total % 3600000) // 60000
    s = (ms_total % 60000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _parse_translation_lines(translation_text: str) -> tuple[list[tuple[float, str]], list[str]]:
    """Parse translation input as either timed LRC pairs or plain lines."""
    timed: list[tuple[float, str]] = []
    plain: list[str] = []
    for raw in (translation_text or "").replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if not line:
            continue
        ts_matches = list(_LRC_TS_RE.finditer(line))
        if ts_matches:
            txt = line[ts_matches[-1].end() :].strip()
            if not txt:
                continue
            for m in ts_matches:
                mins = int(m.group(1))
                secs = int(m.group(2))
                frac_s = m.group(3) or "0"
                t = mins * 60.0 + secs + int(frac_s) / (10 ** len(frac_s))
                timed.append((t, txt))
        elif not _LRC_META_RE.match(line):
            plain.append(line)
    timed.sort(key=lambda pair: pair[0])
    return timed, plain


def parse_lrc(
    lrc_text: str,
    offset_sec: float = 0.0,
    duration_sec: float | None = None,
    include_romaji: bool = False,
    romaji_text: str = "",
    translation_text: str = "",
) -> list[dict[str, Any]]:
    """Parse timed LRC text into sorted [{start, end, text, romaji, translation}] cues."""
    entries: list[tuple[float, str]] = []
    header_offset = 0.0

    for raw in (lrc_text or "").replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if not line:
            continue
        ts_matches = list(_LRC_TS_RE.finditer(line))
        if not ts_matches:
            meta_m = _LRC_META_RE.match(line)
            if meta_m and meta_m.group(1).lower() == "offset":
                try:
                    header_offset = float(meta_m.group(2).strip()) / 1000.0
                except ValueError:
                    pass
            continue

        text = line[ts_matches[-1].end() :].strip()
        for m in ts_matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_s = m.group(3) or "0"
            frac = int(frac_s) / (10 ** len(frac_s))
            t = mins * 60.0 + secs + frac
            entries.append((t, text))

    if not entries:
        return []

    entries.sort(key=lambda pair: pair[0])
    total_offset = float(offset_sec) + header_offset
    rom_timed, rom_plain = _parse_translation_lines(romaji_text)
    trans_timed, trans_plain = _parse_translation_lines(translation_text)

    # Drop empty lines after using them as explicit end markers for the previous cue
    cues: list[dict[str, Any]] = []
    n = len(entries)
    cue_idx = 0
    for i, (raw_t, text) in enumerate(entries):
        if not text:
            continue
        start = max(0.0, raw_t + total_offset)
        if duration_sec is not None and start >= duration_sec - 0.15:
            continue
        if i + 1 < n:
            next_start = max(start + 0.4, entries[i + 1][0] + total_offset)
            # Cap super-long lingering lines at 12s so instrumental solos breathe cleanly
            end = min(next_start, start + 12.0)
        else:
            default_end = start + 6.0
            end = min(default_end, duration_sec) if duration_sec is not None else default_end
        if duration_sec is not None:
            end = min(end, duration_sec)
        if end <= start + 0.15:
            end = start + 0.6

        # Romaji: prefer explicit user override (timed or line-by-line), else auto-romanize Japanese
        romaji = ""
        if include_romaji:
            if rom_timed:
                best_r = min(rom_timed, key=lambda pair: abs(pair[0] - raw_t))
                if abs(best_r[0] - raw_t) <= 1.2:
                    romaji = best_r[1]
            elif rom_plain and cue_idx < len(rom_plain):
                romaji = rom_plain[cue_idx]
            if not romaji and has_japanese(text):
                romaji = romanize_japanese_line(text)
                if romaji.strip().lower() == text.strip().lower():
                    romaji = ""

        translation = ""
        if trans_timed:
            # Match closest timed translation line within 1.2s of raw timestamp
            best_t = min(trans_timed, key=lambda pair: abs(pair[0] - raw_t))
            if abs(best_t[0] - raw_t) <= 1.2:
                translation = best_t[1]
        elif trans_plain and cue_idx < len(trans_plain):
            translation = trans_plain[cue_idx]

        cues.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "text": text,
                "romaji": romaji,
                "translation": translation,
            }
        )
        cue_idx += 1
    return cues


def build_srt(cues: list[dict[str, Any]], include_romaji: bool = True, include_translation: bool = True) -> str:
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        lines = [cue["text"]]
        if include_romaji and cue.get("romaji"):
            lines.append(cue["romaji"])
        if include_translation and cue.get("translation"):
            lines.append(cue["translation"])
        blocks.append(
            f"{idx}\n{_fmt_srt_time(cue['start'])} --> {_fmt_srt_time(cue['end'])}\n"
            + "\n".join(lines)
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def build_youtube_metadata(
    title: str,
    artist: str = "",
    audio_mode: str = "instrumental",
    key_shift: int = 0,
    show_romaji: bool = True,
    show_pitch_guide: bool = True,
    has_translation: bool = False,
    channel_name: str = "",
    is_shorts: bool = False,
) -> dict[str, Any]:
    """Generate ready-to-copy YouTube Title, Description, and Tags."""
    clean_title = (title or "Untitled").strip()
    clean_artist = (artist or "").strip()
    base = f"{clean_title} - {clean_artist}" if clean_artist else clean_title

    key_label = ""
    if key_shift > 0:
        key_label = f" [Key +{key_shift}]"
    elif key_shift < 0:
        key_label = f" [Key {key_shift}]"

    if audio_mode == "instrumental":
        mode_tag = "Karaoke / Off Vocal"
    elif audio_mode == "guide_mix":
        mode_tag = "Karaoke + Guide Vocal"
    else:
        mode_tag = "Lyrics Video"

    shorts_suffix = " #Shorts" if is_shorts else ""
    yt_title = f"{base} ({mode_tag}){key_label}{shorts_suffix}"[:100]

    features: list[str] = []
    if show_romaji:
        features.append("Kanji + Romaji")
    if has_translation:
        features.append("Translation")
    if show_pitch_guide:
        features.append("Vocal Pitch Guide")
    if audio_mode == "instrumental":
        features.append("Off Vocal / Instrumental")
    elif audio_mode == "guide_mix":
        features.append("Quiet Guide Vocal")
    if key_shift != 0:
        features.append(f"Key {'+' if key_shift > 0 else ''}{key_shift}")

    desc_lines = [f"🎤 {base} — {mode_tag}{key_label}"]
    if features:
        desc_lines.append("✨ Includes: " + " · ".join(features))
    desc_lines.extend(
        [
            "",
            f"Song: {clean_title}",
        ]
    )
    if clean_artist:
        desc_lines.append(f"Artist: {clean_artist}")
    desc_lines.extend(
        [
            "Subtitles: SRT CC captions attached" if not is_shorts else "Format: 9:16 Vertical Shorts",
            "",
            "---",
            "Rendered with PROJECT RUKA Karaoke Studio.",
            "Please support the original artist by listening to the official release!",
        ]
    )
    if channel_name:
        desc_lines.append(f"Channel: {channel_name}")

    hashtags = ["#karaoke", "#lyrics", "#instrumental" if audio_mode != "original" else "#lyricvideo"]
    if show_romaji:
        hashtags.extend(["#romaji", "#jpop"])
    if is_shorts:
        hashtags.append("#Shorts")
    desc_lines.extend(["", " ".join(hashtags)])

    tags = [clean_title, f"{clean_title} karaoke", f"{clean_title} lyrics"]
    if clean_artist:
        tags.extend([clean_artist, f"{clean_artist} {clean_title}", f"{clean_artist} karaoke"])
    tags.extend(["karaoke", "off vocal", "instrumental", "romaji lyrics", "vocal pitch guide"])
    if has_translation:
        tags.append("lyrics translation")
    tags_dedup = list(dict.fromkeys(t.strip() for t in tags if t.strip()))

    description = "\n".join(desc_lines)
    txt = f"TITLE:\n{yt_title}\n\nDESCRIPTION:\n{description}\n\nTAGS:\n{', '.join(tags_dedup)}\n"
    return {
        "title": yt_title,
        "description": description,
        "tags": tags_dedup,
        "tags_csv": ", ".join(tags_dedup),
        "text": txt,
    }


def extract_pitch_bars_for_job(job_dir: Path) -> list[list[float]]:
    """Reuse tools/shared_guide.py pitch detector to return [[start_ms, end_ms, midi], ...]."""
    stem = (job_dir / "vocals.wav").resolve()
    if not stem.is_file():
        return []
    caps = detect_video_capabilities()
    if not caps["pitch_guide_available"]:
        return []
    try:
        from tools.shared_guide import _extract  # type: ignore

        stat = stem.stat()
        bars = _extract(stem, stat.st_mtime_ns, stat.st_size)
        return bars if isinstance(bars, list) else []
    except Exception:
        return []


def guess_title_and_artist(raw_title: str) -> tuple[str, str]:
    text = (raw_title or "Untitled").replace("_", " ").strip()
    for sep in (" - ", " – ", " — "):
        if sep in text:
            left, right = text.split(sep, 1)
            if left.strip() and right.strip():
                return right.strip(), left.strip()
    return text, ""


def get_job_preview_data(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise ValueError("Track job not found.")
    job_dir = (JOBS_DIR / job_id).resolve()
    if not job_dir.is_relative_to(JOBS_DIR.resolve()) or not job_dir.exists():
        raise ValueError("Track files missing on disk.")

    lrc_path = job_dir / "lyrics.lrc"
    offset_path = job_dir / "lyrics.offset"
    lrc = lrc_path.read_text(encoding="utf-8", errors="ignore") if lrc_path.is_file() else ""
    offset = 0.0
    if offset_path.is_file():
        try:
            offset = float(offset_path.read_text(encoding="ascii").strip())
        except Exception:
            offset = 0.0

    title, artist = guess_title_and_artist(job.get("title", ""))
    stems = list((job.get("stems") or {}).keys())
    has_vocals = "vocals" in stems and (job_dir / job["stems"]["vocals"]).is_file()
    return {
        "job_id": job_id,
        "title": title,
        "artist": artist,
        "duration_sec": job.get("duration_sec") or 0.0,
        "stems": stems,
        "has_vocals": has_vocals,
        "has_pitch_guide": has_vocals and detect_video_capabilities()["pitch_guide_available"],
        "lrc": lrc,
        "lrc_offset": offset,
    }


# ---------- Pure-Python Gradient PNG Generator (Zero Pillow Dependency) ----------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_gradient_png(width: int, height: int, theme: dict[str, Any], out_path: Path) -> Path:
    """Create a smooth cinematic studio background PNG using numpy + zlib."""
    # Render at half res then let ffmpeg upscale with bilinear smoothing (ultra fast & crisp gradients!)
    rw = max(320, width // 2)
    rh = max(180, height // 2)
    y = np.linspace(0.0, 1.0, rh, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, rw, dtype=np.float32)[None, :]

    c_top = np.array(_hex_to_rgb(theme["bg_top"]), dtype=np.float32)
    c_mid = np.array(_hex_to_rgb(theme["bg_mid"]), dtype=np.float32)
    c_bot = np.array(_hex_to_rgb(theme["bg_bottom"]), dtype=np.float32)
    glow_a = np.array(_hex_to_rgb(theme["glow_a"]), dtype=np.float32)
    glow_b = np.array(_hex_to_rgb(theme["glow_b"]), dtype=np.float32)

    # 3-stop diagonal vertical blend
    t = np.clip(y * 0.85 + x * 0.15, 0.0, 1.0)
    top_mix = np.clip(t * 2.0, 0.0, 1.0)[..., None]
    bot_mix = np.clip((t - 0.5) * 2.0, 0.0, 1.0)[..., None]
    img = np.where(
        t[..., None] < 0.5,
        c_top * (1.0 - top_mix) + c_mid * top_mix,
        c_mid * (1.0 - bot_mix) + c_bot * bot_mix,
    )

    # Soft radial ambient glows
    d_a = ((x - 0.22) ** 2) / 0.16 + ((y - 0.28) ** 2) / 0.22
    w_a = (np.exp(-d_a * 1.8) * 0.26)[..., None]
    d_b = ((x - 0.80) ** 2) / 0.18 + ((y - 0.72) ** 2) / 0.24
    w_b = (np.exp(-d_b * 1.7) * 0.24)[..., None]
    img = img + glow_a * w_a + glow_b * w_b

    # Subtle vignette
    vig = 1.0 - 0.34 * np.clip(((x - 0.5) ** 2 + (y - 0.5) ** 2) * 2.2, 0.0, 1.0)
    img = np.clip(img * vig[..., None], 0.0, 255.0).astype(np.uint8)

    # Write PNG (color type 2 = RGB)
    raw = b"".join(b"\x00" + row.tobytes() for row in img)
    ihdr = struct.pack(">IIBBBBB", rw, rh, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=4))
        + _png_chunk(b"IEND", b"")
    )
    out_path.write_bytes(png_bytes)
    return out_path


# ---------- ASS Subtitle & Karaoke Pitch Guide Builder ----------


def _build_karaoke_tags(text: str, active_dur_sec: float) -> str:
    """Build smooth ASS \\kf fill tags weighted naturally across CJK or Latin tokens."""
    clean = _escape_ass_text(text)
    if not clean:
        return ""
    total_cs = max(12, int(round(active_dur_sec * 100)))

    if has_japanese(clean):
        # Smooth character-by-character sweep for Japanese lines
        chars = [ch for ch in clean]
        weights = [0.25 if ch in " 　、。,.!！?？・" else 1.0 for ch in chars]
        w_sum = sum(weights) or 1.0
        parts: list[str] = []
        used = 0
        for idx, (ch, w) in enumerate(zip(chars, weights)):
            if idx == len(chars) - 1:
                cs = max(1, total_cs - used)
            else:
                cs = max(1, int(round(total_cs * (w / w_sum))))
                used += cs
            parts.append(f"{{\\kf{cs}}}{ch}")
        return "".join(parts)

    words = clean.split(" ")
    if len(words) <= 1:
        return f"{{\\kf{total_cs}}}{clean}"
    weights = [max(1.0, float(len(w))) + 0.6 for w in words]
    w_sum = sum(weights) or 1.0
    parts = []
    used = 0
    for idx, (word, w) in enumerate(zip(words, weights)):
        if idx == len(words) - 1:
            cs = max(1, total_cs - used)
        else:
            cs = max(2, int(round(total_cs * (w / w_sum))))
            used += cs
        suffix = " " if idx < len(words) - 1 else ""
        parts.append(f"{{\\kf{cs}}}{word}{suffix}")
    return "".join(parts)


def _natural_sweep_duration(text: str, cue_dur: float) -> float:
    """Match Local AI Studio's JOYSOUND sweep timing: span the full lyric line (capped at 10s)."""
    return max(0.4, min(float(cue_dur), 10.0))


_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_SMALL_KANA = set("ぁぃぅぇぉゃゅょっゎァィゥェォャュョッヮー")
_SYMBOL_ONLY_RE = re.compile(r"^[\s♪♫♩♬🎵🎶〜～・….\-—_]+$")


def _midi_to_note_name(midi: int) -> str:
    note = _NOTE_NAMES[midi % 12]
    octave = (midi // 12) - 1
    return f"{note}{octave}"


def _split_lyric_tokens(text: str) -> list[str]:
    """Match Local AI Studio's JOYSOUND syllable/word splitter."""
    clean = (text or "").strip()
    if not clean or _SYMBOL_ONLY_RE.match(clean):
        return []
    if not has_japanese(clean):
        return [tok for tok in clean.split() if tok]
    chars = [ch for ch in clean if not ch.isspace()]
    tokens: list[str] = []
    for ch in chars:
        if ch in _SMALL_KANA and tokens:
            tokens[-1] += ch
        else:
            tokens.append(ch)
    return tokens


def _build_pitch_bar_labels(bars: list[list[float]], cues: list[dict[str, Any]]) -> dict[int, str]:
    """Map each LRC line's syllables/words onto the melody bars in its time window."""
    labels: dict[int, str] = {}
    if not bars or not cues:
        return labels
    for cue in cues:
        tokens = _split_lyric_tokens(cue.get("text", ""))
        if not tokens:
            continue
        line_start = float(cue["start"])
        line_end = float(cue["end"])
        matched = [
            idx
            for idx, b in enumerate(bars)
            if len(b) >= 3 and (line_start - 0.15) <= 0.5 * (float(b[0]) + float(b[1])) / 1000.0 < (line_end - 0.05)
        ]
        if not matched:
            continue
        n_bars = len(matched)
        n_tok = len(tokens)
        if n_tok <= n_bars:
            for t_i, tok in enumerate(tokens):
                slot = min(n_bars - 1, (t_i * n_bars) // n_tok)
                b_idx = matched[slot]
                labels[b_idx] = (labels[b_idx] + tok) if b_idx in labels else tok
        else:
            joiner = "" if has_japanese(cue.get("text", "")) else " "
            for s_i, b_idx in enumerate(matched):
                t_start = (s_i * n_tok) // n_bars
                t_end = ((s_i + 1) * n_tok) // n_bars
                if t_end > t_start:
                    labels[b_idx] = joiner.join(tokens[t_start:t_end])
    return labels


def _fit_font_size(text: str, base_fs: int, max_width_px: int, min_scale: float = 0.58) -> int:
    """Estimate line width and shrink only extra-long lines so they stay crisp on one line."""
    clean = (text or "").strip()
    if not clean:
        return base_fs
    est_units = 0.0
    for ch in clean:
        est_units += 1.04 if ord(ch) > 0x2E80 else 0.56
    est_px = est_units * base_fs
    if est_px <= max_width_px:
        return base_fs
    ratio = max(min_scale, max_width_px / max(1.0, est_px))
    return max(20, int(round(base_fs * ratio)))


def _append_pitch_guide_events(
    events: list[str],
    pitch_bars: list[list[float]],
    cues: list[dict[str, Any]],
    duration_sec: float,
    width: int,
    height: int,
    is_portrait: bool,
    key_shift: int,
    font_name: str,
    theme: dict[str, Any],
) -> None:
    """Render Local AI Studio's JOYSOUND-style pitch guide with note labels & syllables."""
    if not pitch_bars:
        return

    margin_x = int(width * (0.045 if not is_portrait else 0.04))
    axis_w = int(width * (0.036 if not is_portrait else 0.055))
    box_x = margin_x
    track_x = box_x + axis_w
    box_w = width - margin_x * 2
    track_w = box_w - axis_w
    box_h = int(height * (0.21 if not is_portrait else 0.15))
    box_y = int(height * (0.082 if not is_portrait else 0.09))
    box_x2 = box_x + box_w
    box_y2 = box_y + box_h
    pad_top = int(box_h * 0.10)
    pad_bot = int(box_h * 0.21)  # Extra room under lowest bar for larger syllable label
    inner_h = max(32, box_h - pad_top - pad_bot)

    midis = [float(b[2]) + key_shift for b in pitch_bars if len(b) >= 3]
    if not midis:
        return
    p_low = math.floor(float(np.percentile(midis, 4))) - 1.5
    p_high = math.ceil(float(np.percentile(midis, 96))) + 1.5
    if p_high - p_low < 12.0:
        center = 0.5 * (p_low + p_high)
        p_low, p_high = center - 6.0, center + 6.0

    def midi_to_y(m_val: float) -> int:
        norm = max(0.0, min(1.0, (m_val - p_low) / max(1e-6, p_high - p_low)))
        return int(round(box_y + pad_top + (1.0 - norm) * inner_h))

    window_sec = 5.6 if not is_portrait else 4.2
    px_per_sec = track_w / window_sec
    playhead_frac = 0.22
    playhead_x = int(track_x + track_w * playhead_frac)
    lead_sec = window_sec * (1.0 - playhead_frac)
    trail_sec = window_sec * playhead_frac

    end_t = _fmt_ass_time(duration_sec)
    clip = f"\\clip({track_x},{box_y},{box_x2},{box_y2})"

    # Backdrop panel
    events.append(
        f"Dialogue: 0,0:00:00.00,{end_t},Shape,,0,0,0,,"
        f"{{\\an7\\pos({box_x},{box_y})\\c&H180D09&\\alpha&H48&\\p1}}m 0 0 l {box_w} 0 {box_w} {box_h} 0 {box_h}{{\\p0}}"
    )
    # Top & bottom accent borders
    accent_bgr = hex_to_ass_bgr(theme["accent"])
    events.append(
        f"Dialogue: 0,0:00:00.00,{end_t},Shape,,0,0,0,,"
        f"{{\\an7\\pos({box_x},{box_y})\\c{accent_bgr}\\1a&H88&\\p1}}m 0 0 l {box_w} 0 {box_w} 2 0 2{{\\p0}}"
    )
    events.append(
        f"Dialogue: 0,0:00:00.00,{end_t},Shape,,0,0,0,,"
        f"{{\\an7\\pos({box_x},{box_y2 - 2})\\c{accent_bgr}\\1a&H88&\\p1}}m 0 0 l {box_w} 0 {box_w} 2 0 2{{\\p0}}"
    )

    # Musical note grid lines (emphasize C and F notes) + left note axis labels
    note_fs = max(14, int(round(box_h * 0.088)))
    for m in range(int(math.ceil(p_low)), int(math.floor(p_high)) + 1):
        is_c = (m % 12) == 0
        is_f = (m % 12) == 5
        if not is_c and not is_f and (m % 3 != 0):
            continue
        ly = midi_to_y(float(m))
        line_tag = f"\\c{accent_bgr}\\1a&HBE&" if is_c else "\\c&HFFFFFF&\\1a&HE4&"
        line_h = 2 if is_c else 1
        events.append(
            f"Dialogue: 0,0:00:00.00,{end_t},Shape,,0,0,0,,"
            f"{{\\an7\\pos({track_x},{ly}){line_tag}\\p1}}m 0 0 l {track_w} 0 {track_w} {line_h} 0 {line_h}{{\\p0}}"
        )
        if is_c or is_f:
            lbl_tag = f"\\c{accent_bgr}\\1a&H19&" if is_c else "\\c&HE1D5CB&\\1a&H6E&"
            events.append(
                f"Dialogue: 1,0:00:00.00,{end_t},PitchLabel,,0,0,0,,"
                f"{{\\an6\\pos({track_x - 10},{ly})\\fs{note_fs}{lbl_tag}}}{_midi_to_note_name(m)}"
            )

    # Vertical phrase-start dashed-style subtle markers synced to LRC timestamps
    for cue in cues:
        ct = float(cue["start"])
        if ct <= 0.05 or ct >= duration_sec:
            continue
        vs = max(0.0, ct - lead_sec)
        ve = min(duration_sec, ct + trail_sec)
        if ve <= vs + 0.05:
            continue
        mx1 = int(round(playhead_x + (ct - vs) * px_per_sec))
        mx2 = int(round(playhead_x + (ct - ve) * px_per_sec))
        events.append(
            f"Dialogue: 1,{_fmt_ass_time(vs)},{_fmt_ass_time(ve)},Shape,,0,0,0,,"
            f"{{\\an7{clip}\\move({mx1},{box_y},{mx2},{box_y})\\c&HFFFFFF&\\alpha&HD4&\\p1}}m 0 0 l 2 0 2 {box_h} 0 {box_h}{{\\p0}}"
        )

    bar_h = max(10, int(round(box_h * 0.082)))
    syllable_fs = max(18, int(round(box_h * 0.125)))
    usable_bars = pitch_bars[:6000]
    bar_labels = _build_pitch_bar_labels(usable_bars, cues)
    bar_dim_bgr = hex_to_ass_bgr(theme["pitch_bar"])
    active_bgr = hex_to_ass_bgr(theme["pitch_active"])

    for b_idx, b in enumerate(usable_bars):
        if len(b) < 3:
            continue
        start_s = float(b[0]) / 1000.0
        end_s = float(b[1]) / 1000.0
        if end_s <= start_s or start_s >= duration_sec:
            continue
        midi = max(p_low, min(p_high, float(b[2]) + key_shift))
        y_center = midi_to_y(midi)
        y_top = y_center - bar_h // 2
        bar_w = max(10, int(round((end_s - start_s) * px_per_sec)))

        vis_start = max(0.0, start_s - lead_sec)
        vis_end = min(duration_sec, end_s + trail_sec)
        if vis_end <= vis_start + 0.02:
            continue

        # Phase 1: Upcoming bright bar (until playhead hits start_s)
        if start_s > vis_start + 0.02:
            x1 = int(round(playhead_x + (start_s - vis_start) * px_per_sec))
            x2 = int(round(playhead_x))
            events.append(
                f"Dialogue: 2,{_fmt_ass_time(vis_start)},{_fmt_ass_time(start_s)},PitchBar,,0,0,0,,"
                f"{{\\an7{clip}\\move({x1},{y_top},{x2},{y_top})\\p1}}m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}{{\\p0}}"
            )

        # Phase 2: Active golden bar (while playhead crosses note)
        a_start = max(0.0, start_s)
        a_end = min(duration_sec, end_s)
        if a_end > a_start + 0.01:
            ax1 = int(round(playhead_x))
            ax2 = int(round(playhead_x - (a_end - a_start) * px_per_sec))
            events.append(
                f"Dialogue: 3,{_fmt_ass_time(a_start)},{_fmt_ass_time(a_end)},PitchActive,,0,0,0,,"
                f"{{\\an7{clip}\\move({ax1},{y_top},{ax2},{y_top})\\p1}}m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}{{\\p0}}"
            )

        # Phase 3: Passed dimmed bar (after note leaves playhead)
        if vis_end > a_end + 0.02:
            px1 = int(round(playhead_x - (a_end - start_s) * px_per_sec))
            px2 = int(round(playhead_x - (vis_end - start_s) * px_per_sec))
            events.append(
                f"Dialogue: 1,{_fmt_ass_time(a_end)},{_fmt_ass_time(vis_end)},Shape,,0,0,0,,"
                f"{{\\an7{clip}\\move({px1},{y_top},{px2},{y_top})\\c{bar_dim_bgr}\\1a&HA5&\\p1}}m 0 0 l {bar_w} 0 {bar_w} {bar_h} 0 {bar_h}{{\\p0}}"
            )

        # JOYSOUND syllable/word label directly underneath this pitch bar
        raw_lbl = bar_labels.get(b_idx, "")
        if raw_lbl:
            lbl = _escape_ass_text(raw_lbl)
            ly_txt = y_top + bar_h + int(round(syllable_fs * 0.65))
            if start_s > vis_start + 0.02:
                x1 = int(round(playhead_x + (start_s - vis_start) * px_per_sec))
                x2 = int(round(playhead_x))
                events.append(
                    f"Dialogue: 2,{_fmt_ass_time(vis_start)},{_fmt_ass_time(start_s)},PitchSyllable,,0,0,0,,"
                    f"{{\\an4{clip}\\move({x1},{ly_txt},{x2},{ly_txt})\\fs{syllable_fs}\\c&HFCF8FA&}}{lbl}"
                )
            if a_end > a_start + 0.01:
                ax1 = int(round(playhead_x))
                ax2 = int(round(playhead_x - (a_end - a_start) * px_per_sec))
                events.append(
                    f"Dialogue: 3,{_fmt_ass_time(a_start)},{_fmt_ass_time(a_end)},PitchSyllable,,0,0,0,,"
                    f"{{\\an4{clip}\\move({ax1},{ly_txt},{ax2},{ly_txt})\\fs{syllable_fs + 2}\\b1\\c{active_bgr}}}{lbl}"
                )
            if vis_end > a_end + 0.02:
                px1 = int(round(playhead_x - (a_end - start_s) * px_per_sec))
                px2 = int(round(playhead_x - (vis_end - start_s) * px_per_sec))
                events.append(
                    f"Dialogue: 1,{_fmt_ass_time(a_end)},{_fmt_ass_time(vis_end)},PitchSyllable,,0,0,0,,"
                    f"{{\\an4{clip}\\move({px1},{ly_txt},{px2},{ly_txt})\\fs{syllable_fs}\\c&HB8A394&\\1a&H80&}}{lbl}"
                )

    # Playhead vertical indicator line (drawn above bars)
    events.append(
        f"Dialogue: 4,0:00:00.00,{end_t},Shape,,0,0,0,,"
        f"{{\\an7\\pos({playhead_x - 2},{box_y})\\c&HFFFFFF&\\alpha&H18&\\p1}}m 0 0 l 4 0 4 {box_h} 0 {box_h}{{\\p0}}"
    )


def build_ass_subtitles(
    cues: list[dict[str, Any]],
    width: int,
    height: int,
    theme: dict[str, Any],
    duration_sec: float,
    title: str = "",
    artist: str = "",
    channel_name: str = "",
    font_name: str = "Meiryo",
    karaoke_style: str = "sweep",
    show_romaji: bool = True,
    show_prev_next: bool = True,
    show_title_card: bool = True,
    show_countdown: bool = True,
    show_pitch_guide: bool = False,
    pitch_bars: list[list[float]] | None = None,
    has_visualizer: bool = True,
    key_shift: int = 0,
    lyric_scale: float = 1.0,
) -> str:
    is_portrait = height > width
    font_name = _sanitize_font_name(font_name)
    base_scale = (width / 1080.0) if is_portrait else (height / 1080.0)
    user_scale = max(0.7, min(1.5, float(lyric_scale or 1.0)))
    lscale = base_scale * user_scale
    has_any_translation = any((c.get("translation") or "").strip() for c in cues)

    # Extra-large TV/YouTube karaoke sizes at 1080p!
    fs_active = int(round((124 if not is_portrait else 92) * lscale))
    fs_romaji = int(round((62 if not is_portrait else 48) * lscale))
    fs_trans = int(round((52 if not is_portrait else 40) * lscale))
    fs_side = int(round((58 if not is_portrait else 44) * lscale))
    fs_title = int(round((86 if not is_portrait else 72) * base_scale))
    fs_artist = int(round((46 if not is_portrait else 38) * base_scale))
    fs_badge = int(round((26 if not is_portrait else 25) * base_scale))
    outline_px = max(3, int(round(6.0 * lscale)))
    shadow_px = max(2, int(round(3.5 * lscale)))
    margin_lr = int(round(width * (0.03 if not is_portrait else 0.04)))
    max_text_w = int(width * (0.94 if not is_portrait else 0.92))

    # Vertical anchor positions (center Y of active lyric line)
    if show_pitch_guide:
        y_center = int(height * (0.50 if (not is_portrait and has_any_translation) else (0.54 if not is_portrait else 0.48)))
    else:
        y_center = int(height * (0.45 if (not is_portrait and has_any_translation) else (0.49 if not is_portrait else 0.45)))
    if has_visualizer:
        y_center = min(y_center, int(height * (0.52 if has_any_translation else 0.56)))

    y_prev = y_center - int(round(fs_active * 1.12))
    y_romaji = y_center + int(round(fs_active * 0.78))
    y_trans = (
        (y_romaji + int(round(fs_romaji * 1.18)))
        if show_romaji
        else (y_center + int(round(fs_active * 0.78)))
    )
    if show_romaji and has_any_translation:
        y_next = y_trans + int(round(fs_trans * 1.40))
    elif show_romaji:
        y_next = y_romaji + int(round(fs_romaji * 1.38))
    elif has_any_translation:
        y_next = y_trans + int(round(fs_trans * 1.40))
    else:
        y_next = y_center + int(round(fs_active * 1.12))
    y_dots = y_center - int(round(fs_active * 0.92))

    primary_fill = hex_to_ass(theme["accent"])
    text_white = hex_to_ass(theme["text_primary"])
    romaji_col = hex_to_ass(theme["text_romaji"], alpha=16)
    trans_col = hex_to_ass(theme["text_primary"], alpha=42)
    dim_col = hex_to_ass(theme["text_dim"], alpha=55)
    outline_col = hex_to_ass(theme["outline"], alpha=8)
    shadow_col = hex_to_ass("#000000", alpha=110)
    pitch_bar_col = hex_to_ass(theme["pitch_bar"], alpha=22)
    pitch_act_col = hex_to_ass(theme["pitch_active"], alpha=0)

    header = f"""[Script Info]
Title: {_escape_ass_text(title or 'PROJECT RUKA Lyrics Video')}
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: LyricActive,{font_name},{fs_active},{primary_fill},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},5,{margin_lr},{margin_lr},0,1
Style: LyricHighlight,{font_name},{fs_active},{text_white},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},5,{margin_lr},{margin_lr},0,1
Style: LyricRomaji,{font_name},{fs_romaji},{romaji_col},{romaji_col},{outline_col},{shadow_col},-1,0,0,0,100,100,0.4,0,1,{max(2, outline_px - 1)},{max(1, shadow_px - 1)},5,{margin_lr},{margin_lr},0,1
Style: LyricTrans,{font_name},{fs_trans},{trans_col},{trans_col},{outline_col},{shadow_col},0,-1,0,0,100,100,0.2,0,1,{max(2, outline_px - 2)},{max(1, shadow_px - 1)},5,{margin_lr},{margin_lr},0,1
Style: LyricDim,{font_name},{fs_side},{dim_col},{dim_col},{outline_col},{shadow_col},0,0,0,0,100,100,0,0,1,{max(2, outline_px - 2)},{shadow_px},5,{margin_lr},{margin_lr},0,1
Style: TitleMain,{font_name},{fs_title},{text_white},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,1,0,1,{outline_px},{shadow_px},5,{margin_lr},{margin_lr},0,1
Style: TitleSub,{font_name},{fs_artist},{primary_fill},{primary_fill},{outline_col},{shadow_col},0,0,0,0,100,100,2,0,1,{max(2, outline_px - 1)},{shadow_px},5,{margin_lr},{margin_lr},0,1
Style: CornerBadge,{font_name},{fs_badge},{hex_to_ass(theme['text_primary'], alpha=65)},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,0.5,0,1,2,1,7,{int(width*0.04)},{int(width*0.04)},{int(height*0.028)},1
Style: ChannelMark,{font_name},{max(18, fs_badge - 2)},{hex_to_ass(theme['text_primary'], alpha=95)},{text_white},{outline_col},{shadow_col},0,0,0,0,100,100,0.6,0,1,2,1,9,{int(width*0.04)},{int(width*0.04)},{int(height*0.028)},1
Style: Countdown,{font_name},{int(round(fs_side * 1.15))},{primary_fill},{primary_fill},{outline_col},{shadow_col},-1,0,0,0,100,100,12,0,1,2,1,5,{margin_lr},{margin_lr},0,1
Style: PitchLabel,Arial,18,{text_white},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,0,0,1,1,0,6,0,0,0,1
Style: PitchSyllable,{font_name},22,{text_white},{text_white},{outline_col},{shadow_col},-1,0,0,0,100,100,0,0,1,2,1,4,0,0,0,1
Style: Shape,Arial,10,{text_white},{text_white},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: PitchBar,Arial,10,{pitch_bar_col},{pitch_bar_col},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
Style: PitchActive,Arial,10,{pitch_act_col},{pitch_act_col},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    events: list[str] = []
    cx = width // 2

    # Optional Local AI Studio / JOYSOUND-style scrolling pitch guide with note labels & syllables
    if show_pitch_guide and pitch_bars:
        _append_pitch_guide_events(
            events=events,
            pitch_bars=pitch_bars,
            cues=cues,
            duration_sec=duration_sec,
            width=width,
            height=height,
            is_portrait=is_portrait,
            key_shift=key_shift,
            font_name=font_name,
            theme=theme,
        )

    # Subtle channel watermark (top-right corner)
    clean_channel = _escape_ass_text(channel_name)
    if clean_channel:
        events.append(
            f"Dialogue: 4,0:00:00.00,{_fmt_ass_time(duration_sec)},ChannelMark,,0,0,0,,"
            f"{{\\fad(400,400)}}{clean_channel}"
        )

    # Title card (intro) ONLY when vocals give at least 3.2s of intro space!
    clean_title = _escape_ass_text(title)
    clean_artist = _escape_ass_text(artist)
    if show_title_card and clean_title:
        first_lyric_start = cues[0]["start"] if cues else 6.0
        show_center_intro = first_lyric_start >= 3.2
        if show_center_intro:
            intro_end = min(duration_sec, min(5.5, first_lyric_start - 0.35))
            t_fs = _fit_font_size(clean_title, fs_title, max_text_w)
            events.append(
                f"Dialogue: 4,0:00:00.20,{_fmt_ass_time(intro_end)},TitleMain,,0,0,0,,"
                f"{{\\pos({cx},{int(height * (0.45 if not show_pitch_guide else 0.50))})\\fs{t_fs}\\fad(450,600)}}{clean_title}"
            )
            if clean_artist:
                events.append(
                    f"Dialogue: 4,0:00:00.35,{_fmt_ass_time(intro_end)},TitleSub,,0,0,0,,"
                    f"{{\\pos({cx},{int(height * (0.55 if not show_pitch_guide else 0.59))})\\fad(450,600)}}{clean_artist}"
                )
            badge_start = intro_end
        else:
            # Vocals start right away — skip centered intro card to prevent lyric collision!
            badge_start = 0.0
        badge_text = f"{clean_title}  —  {clean_artist}" if clean_artist else clean_title
        if duration_sec > badge_start + 0.5:
            events.append(
                f"Dialogue: 4,{_fmt_ass_time(badge_start)},{_fmt_ass_time(duration_sec)},CornerBadge,,0,0,0,,"
                f"{{\\fad(400,500)}}{badge_text}"
            )

    # Lyric cues
    for idx, cue in enumerate(cues):
        start = cue["start"]
        end = cue["end"]
        cue_dur = max(0.3, end - start)
        t_start = _fmt_ass_time(start)
        t_end = _fmt_ass_time(end)

        # Countdown dots before first cue or long instrumental gaps (>= 7s)
        if show_countdown:
            prev_end = cues[idx - 1]["end"] if idx > 0 else 0.0
            gap = start - prev_end
            if (idx == 0 and start >= 3.2) or (idx > 0 and gap >= 7.0):
                for beat, dots in ((3.0, "●   ●   ●"), (2.0, "●   ●"), (1.0, "●")):
                    ds = start - beat
                    de = start - beat + 0.92
                    if ds >= 0.0 and de <= start:
                        events.append(
                            f"Dialogue: 4,{_fmt_ass_time(ds)},{_fmt_ass_time(de)},Countdown,,0,0,0,,"
                            f"{{\\pos({cx},{y_dots})\\fad(80,120)}}{dots}"
                        )

        # Previous line (dimmed above)
        if show_prev_next and idx > 0:
            prev_raw = cues[idx - 1]["text"]
            prev_text = _escape_ass_text(prev_raw)
            if prev_text:
                p_fs = _fit_font_size(prev_raw, fs_side, max_text_w, min_scale=0.62)
                events.append(
                    f"Dialogue: 2,{t_start},{t_end},LyricDim,,0,0,0,,"
                    f"{{\\pos({cx},{y_prev})\\fs{p_fs}\\fad(140,140)}}{prev_text}"
                )

        # Active line (sweep karaoke OR clean highlight fade) with auto-fit for long lines
        act_fs = _fit_font_size(cue["text"], fs_active, max_text_w, min_scale=0.56)
        if karaoke_style == "sweep":
            sweep_dur = _natural_sweep_duration(cue["text"], cue_dur)
            active_body = _build_karaoke_tags(cue["text"], sweep_dur)
            events.append(
                f"Dialogue: 3,{t_start},{t_end},LyricActive,,0,0,0,,"
                f"{{\\pos({cx},{y_center})\\fs{act_fs}\\fad(140,180)}}{active_body}"
            )
        else:
            active_body = _escape_ass_text(cue["text"])
            events.append(
                f"Dialogue: 3,{t_start},{t_end},LyricHighlight,,0,0,0,,"
                f"{{\\pos({cx},{y_center})\\fs{act_fs}\\fad(180,180)}}{active_body}"
            )

        # Optional Japanese Romaji line directly below active line
        romaji_raw = cue.get("romaji", "")
        romaji = _escape_ass_text(romaji_raw)
        if show_romaji and romaji:
            r_fs = _fit_font_size(romaji_raw, fs_romaji, max_text_w, min_scale=0.58)
            events.append(
                f"Dialogue: 3,{t_start},{t_end},LyricRomaji,,0,0,0,,"
                f"{{\\pos({cx},{y_romaji})\\fs{r_fs}\\fad(140,160)}}{romaji}"
            )

        # Optional translation line (EN / ID)
        trans_raw = cue.get("translation", "")
        translation = _escape_ass_text(trans_raw)
        if translation:
            tr_fs = _fit_font_size(trans_raw, fs_trans, max_text_w, min_scale=0.62)
            events.append(
                f"Dialogue: 3,{t_start},{t_end},LyricTrans,,0,0,0,,"
                f"{{\\pos({cx},{y_trans})\\fs{tr_fs}\\fad(140,160)}}{translation}"
            )

        # Next line preview (dimmed below)
        if show_prev_next and idx + 1 < len(cues):
            next_raw = cues[idx + 1]["text"]
            next_text = _escape_ass_text(next_raw)
            if next_text:
                n_fs = _fit_font_size(next_raw, fs_side, max_text_w, min_scale=0.62)
                events.append(
                    f"Dialogue: 2,{t_start},{t_end},LyricDim,,0,0,0,,"
                    f"{{\\pos({cx},{y_next})\\fs{n_fs}\\fad(140,140)}}{next_text}"
                )

    return header + "\n".join(events) + "\n"


# ---------- Rendering Pipeline ----------


def _prepare_mixed_audio(
    job_dir: Path,
    stems: dict[str, str],
    audio_mode: str,
    guide_vocal_pct: float,
    key_shift: int,
    out_wav: Path,
    ffmpeg: str,
) -> float:
    """Create the exact stereo 48kHz audio track for video muxing; returns duration seconds."""
    inst_file = stems.get("instrumental")
    orig_file = stems.get("original")
    voc_file = stems.get("vocals")

    src_path: Path | None = None
    if audio_mode == "original" and orig_file:
        src_path = job_dir / orig_file
    elif audio_mode == "guide_mix" and inst_file and voc_file:
        inst_data, sr = sf.read(str(job_dir / inst_file), dtype="float32", always_2d=True)
        voc_data, vsr = sf.read(str(job_dir / voc_file), dtype="float32", always_2d=True)
        if vsr != sr:
            from scipy import signal

            g = int(np.gcd(vsr, sr))
            voc_data = np.stack(
                [
                    signal.resample_poly(voc_data[:, ch], sr // g, vsr // g).astype(np.float32)
                    for ch in range(min(2, voc_data.shape[1]))
                ],
                axis=1,
            )
        if inst_data.shape[1] == 1:
            inst_data = np.repeat(inst_data, 2, axis=1)
        if voc_data.shape[1] == 1:
            voc_data = np.repeat(voc_data, 2, axis=1)
        min_len = min(inst_data.shape[0], voc_data.shape[0])
        gain = max(0.0, min(1.0, float(guide_vocal_pct) / 100.0))
        mixed = inst_data[:min_len, :2] + voc_data[:min_len, :2] * gain
        peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
        if peak > 0.96:
            mixed = mixed * (0.96 / peak)
        tmp_mix = out_wav.with_suffix(".premix.wav")
        sf.write(str(tmp_mix), np.clip(mixed, -1.0, 1.0), sr, subtype="PCM_16")
        src_path = tmp_mix
    elif inst_file:
        src_path = job_dir / inst_file
    elif orig_file:
        src_path = job_dir / orig_file

    if src_path is None or not src_path.is_file():
        raise RuntimeError("No usable audio stem found for this track.")

    af_parts = ["aresample=48000"]
    if key_shift != 0:
        ratio = 2.0 ** (float(key_shift) / 12.0)
        af_parts.insert(0, f"rubberband=pitch={ratio:.6f}")

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src_path),
        "-ac",
        "2",
        "-ar",
        "48000",
        "-af",
        ",".join(af_parts),
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if src_path.name.endswith(".premix.wav"):
        src_path.unlink(missing_ok=True)
    if proc.returncode != 0 or not out_wav.is_file():
        # Retry without rubberband if key shift filter errored
        if key_shift != 0:
            return _prepare_mixed_audio(job_dir, stems, audio_mode, guide_vocal_pct, 0, out_wav, ffmpeg)
        raise RuntimeError(f"Audio preparation failed: {proc.stderr[-300:]}")

    info = sf.info(str(out_wav))
    return float(info.duration)


def _run_ffmpeg_render(
    ffmpeg: str,
    work_dir: Path,
    bg_path: Path,
    bg_is_video: bool,
    audio_wav: Path,
    ass_name: str,
    out_mp4: Path,
    width: int,
    height: int,
    fps: int,
    duration_sec: float,
    theme: dict[str, Any],
    visualizer: str,
    bg_blur: int,
    bg_dim: float,
    encoder: str,
    progress_cb=None,
) -> tuple[bool, str]:
    is_portrait = height > width
    vis_w = int(width * (0.78 if not is_portrait else 0.86))
    vis_h = int(height * (0.085 if not is_portrait else 0.07))
    vis_x = (width - vis_w) // 2
    vis_y = int(height * (0.89 if not is_portrait else 0.87))

    # Build background filter chain
    bg_chain = [
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        f"fps={fps}",
        "setsar=1",
    ]
    if bg_blur > 0:
        bg_chain.append(f"gblur=sigma={max(1, min(60, int(bg_blur)))}")
    if bg_dim > 0:
        bright = -max(0.0, min(0.75, float(bg_dim)))
        bg_chain.append(f"eq=brightness={bright:.2f}:saturation=1.08")
    bg_chain.append("vignette=angle=PI/5")

    filter_parts: list[str] = [f"[0:v]{','.join(bg_chain)}[bg]"]
    vis_color = "0x" + theme["vis_color"].lstrip("#")
    vis_alt = "0x" + theme["accent_alt"].lstrip("#")

    if visualizer == "wave":
        filter_parts.append(
            f"[1:a]showwaves=s={vis_w}x{vis_h}:mode=cline:draw=full:rate={fps}:scale=sqrt:"
            f"colors={vis_color}|{vis_alt},colorkey=0x000000:0.06:0.12,format=yuva420p,"
            f"colorchannelmixer=aa=0.78[vis]"
        )
        filter_parts.append(f"[bg][vis]overlay={vis_x}:{vis_y}:shortest=1[comp]")
        filter_parts.append(f"[comp]ass={ass_name},format=yuv420p[outv]")
    elif visualizer == "bars":
        filter_parts.append(
            f"[1:a]showfreqs=s={vis_w}x{vis_h}:mode=bar:ascale=cbrt:fscale=log:averaging=0.6:"
            f"colors={vis_color}|{vis_alt},colorkey=0x000000:0.08:0.14,format=yuva420p[vis]"
        )
        filter_parts.append(f"[bg][vis]overlay={vis_x}:{vis_y}:shortest=1[comp]")
        filter_parts.append(f"[comp]ass={ass_name},format=yuv420p[outv]")
    elif visualizer == "spectrum":
        filter_parts.append(
            f"[1:a]showspectrum=s={vis_w}x{vis_h}:mode=combined:color=intensity:scale=cbrt:slide=scroll,"
            f"format=yuva420p,colorchannelmixer=aa=0.58[vis]"
        )
        filter_parts.append(f"[bg][vis]overlay={vis_x}:{vis_y}:shortest=1[comp]")
        filter_parts.append(f"[comp]ass={ass_name},format=yuv420p[outv]")
    else:
        filter_parts.append(f"[bg]ass={ass_name},format=yuv420p[outv]")

    cmd = [ffmpeg, "-y", "-hide_banner", "-progress", "pipe:1", "-nostats"]
    if bg_is_video:
        cmd.extend(["-stream_loop", "-1", "-i", str(bg_path)])
    else:
        cmd.extend(["-loop", "1", "-framerate", str(fps), "-i", str(bg_path)])

    cmd.extend(["-i", str(audio_wav)])
    cmd.extend(["-filter_complex", ";".join(filter_parts)])
    cmd.extend(["-map", "[outv]", "-map", "1:a"])

    if encoder == "h264_nvenc":
        cmd.extend(
            [
                "-c:v",
                "h264_nvenc",
                "-preset",
                "p4",
                "-rc",
                "vbr",
                "-cq",
                "25",
                "-b:v",
                "2.5M",
                "-maxrate",
                "4.5M",
                "-bufsize",
                "6M",
            ]
        )
    else:
        cmd.extend(["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-maxrate", "4.5M", "-bufsize", "6M"])

    cmd.extend(
        [
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-b:a",
            "256k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            "-t",
            f"{duration_sec:.3f}",
            str(out_mp4),
        ]
    )

    stderr_log = work_dir / "ffmpeg_stderr.log"
    with stderr_log.open("w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            stdout=subprocess.PIPE,
            stderr=err_fh,
            text=True,
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        total_us = max(1.0, duration_sec * 1_000_000.0)
        assert proc.stdout is not None
        for line in proc.stdout:
            m = _TIME_US_RE.search(line)
            if m and progress_cb:
                us = float(m.group(1))
                pct = 18 + int(min(1.0, us / total_us) * 76)
                progress_cb(pct, f"Rendering video ({encoder})… {int(min(100, (us / total_us) * 100))}%")

        proc.wait()

    stderr_text = stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""
    if proc.returncode != 0 or not out_mp4.is_file():
        return False, stderr_text[-600:]
    return True, ""


def start_video_job(
    job_id: str,
    title: str,
    artist: str = "",
    channel_name: str = "",
    lrc_text: str = "",
    romaji_text: str = "",
    translation_text: str = "",
    lrc_offset: float = 0.0,
    audio_mode: str = "instrumental",
    guide_vocal_pct: float = 15.0,
    key_shift: int = 0,
    format_id: str = "youtube_1080p",
    fps: int = 30,
    theme_id: str = "midnight_neon",
    font_name: str = "Meiryo",
    karaoke_style: str = "sweep",
    visualizer: str = "wave",
    lyric_scale: float = 1.0,
    show_romaji: bool = True,
    show_prev_next: bool = True,
    show_title_card: bool = True,
    show_countdown: bool = True,
    show_pitch_guide: bool = True,
    bg_upload_path: Path | None = None,
    bg_is_video: bool = False,
    bg_blur: int = 0,
    bg_dim: float = 0.25,
) -> dict[str, Any]:
    source_job = get_job(job_id)
    if not source_job or source_job.get("status") != "completed":
        raise ValueError("Select a completed track from the Processed Library.")

    caps = detect_video_capabilities()
    if not caps["ffmpeg_available"] or not caps["ass_available"]:
        raise RuntimeError("FFmpeg with libass subtitle support is required to render lyrics videos.")

    if format_id not in VIDEO_FORMATS:
        format_id = "youtube_1080p"
    if theme_id not in VIDEO_THEMES:
        theme_id = "midnight_neon"
    if audio_mode not in {"instrumental", "original", "guide_mix"}:
        audio_mode = "instrumental"
    if karaoke_style not in {"sweep", "highlight"}:
        karaoke_style = "sweep"
    if visualizer not in {"none", "wave", "bars", "spectrum"}:
        visualizer = "wave"
    fps = 60 if int(fps) >= 60 else 30
    key_shift = max(-6, min(6, int(key_shift)))

    video_id = uuid.uuid4().hex[:12]
    vdir = VIDEOS_DIR / video_id
    vdir.mkdir(parents=True, exist_ok=True)

    saved_bg: Path | None = None
    if bg_upload_path and bg_upload_path.is_file():
        saved_bg = vdir / f"bg_custom{bg_upload_path.suffix.lower()}"
        shutil.move(str(bg_upload_path), str(saved_bg))

    fmt = VIDEO_FORMATS[format_id]
    record: dict[str, Any] = {
        "id": video_id,
        "source_job_id": job_id,
        "title": (title or source_job.get("title") or "Untitled").strip()[:120],
        "artist": (artist or "").strip()[:120],
        "channel_name": (channel_name or "").strip()[:60],
        "safe_name": _safe_filename(title or source_job.get("title") or "lyrics_video"),
        "format_id": format_id,
        "width": fmt["width"],
        "height": fmt["height"],
        "fps": fps,
        "theme_id": theme_id,
        "audio_mode": audio_mode,
        "guide_vocal_pct": float(guide_vocal_pct),
        "key_shift": key_shift,
        "font_name": _sanitize_font_name(font_name),
        "karaoke_style": karaoke_style,
        "visualizer": visualizer,
        "lyric_scale": max(0.7, min(1.5, float(lyric_scale or 1.0))),
        "show_romaji": bool(show_romaji),
        "show_prev_next": bool(show_prev_next),
        "show_title_card": bool(show_title_card),
        "show_countdown": bool(show_countdown),
        "show_pitch_guide": bool(show_pitch_guide),
        "bg_custom": str(saved_bg) if saved_bg else None,
        "bg_is_video": bool(bg_is_video and saved_bg),
        "bg_blur": max(0, min(60, int(bg_blur))),
        "bg_dim": max(0.0, min(0.75, float(bg_dim))),
        "lrc_text": lrc_text,
        "romaji_text": romaji_text,
        "translation_text": translation_text,
        "lrc_offset": float(lrc_offset),
        "encoder": caps["encoder"],
        "status": "queued",
        "progress": 0,
        "message": "Queued for rendering…",
        "error": None,
        "duration_sec": None,
        "file_size_bytes": None,
        "files": {},
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }

    with _VIDEO_LOCK:
        _VIDEO_JOBS[video_id] = record
    _save_video_index()

    _RENDER_EXECUTOR.submit(_execute_video_job, video_id)
    return _public_video_record(record)


def _execute_video_job(video_id: str) -> None:
    started = time.perf_counter()
    rec = get_video_job(video_id)
    if not rec:
        return

    def progress_cb(pct: int, msg: str) -> None:
        _update_video_job(video_id, progress=pct, message=msg)

    vdir = VIDEOS_DIR / video_id
    ffmpeg = get_ffmpeg_binary()
    if not ffmpeg:
        _update_video_job(video_id, status="failed", error="FFmpeg binary not found.")
        return

    try:
        _update_video_job(video_id, status="rendering", progress=4, message="Preparing audio mix…")
        source_job = get_job(rec["source_job_id"])
        if not source_job:
            raise RuntimeError("Source track no longer exists.")
        job_dir = (JOBS_DIR / rec["source_job_id"]).resolve()
        stems = source_job.get("stems") or {}

        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp)
            audio_wav = work_dir / "audio_mix.wav"
            duration_sec = _prepare_mixed_audio(
                job_dir=job_dir,
                stems=stems,
                audio_mode=rec["audio_mode"],
                guide_vocal_pct=rec["guide_vocal_pct"],
                key_shift=rec["key_shift"],
                out_wav=audio_wav,
                ffmpeg=ffmpeg,
            )
            _update_video_job(video_id, duration_sec=round(duration_sec, 2))

            # Lyrics: prefer submitted text, else saved lyrics.lrc
            lrc_text = (rec.get("lrc_text") or "").strip()
            if not lrc_text:
                lrc_path = job_dir / "lyrics.lrc"
                if lrc_path.is_file():
                    lrc_text = lrc_path.read_text(encoding="utf-8", errors="ignore")

            progress_cb(9, "Building karaoke lyrics, Romaji & translation…")
            cues = parse_lrc(
                lrc_text,
                offset_sec=rec.get("lrc_offset", 0.0),
                duration_sec=duration_sec,
                include_romaji=rec["show_romaji"],
                romaji_text=rec.get("romaji_text") or "",
                translation_text=rec.get("translation_text") or "",
            )
            has_translation = any((c.get("translation") or "").strip() for c in cues)

            pitch_bars: list[list[float]] = []
            if rec["show_pitch_guide"]:
                progress_cb(12, "Extracting vocal pitch guide bars…")
                pitch_bars = extract_pitch_bars_for_job(job_dir)

            theme = VIDEO_THEMES.get(rec["theme_id"], VIDEO_THEMES["midnight_neon"])
            width = int(rec["width"])
            height = int(rec["height"])

            ass_text = build_ass_subtitles(
                cues=cues,
                width=width,
                height=height,
                theme=theme,
                duration_sec=duration_sec,
                title=rec["title"],
                artist=rec["artist"],
                channel_name=rec.get("channel_name") or "",
                font_name=rec["font_name"],
                karaoke_style=rec["karaoke_style"],
                show_romaji=rec["show_romaji"],
                show_prev_next=rec["show_prev_next"],
                show_title_card=rec["show_title_card"],
                show_countdown=rec["show_countdown"],
                show_pitch_guide=rec["show_pitch_guide"] and bool(pitch_bars),
                pitch_bars=pitch_bars,
                has_visualizer=(rec["visualizer"] != "none"),
                key_shift=rec["key_shift"],
                lyric_scale=float(rec.get("lyric_scale", 1.0)),
            )
            ass_work = work_dir / "lyrics.ass"
            ass_work.write_text(ass_text, encoding="utf-8-sig")

            # Save copy of .ass, .srt, and YouTube upload metadata alongside video
            ass_out = vdir / "lyrics.ass"
            ass_out.write_text(ass_text, encoding="utf-8-sig")
            srt_out = vdir / "captions.srt"
            srt_out.write_text(
                build_srt(cues, include_romaji=rec["show_romaji"], include_translation=True),
                encoding="utf-8",
            )
            yt_meta = build_youtube_metadata(
                title=rec["title"],
                artist=rec["artist"],
                audio_mode=rec["audio_mode"],
                key_shift=rec["key_shift"],
                show_romaji=rec["show_romaji"],
                show_pitch_guide=bool(rec["show_pitch_guide"] and pitch_bars),
                has_translation=has_translation,
                channel_name=rec.get("channel_name") or "",
                is_shorts=(height > width),
            )
            meta_out = vdir / "youtube_meta.txt"
            meta_out.write_text(yt_meta["text"], encoding="utf-8")

            # Background image/video
            custom_bg = Path(rec["bg_custom"]) if rec.get("bg_custom") else None
            if custom_bg and custom_bg.is_file():
                bg_path = custom_bg
                bg_is_video = bool(rec["bg_is_video"])
                bg_blur = int(rec["bg_blur"])
                bg_dim = float(rec["bg_dim"])
            else:
                progress_cb(15, "Generating studio background…")
                bg_path = work_dir / "bg_gradient.png"
                generate_gradient_png(width, height, theme, bg_path)
                bg_is_video = False
                bg_blur = 0
                bg_dim = 0.0

            out_mp4 = vdir / "video.mp4"
            caps = detect_video_capabilities()
            encoder = "h264_nvenc" if caps["nvenc_available"] else "libx264"
            _update_video_job(video_id, encoder=encoder)

            ok, err_msg = _run_ffmpeg_render(
                ffmpeg=ffmpeg,
                work_dir=work_dir,
                bg_path=bg_path,
                bg_is_video=bg_is_video,
                audio_wav=audio_wav,
                ass_name="lyrics.ass",
                out_mp4=out_mp4,
                width=width,
                height=height,
                fps=int(rec["fps"]),
                duration_sec=duration_sec,
                theme=theme,
                visualizer=rec["visualizer"],
                bg_blur=bg_blur,
                bg_dim=bg_dim,
                encoder=encoder,
                progress_cb=progress_cb,
            )

            # Fallback gracefully to libx264 if NVENC fails mid-flight
            if not ok and encoder == "h264_nvenc":
                progress_cb(18, "NVENC unavailable, retrying with libx264 CPU…")
                encoder = "libx264"
                _update_video_job(video_id, encoder=encoder)
                ok, err_msg = _run_ffmpeg_render(
                    ffmpeg=ffmpeg,
                    work_dir=work_dir,
                    bg_path=bg_path,
                    bg_is_video=bg_is_video,
                    audio_wav=audio_wav,
                    ass_name="lyrics.ass",
                    out_mp4=out_mp4,
                    width=width,
                    height=height,
                    fps=int(rec["fps"]),
                    duration_sec=duration_sec,
                    theme=theme,
                    visualizer=rec["visualizer"],
                    bg_blur=bg_blur,
                    bg_dim=bg_dim,
                    encoder=encoder,
                    progress_cb=progress_cb,
                )

            if not ok:
                raise RuntimeError(f"FFmpeg render failed: {err_msg}")

            # Extract crisp YouTube thumbnail frame at first active lyric (or 15% in)
            thumb_time = cues[0]["start"] + 1.0 if cues else min(duration_sec * 0.15, 10.0)
            thumb_time = max(0.2, min(max(0.2, duration_sec - 0.5), thumb_time))
            thumb_out = vdir / "thumbnail.jpg"
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{thumb_time:.2f}",
                    "-i",
                    str(out_mp4),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(thumb_out),
                ],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            files = {
                "mp4": out_mp4.name,
                "srt": srt_out.name,
                "ass": ass_out.name,
                "metadata": meta_out.name,
            }
            if thumb_out.is_file():
                files["thumbnail"] = thumb_out.name

            elapsed = round(time.perf_counter() - started, 1)
            size_bytes = out_mp4.stat().st_size if out_mp4.is_file() else 0
            _update_video_job(
                video_id,
                status="completed",
                progress=100,
                message=f"Rendered in {elapsed}s ({encoder})",
                elapsed_sec=elapsed,
                file_size_bytes=size_bytes,
                cue_count=len(cues),
                pitch_bar_count=len(pitch_bars),
                youtube_meta=yt_meta,
                files=files,
            )
            notify_desktop(
                "YouTube MP4 Ready — PROJECT RUKA",
                f"{rec['title']} rendered in {elapsed}s ({rec['width']}×{rec['height']}).",
            )
    except Exception as exc:
        _update_video_job(
            video_id,
            status="failed",
            message="Render failed",
            error=str(exc),
        )
        notify_desktop(
            "Video Render Failed — PROJECT RUKA",
            f"{rec['title']}: {str(exc)[:120]}",
        )
