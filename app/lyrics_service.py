from __future__ import annotations

from .ai_profile import adaptive, profile

import importlib.util
import json
import subprocess
import sys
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


class WorkerStopped(RuntimeError):
    """The child exited before returning a usable transcription."""


def _worker_command():
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [str(python), "-EsB", "-m", "app.whisper_worker"]


def _run_worker(request):
    try:
        child = subprocess.run(
            _worker_command(), cwd=Path(__file__).resolve().parent.parent,
            input=json.dumps(request).encode("utf-8"), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=3600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Whisper timed out. Try a shorter track or load a timed .LRC file.") from exc
    except OSError as exc:
        raise RuntimeError("Could not start Whisper. Run Project Ruka AI Setup and restart Ruka.") from exc
    if child.returncode:
        code = f"0x{child.returncode & 0xffffffff:08X}"
        print(f"Whisper worker stopped ({code}, {request['device']}, {request['model_size']})", flush=True)
        raise WorkerStopped(f"Whisper stopped ({code}). Saved lyrics are unchanged. Try AI Setup or load an .LRC file.")
    try:
        result = json.loads(child.stdout)
    except (ValueError, UnicodeError):
        result = None
    if isinstance(result, dict) and result.get("error"):
        if result["error"] == "gpu" and request["device"] == "cuda":
            raise WorkerStopped("Whisper GPU processing failed.")
        print("Whisper worker error:", result.get("kind"), flush=True)
        raise RuntimeError("Whisper could not transcribe this track. Check the model download or load an .LRC file.")
    if not isinstance(result, dict) or not isinstance(result.get("lrc"), str) or result.get("source") != "whisper":
        raise WorkerStopped("Whisper returned no usable result. Saved lyrics are unchanged.")
    return result


@adaptive
def generate_whisper_lrc(
    audio_path: Path,
    language: str | None = None,
    model_size: str = "small",
) -> dict[str, Any]:
    """Serialize with other AI tasks, keeping native inference outside the studio."""
    if not detect_whisper_available():
        raise RuntimeError(
            "Whisper is unavailable. Open Project Ruka AI Setup from Windows Start, then restart Ruka. You can also load a timed .LRC file."
        )
    settings = profile()
    if model_size == "auto":
        model_size = settings["whisper_model"]
    if model_size not in {"tiny", "base", "small", "medium", "large-v3"}:
        model_size = "small"
    light = settings["device"] == "cpu" and model_size == "tiny"
    request = dict(audio_path=str(audio_path.resolve()), language=(language or "").strip().lower() or None,
                   device=settings["device"], model_size=model_size, lightweight=light,
                   threads=min(2, settings["threads"]) if light else settings["threads"])
    try:
        return _run_worker(request)
    except WorkerStopped:
        if light:
            raise
        print("Whisper retrying once in a new CPU worker with the tiny model.", flush=True)
    request.update(device="cpu", model_size="tiny", threads=min(2, settings["threads"]), lightweight=True)
    return _run_worker(request)


_KANA_DIGRAPHS = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo",
    "てぃ": "ti", "でぃ": "di", "ヴぁ": "va", "ヴぃ": "vi", "ヴぇ": "ve", "ヴぉ": "vo",
}

_KANA_SINGLES = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "を": "o", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ヴ": "vu",
}


