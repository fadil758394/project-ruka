from __future__ import annotations

import shutil
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import app.main as main_mod
import app.video_service as video_mod

client = TestClient(main_mod.app)


def test_hex_to_ass_color_conversion():
    assert video_mod.hex_to_ass("#38bdf8") == "&H00F8BD38"
    assert video_mod.hex_to_ass("#ff0000", alpha=128) == "&H800000FF"


def test_parse_lrc_romaji_and_translation():
    lrc = "[ti:Demo]\n[00:01.00] 君が好き\n[00:04.50] また明日\n"
    trans = "[00:01.00] I like you\n[00:04.50] See you tomorrow\n"
    cues = video_mod.parse_lrc(lrc, offset_sec=0.0, duration_sec=10.0, include_romaji=True, translation_text=trans)
    assert len(cues) == 2
    assert cues[0]["start"] == 1.0
    assert cues[0]["end"] == 4.5
    assert cues[0]["romaji"] != ""
    assert cues[0]["translation"] == "I like you"
    assert cues[1]["translation"] == "See you tomorrow"

    srt = video_mod.build_srt(cues, include_romaji=True, include_translation=True)
    assert "00:00:01,000 --> 00:00:04,500" in srt
    assert "I like you" in srt


def test_parse_lrc_plain_translation_line_matching():
    lrc = "[00:00.50] First line\n[00:03.00] Second line\n"
    trans = "Baris pertama\nBaris kedua\n"
    cues = video_mod.parse_lrc(lrc, include_romaji=False, translation_text=trans)
    assert cues[0]["translation"] == "Baris pertama"
    assert cues[1]["translation"] == "Baris kedua"


def test_build_ass_includes_pitch_guide_channel_and_translation():
    theme = video_mod.VIDEO_THEMES["midnight_neon"]
    cues = [
        {"start": 4.0, "end": 7.5, "text": "夜に駆ける", "romaji": "yoru ni kakeru", "translation": "Racing into the night"}
    ]
    bars = [[4100, 4600, 62], [4700, 5200, 65], [5300, 6100, 67]]
    ass = video_mod.build_ass_subtitles(
        cues=cues,
        width=1920,
        height=1080,
        theme=theme,
        duration_sec=12.0,
        title="Racing",
        artist="YOASOBI",
        channel_name="@MyKaraoke",
        karaoke_style="sweep",
        show_romaji=True,
        show_pitch_guide=True,
        pitch_bars=bars,
        key_shift=2,
        lyric_scale=1.0,
    )
    assert "ChannelMark" in ass and "@MyKaraoke" in ass
    assert "LyricTrans" in ass and "Racing into the night" in ass
    assert "PitchBar" in ass and "PitchActive" in ass
    assert "PitchLabel" in ass and "PitchSyllable" in ass
    assert "\\clip(" in ass and "\\move(" in ass
    assert "\\kf" in ass
    # Bigger default lyrics at 1080p
    assert "Style: LyricActive,Meiryo,124," in ass
    # Intro card shown cleanly because first lyric starts at 4.0s (>= 3.2s)
    assert "TitleMain,," in ass


def test_cutlet_romaji_override_and_early_lyric_no_title_collision():
    from app.lyrics_service import romanize_lrc_lines

    rom = romanize_lrc_lines(["君の笑顔はいつもよりも", "背中を触って"])
    assert rom["engine"] == "cutlet", rom
    assert "kimi" in rom["lines"][0] and "kun" not in rom["lines"][0], rom["lines"][0]
    assert "wa" in rom["lines"][0], rom["lines"][0]
    assert "sawatte" in rom["lines"][1], rom["lines"][1]

    # Explicit override replaces auto Romaji
    cues = video_mod.parse_lrc(
        "[00:00.11] 明日へ\n",
        include_romaji=True,
        romaji_text="[00:00.11] asu e\n",
    )
    assert cues[0]["romaji"] == "asu e"

    # Early vocal (< 3.2s) skips centered TitleMain so it NEVER collides with lyric #1
    ass = video_mod.build_ass_subtitles(
        cues=cues,
        width=1920,
        height=1080,
        theme=video_mod.VIDEO_THEMES["midnight_neon"],
        duration_sec=10.0,
        title="Early Start Song",
        artist="Artist",
        show_title_card=True,
    )
    assert "Dialogue: 4,0:00:00.20" not in ass
    assert "CornerBadge,," in ass


def test_unicode_content_disposition_header():
    hdr = main_mod._content_disposition_attachment("カフネ", "mp4")
    val = hdr["Content-Disposition"]
    # Header value MUST be latin-1 encodable (prevents Starlette 500 error!)
    val.encode("latin-1")
    assert "filename=" in val
    assert "filename*=UTF-8''" in val
    assert "%E3%82%AB%E3%83%95%E3%83%8D.mp4" in val


