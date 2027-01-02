"""CLI batch renderer for YouTube-ready karaoke & lyrics videos in PROJECT RUKA.

Examples:
  python tools/make_lyrics_video.py --job 01d1d1055cb7 --theme midnight_neon --out my_karaoke.mp4
  python tools/make_lyrics_video.py --job 01d1d1055cb7 --format shorts_1080x1920 --bg cover.jpg --channel @MyChannel
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import VIDEOS_DIR  # noqa: E402
from app.video_service import (  # noqa: E402
    VIDEO_FORMATS,
    VIDEO_THEMES,
    detect_video_capabilities,
    get_job_preview_data,
    get_video_job,
    start_video_job,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Render a YouTube-ready karaoke/lyrics MP4 from a PROJECT RUKA job.")
    parser.add_argument("--job", required=True, help="Completed job ID from storage/jobs/")
    parser.add_argument("--title", default="", help="Override song title")
    parser.add_argument("--artist", default="", help="Override artist name")
    parser.add_argument("--channel", default="", help="Optional channel watermark (e.g. @MyChannel)")
    parser.add_argument("--lrc", default="", help="Optional path to .lrc file (defaults to job's saved lyrics.lrc)")
    parser.add_argument("--romaji", default="", help="Optional path to custom Romaji override .lrc/.txt file")
    parser.add_argument("--translation", default="", help="Optional path to translation .lrc/.txt file")
    parser.add_argument("--lyric-scale", type=float, default=1.0, help="Lyrics font scale (0.75..1.30, default 1.0)")
    parser.add_argument("--offset", type=float, default=None, help="Override lyrics offset in seconds")
    parser.add_argument("--audio", choices=["instrumental", "original", "guide_mix"], default="instrumental")
    parser.add_argument("--guide-vocal-pct", type=float, default=15.0)
    parser.add_argument("--key-shift", type=int, default=0, help="Semitones (-6..+6)")
    parser.add_argument("--format", dest="format_id", choices=sorted(VIDEO_FORMATS.keys()), default="youtube_1080p")
    parser.add_argument("--fps", type=int, choices=[30, 60], default=30)
    parser.add_argument("--theme", choices=sorted(VIDEO_THEMES.keys()), default="midnight_neon")
    parser.add_argument("--font", default="Meiryo")
    parser.add_argument("--style", choices=["sweep", "highlight"], default="sweep")
    parser.add_argument("--visualizer", choices=["wave", "bars", "spectrum", "none"], default="wave")
    parser.add_argument("--bg", default="", help="Optional background image or looping video path")
    parser.add_argument("--bg-blur", type=int, default=12)
    parser.add_argument("--bg-dim", type=float, default=0.30)
    parser.add_argument("--no-romaji", action="store_true")
    parser.add_argument("--no-pitch-guide", action="store_true")
    parser.add_argument("--no-prev-next", action="store_true")
    parser.add_argument("--no-title-card", action="store_true")
    parser.add_argument("--no-countdown", action="store_true")
    parser.add_argument("--out", default="", help="Optional destination path to copy rendered MP4")
    args = parser.parse_args()

    caps = detect_video_capabilities()
    if not caps["ffmpeg_available"] or not caps["ass_available"]:
        print("Error: FFmpeg with libass support is required.", file=sys.stderr)
        return 1

    info = get_job_preview_data(args.job)
    lrc_text = Path(args.lrc).read_text(encoding="utf-8", errors="ignore") if args.lrc else info["lrc"]
    romaji_text = Path(args.romaji).read_text(encoding="utf-8", errors="ignore") if args.romaji else ""
    translation_text = (
        Path(args.translation).read_text(encoding="utf-8", errors="ignore") if args.translation else ""
    )
    offset = info["lrc_offset"] if args.offset is None else args.offset

    bg_upload_path: Path | None = None
    bg_is_video = False
    if args.bg:
        src = Path(args.bg).expanduser().resolve()
        if not src.is_file():
            print(f"Error: background file not found: {src}", file=sys.stderr)
            return 1
        bg_upload_path = VIDEOS_DIR / f"_cli_bg{src.suffix.lower()}"
        shutil.copy2(src, bg_upload_path)
        bg_is_video = src.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}

    job = start_video_job(
        job_id=args.job,
        title=args.title or info["title"],
        artist=args.artist or info["artist"],
        channel_name=args.channel,
        lrc_text=lrc_text,
        romaji_text=romaji_text,
        translation_text=translation_text,
        lrc_offset=offset,
        audio_mode=args.audio,
        guide_vocal_pct=args.guide_vocal_pct,
        key_shift=args.key_shift,
        format_id=args.format_id,
        fps=args.fps,
        theme_id=args.theme,
        font_name=args.font,
        karaoke_style=args.style,
        visualizer=args.visualizer,
        lyric_scale=args.lyric_scale,
        show_romaji=not args.no_romaji,
        show_prev_next=not args.no_prev_next,
        show_title_card=not args.no_title_card,
        show_countdown=not args.no_countdown,
        show_pitch_guide=(not args.no_pitch_guide) and bool(info["has_pitch_guide"]),
        bg_upload_path=bg_upload_path,
        bg_is_video=bg_is_video,
        bg_blur=args.bg_blur,
        bg_dim=args.bg_dim,
    )

    vid = job["id"]
    last_msg = ""
    while True:
        cur = get_video_job(vid)
        if not cur:
            print("Error: job vanished.", file=sys.stderr)
            return 1
        msg = f"[{cur.get('progress', 0):3d}%] {cur.get('message', '')}"
        if msg != last_msg:
            print(msg, flush=True)
            last_msg = msg
        if cur["status"] == "completed":
            vdir = VIDEOS_DIR / vid
            mp4 = vdir / cur["files"]["mp4"]
            print(f"\nDone! Output directory: {vdir}")
            print(f"  MP4:  {mp4}")
            if cur["files"].get("srt"):
                print(f"  SRT:  {vdir / cur['files']['srt']}")
            if cur["files"].get("thumbnail"):
                print(f"  Thumb:{vdir / cur['files']['thumbnail']}")
            if cur["files"].get("metadata"):
                print(f"  Meta: {vdir / cur['files']['metadata']}")
            if args.out:
                dst = Path(args.out).expanduser().resolve()
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mp4, dst)
                print(f"  Copied MP4 -> {dst}")
            return 0
        if cur["status"] == "failed":
            print(f"Render failed: {cur.get('error')}", file=sys.stderr)
            return 1
        time.sleep(0.6)


if __name__ == "__main__":
    raise SystemExit(main())