def _katakana_to_hiragana(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _kana_to_romaji(text: str) -> str:
    hira = _katakana_to_hiragana(text)
    out: list[str] = []
    i = 0
    n = len(hira)
    while i < n:
        ch = hira[i]
        if ch == "っ" and i + 1 < n:
            nxt = _KANA_DIGRAPHS.get(hira[i + 1 : i + 3]) or _KANA_SINGLES.get(hira[i + 1], "")
            if nxt and nxt[0].isalpha():
                out.append(nxt[0])
            i += 1
            continue
        if ch == "ー":
            if out and out[-1] and out[-1][-1] in "aeiou":
                out.append(out[-1][-1])
            i += 1
            continue
        pair = hira[i : i + 2]
        if pair in _KANA_DIGRAPHS:
            out.append(_KANA_DIGRAPHS[pair])
            i += 2
            continue
        if ch in _KANA_SINGLES:
            out.append(_KANA_SINGLES[ch])
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_KAKASI_INSTANCE = None
_CUTLET_INSTANCE = None
_CUTLET_TRIED = False


def _get_cutlet():
    """Return a Cutlet (MeCab + UniDic) Hepburn romanizer, shimming mojimoji via jaconv if needed."""
    global _CUTLET_INSTANCE, _CUTLET_TRIED
    if _CUTLET_TRIED:
        return _CUTLET_INSTANCE
    _CUTLET_TRIED = True
    if importlib.util.find_spec("cutlet") is None or importlib.util.find_spec("fugashi") is None:
        return None
    try:
        import sys
        import types

        if "mojimoji" not in sys.modules and importlib.util.find_spec("mojimoji") is None:
            if importlib.util.find_spec("jaconv") is not None:
                import jaconv  # type: ignore

                mm = types.ModuleType("mojimoji")
                mm.zen_to_han = lambda text, kana=True, digit=True, ascii=True: jaconv.z2h(
                    text, kana=kana, digit=digit, ascii=ascii
                )
                mm.han_to_zen = lambda text, kana=True, digit=True, ascii=True: jaconv.h2z(
                    text, kana=kana, digit=digit, ascii=ascii
                )
                sys.modules["mojimoji"] = mm

        import cutlet  # type: ignore

        inst = cutlet.Cutlet()
        inst.use_foreign_spelling = False
        _CUTLET_INSTANCE = inst
    except Exception:
        _CUTLET_INSTANCE = None
    return _CUTLET_INSTANCE


def _get_kakasi():
    global _KAKASI_INSTANCE
    if _KAKASI_INSTANCE is None and importlib.util.find_spec("pykakasi") is not None:
        import pykakasi  # type: ignore

        _KAKASI_INSTANCE = pykakasi.kakasi()
    return _KAKASI_INSTANCE


def _polish_romaji(text: str) -> str:
    import re

    out = " ".join((text or "").split())
    # Smooth a few very common MeCab splits in Japanese song lyrics
    for pat, repl in (
        (r"\bitsu mo\b", "itsumo"),
        (r"\bdake do\b", "dakedo"),
        (r"\byurete ita\b", "yureteita"),
        (r"\bmatte ita\b", "matteita"),
        (r"\bnaite ita\b", "naiteita"),
        (r"\bmite ita\b", "miteita"),
        (r"\bwaratte ita\b", "waratteita"),
        (r"\baruite iru\b", "aruiteiru"),
        (r"\bnaite iru\b", "naiteiru"),
        (r"\bshite iru\b", "shiteiru"),
        (r"\bde iru\b", "deiru"),
        (r"\bwo\b", "o"),
    ):
        # Keep 'wo' as natural 'o'? Wait — karaoke singers often prefer 'wo' for clarity!
        # Skip replacing wo->o so singers clearly distinguish を vs お.
        if pat == r"\bwo\b":
            continue
        out = re.sub(pat, repl, out)
    return out


def romanize_japanese_line(text: str) -> str:
    """Convert Japanese text (Kanji/Kana) into accurate, song-friendly Hepburn Romaji."""
    clean = (text or "").strip()
    if not clean:
        return ""
    katsu = _get_cutlet()
    if katsu is not None:
        try:
            rom = katsu.romaji(clean, capitalize=False)
            return _polish_romaji(rom)
        except Exception:
            pass
    kks = _get_kakasi()
    if kks is not None:
        parts = kks.convert(clean)
        joined = " ".join(
            (p.get("hepburn") or p.get("orig") or "").strip()
            for p in parts
            if (p.get("hepburn") or p.get("orig") or "").strip()
        )
        return _polish_romaji(joined)
    return _kana_to_romaji(clean)


def romanize_lrc_lines(lines: list[str]) -> dict[str, Any]:
    """Romanize a list of lyric lines, returning converted lines and engine name."""
    if _get_cutlet() is not None:
        engine = "cutlet"
    elif _get_kakasi() is not None:
        engine = "pykakasi"
    else:
        engine = "kana-fallback"
    return {
        "engine": engine,
        "lines": [romanize_japanese_line(line) for line in lines],
    }
