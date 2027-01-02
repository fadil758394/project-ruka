"""Prepare optional karaoke data from an owner's local job. No audio goes in the catalog."""
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from app.separator import get_ffmpeg_binary

TIMED = re.compile(r"^(?:\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\])+\s*\S")
SCRIPT = Path(__file__).with_name("pitch.cjs")
MAX_LRC = 150_000
MAX_BARS = 40_000


def _local(path):
    return path.is_file() and path.resolve() == path


def lyrics(folder):
    source = folder / "lyrics.lrc"
    if not _local(source):
        return {}
    lines = (line.strip() for line in source.read_text(encoding="utf-8-sig").splitlines())
    text = "\n".join(line for line in lines if TIMED.match(line))
    if not text:
        return {}
    if len(text) > MAX_LRC:
        raise ValueError("Timed lyrics too large")
    offset = folder / "lyrics.offset"
    seconds = float(offset.read_text(encoding="ascii")) if _local(offset) else 0
    return {"lrc": text, "lrc_offset": seconds if -3600 <= seconds <= 3600 else 0}


@lru_cache(maxsize=12)
def _extract(source, modified_ns, size):
    # Use the same detector as the studio. Cache by file revision, never by public title.
    node = shutil.which("node.exe") or shutil.which("node")
    if not node:
        raise RuntimeError("Owner pitch extraction needs Node.js")
    options = {"check": True, "capture_output": True, "timeout": 600,
               "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    with tempfile.TemporaryDirectory() as tmp:
        pcm = Path(tmp) / "mono.f32"
        subprocess.run([get_ffmpeg_binary(), "-nostdin", "-v", "error", "-i", str(source),
                        "-map", "0:a:0", "-ac", "1", "-ar", "12000", "-f", "f32le", str(pcm)], **options)
        result = subprocess.run([node, str(SCRIPT), str(pcm)], **options)
    bars = json.loads(result.stdout)
    if len(bars) > MAX_BARS:
        raise ValueError("Pitch guide too large")
    return bars


def prepare(folder, include_lyrics, include_guide):
    data = lyrics(folder) if include_lyrics else {}
    stem = folder / "vocals.wav"
    if include_guide and _local(stem):
        stat = stem.stat()
        bars = _extract(stem, stat.st_mtime_ns, stat.st_size)
        if bars:
            data["guide_v1"] = bars
    return data