def test_karaoke_sweep_matches_local_ai_studio_duration():
    import re

    line = "少しだけ 少しだけ泣いてた"
    dur = video_mod._natural_sweep_duration(line, 6.43)
    assert abs(dur - 6.43) < 0.01, dur
    tagged = video_mod._build_karaoke_tags(line, dur)
    total_cs = sum(int(m) for m in re.findall(r"\\kf(\d+)", tagged))
    assert total_cs == 643, total_cs
    # Long instrumental gap caps cleanly at 10.0s (same as vocal-guide.js)
    assert video_mod._natural_sweep_duration(line, 12.0) == 10.0


def test_build_youtube_metadata():
    meta = video_mod.build_youtube_metadata(
        title="Idol",
        artist="YOASOBI",
        audio_mode="instrumental",
        key_shift=2,
        show_romaji=True,
        show_pitch_guide=True,
        has_translation=True,
        channel_name="@RukaKaraoke",
        is_shorts=False,
    )
    assert "Idol - YOASOBI" in meta["title"]
    assert "[Key +2]" in meta["title"]
    assert "Vocal Pitch Guide" in meta["description"]
    assert "Translation" in meta["description"]
    assert "TAGS:" in meta["text"]


def test_video_capabilities_and_vercel_guard(monkeypatch):
    r = client.get("/api/video/capabilities")
    assert r.status_code == 200
    body = r.json()
    assert body["ffmpeg_available"] is True
    assert body["ass_available"] is True
    assert body["enabled"] is True

    monkeypatch.setattr(main_mod, "IS_VERCEL", True)
    r_block = client.post("/api/video/render", data={"job_id": "abc"})
    assert r_block.status_code == 501


def test_end_to_end_video_render_mp4(tmp_path: Path, monkeypatch):
    # Redirect storage to tmp_path so tests never pollute real storage/videos
    jobs_dir = tmp_path / "jobs"
    videos_dir = tmp_path / "videos"
    job_id = "vidtest01"
    jdir = jobs_dir / job_id
    jdir.mkdir(parents=True, exist_ok=True)
    videos_dir.mkdir(parents=True, exist_ok=True)

    sr = 44100
    t = np.linspace(0.0, 2.0, sr * 2, endpoint=False, dtype=np.float32)
    tone = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
    stereo = np.stack([tone, tone], axis=1)
    sf.write(str(jdir / "instrumental.wav"), stereo, sr, subtype="PCM_16")
    sf.write(str(jdir / "vocals.wav"), stereo * 0.5, sr, subtype="PCM_16")
    (jdir / "lyrics.lrc").write_text("[00:00.20] テストの歌詞\n[00:01.10] Hello YouTube\n", encoding="utf-8")

    fake_job = {
        "id": job_id,
        "title": "Demo Song",
        "status": "completed",
        "duration_sec": 2.0,
        "stems": {"instrumental": "instrumental.wav", "vocals": "vocals.wav"},
    }
    monkeypatch.setattr(video_mod, "JOBS_DIR", jobs_dir)
    monkeypatch.setattr(video_mod, "VIDEOS_DIR", videos_dir)
    monkeypatch.setattr(video_mod, "VIDEO_INDEX_FILE", tmp_path / "video_jobs.json")
    monkeypatch.setattr(video_mod, "get_job", lambda jid: fake_job if jid == job_id else None)
    monkeypatch.setattr(video_mod, "extract_pitch_bars_for_job", lambda _: [[200, 900, 62], [1000, 1700, 67]])

    rec = video_mod.start_video_job(
        job_id=job_id,
        title="Demo Song",
        artist="Test Artist",
        channel_name="@TestChannel",
        lrc_text="[00:00.20] テストの歌詞\n[00:01.10] Hello YouTube\n",
        translation_text="Test lyrics\nHello YouTube\n",
        format_id="youtube_720p",
        fps=30,
        theme_id="sakura_night",
        visualizer="wave",
        show_pitch_guide=True,
    )
    vid = rec["id"]

    cur = None
    for _ in range(120):
        cur = video_mod.get_video_job(vid)
        if cur and cur["status"] in {"completed", "failed"}:
            break
        time.sleep(0.25)

    assert cur is not None and cur["status"] == "completed", cur
    vdir = videos_dir / vid
    assert (vdir / "video.mp4").is_file() and (vdir / "video.mp4").stat().st_size > 10000
    assert (vdir / "captions.srt").is_file()
    assert (vdir / "lyrics.ass").is_file()
    assert (vdir / "youtube_meta.txt").is_file()
    assert (vdir / "thumbnail.jpg").is_file()
    video_mod.delete_video_job(vid)
    shutil.rmtree(vdir, ignore_errors=True)
