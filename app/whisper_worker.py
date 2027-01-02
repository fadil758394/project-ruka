"""One transcription per process. Only the parent may update saved lyrics."""
import contextlib
import json
from pathlib import Path
import sys


def transcribe(audio_path, language, model_size, device, threads, lightweight):
    if device == "cuda":
        import torch  # Load the CUDA DLLs supplied by the Windows PyTorch wheel.

    from faster_whisper import WhisperModel
    from .lyrics_service import _load_mono_16k, format_lrc_timestamp

    audio = _load_mono_16k(Path(audio_path))
    model = WhisperModel(model_size, device=device, cpu_threads=threads,
                         compute_type="float16" if device == "cuda" else "int8")
    segments, info = model.transcribe(
        audio,
        language=language,
        vad_filter=True,
        beam_size=1 if lightweight else 5,
        condition_on_previous_text=False,
    )
    lines = []
    for segment in segments:
        text = (segment.text or "").strip()
        if text:
            lines.append(f"{format_lrc_timestamp(segment.start)} {text}")
    return {
        "lrc": "\n".join(lines),
        "lines": len(lines),
        "language": getattr(info, "language", None) or language or "auto",
        "model": model_size,
        "device": device,
        "source": "whisper",
    }


def main():
    if sys.platform == "win32":
        import ctypes
        # Do not wait for a Windows crash-report dialog on a native fault.
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = transcribe(**json.loads(sys.stdin.buffer.read()))
    except Exception as exc:
        # Never send file paths, model URLs or transcription text as diagnostics.
        detail = str(exc).lower()
        gpu = any(word in detail for word in ("cuda", "cudnn", "cublas", "gpu"))
        result = {"error": "gpu" if gpu else "transcription", "kind": type(exc).__name__}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=True).encode("ascii"))


if __name__ == "__main__":
    main()
