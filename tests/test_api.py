from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import app.main as main_mod
from app.separator import _SEPARATION_EXECUTOR, run_fast_dsp_separation

client = TestClient(main_mod.app)


def test_health_endpoint():
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert "ai" in body and "youtube" in body and "deployment" in body
    assert body["deployment"]["studio_upload_enabled"] is True


def test_single_worker_separation_executor():
    assert _SEPARATION_EXECUTOR._max_workers == 1


def test_playlist_crud_lifecycle():
    create_res = client.post("/api/playlists", json={"name": "J-Pop Test"})
    assert create_res.status_code == 200
    pid = create_res.json()["playlist"]["id"]

    rename_res = client.patch(f"/api/playlists/{pid}", json={"name": "Anisong Test"})
    assert rename_res.status_code == 200
    assert rename_res.json()["playlist"]["name"] == "Anisong Test"

    del_res = client.delete(f"/api/playlists/{pid}")
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True


def test_fast_dsp_separation_generates_stereo_stems(tmp_path: Path):
    sr = 44100
    t = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    center_vocal = 0.4 * np.sin(2.0 * np.pi * 440.0 * t)
    side_inst = 0.3 * np.sin(2.0 * np.pi * 880.0 * t)
    audio = np.stack([center_vocal + side_inst, center_vocal - side_inst], axis=1).astype(np.float32)

    stems = run_fast_dsp_separation(audio, sr, tmp_path, strength=0.9)
    assert set(stems.keys()) == {"instrumental", "vocals"}

    for fname in stems.values():
        out_path = tmp_path / fname
        assert out_path.exists()
        data, out_sr = sf.read(str(out_path), always_2d=True)
        assert out_sr == sr
        assert data.shape[1] == 2
        assert np.max(np.abs(data)) <= 1.0


def test_vercel_mode_blocks_upload_and_api_key_mutation(monkeypatch):
    monkeypatch.setattr(main_mod, "IS_VERCEL", True)

    sep_res = client.post(
        "/api/separate",
        files={"file": ("test.wav", b"RIFF0000WAVE", "audio/wav")},
    )
    assert sep_res.status_code == 501

    key_res = client.post("/api/youtube/settings", json={"api_key": "fake-key"})
    assert key_res.status_code == 403

    download_res = client.get("/api/youtube/download/abcdefghijk")
    assert download_res.status_code == 501
    assert "only on the local/persistent server" in download_res.json()["detail"]


def test_youtube_download_rejects_invalid_video_id():
    res = client.get("/api/youtube/download/not-a-video-id")
    assert res.status_code == 400
    assert "Invalid YouTube video ID" in res.json()["detail"]


def test_lrc_timestamp_formatting():
    from app.lyrics_service import format_lrc_timestamp

    assert format_lrc_timestamp(0) == "[00:00.00]"
    assert format_lrc_timestamp(65.432) == "[01:05.43]"


def test_lyrics_search_endpoint_uses_lrclib(monkeypatch):
    def _fake_search(q: str, duration_sec=None):
        return {
            "query": q,
            "matches": [{"trackName": "Idol", "artistName": "YOASOBI", "syncedLyrics": "[00:01.00] Muteki no egao"}],
            "best": {"trackName": "Idol", "artistName": "YOASOBI", "syncedLyrics": "[00:01.00] Muteki no egao"},
        }

    monkeypatch.setattr(main_mod, "search_lrclib", _fake_search)
    res = client.get("/api/lyrics/search?q=YOASOBI+Idol&duration=213")
    assert res.status_code == 200
    assert res.json()["best"]["trackName"] == "Idol"


def test_whisper_endpoint_blocked_on_vercel(monkeypatch):
    monkeypatch.setattr(main_mod, "IS_VERCEL", True)
    res = client.post("/api/jobs/fakejob/lyrics/whisper", json={"language": "ja"})
    assert res.status_code == 501


def test_firestore_doc_roundtrip():
    from app.cloud_service import _from_fs_doc, _to_fs_fields

    fields = _to_fs_fields({"title": "Yoru ni Kakeru", "duration_sec": 261.5, "lrc": "[00:01.00] Hi"})
    parsed = _from_fs_doc({"name": "projects/demo/databases/(default)/documents/ruka_tracks/abc123", "fields": fields})
    assert parsed["id"] == "abc123"
    assert parsed["title"] == "Yoru ni Kakeru"
    assert parsed["duration_sec"] == 261.5
    assert parsed["lrc"] == "[00:01.00] Hi"


def test_cloud_pin_and_vercel_publish_guard(monkeypatch):
    monkeypatch.setattr(main_mod, "IS_VERCEL", True)
    monkeypatch.setattr(main_mod, "get_cloud_access_pin", lambda: "1234")
    monkeypatch.setattr(main_mod, "list_cloud_tracks", lambda: [{"id": "t1", "title": "Song"}])

    res_no_pin = client.get("/api/cloud/tracks")
    assert res_no_pin.status_code == 401

    res_ok = client.get("/api/cloud/tracks", headers={"X-Ruka-Pin": "1234"})
    assert res_ok.status_code == 200
    assert res_ok.json()["tracks"][0]["title"] == "Song"

    res_pub = client.post("/api/jobs/anyjob/publish", json={})
    assert res_pub.status_code == 403


def test_firestore_write_requires_service_account(monkeypatch):
    import pytest
    from app.cloud_service import _firestore_auth_headers_and_params

    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setattr("app.cloud_service._read_dotenv", lambda: {})

    with pytest.raises(RuntimeError, match="FIREBASE_SERVICE_ACCOUNT_JSON"):
        _firestore_auth_headers_and_params(require_service_account=True)



def test_local_host_accepts_ipv4_mapped_ipv6_and_lan():
    assert main_mod._is_local_host("127.0.0.1") is True
    assert main_mod._is_local_host("::1") is True
    assert main_mod._is_local_host("::ffff:127.0.0.1") is True
    assert main_mod._is_local_host("192.168.1.25") is True
    assert main_mod._is_local_host("8.8.8.8") is False


def test_remote_publish_allows_pin_and_rejects_wrong_pin(monkeypatch):
    monkeypatch.setattr(main_mod, "IS_VERCEL", False)
    monkeypatch.setattr(main_mod, "get_cloud_access_pin", lambda: "4321")
    # Simulate proxied remote request (e.g. Cloudflare Tunnel / public IPv6)
    res_no_pin = client.post(
        "/api/jobs/nonexistent/publish",
        json={},
        headers={"X-Forwarded-For": "2404:8000:1096:2247::1"},
    )
    assert res_no_pin.status_code == 401

    res_with_pin = client.post(
        "/api/jobs/nonexistent/publish",
        json={},
        headers={"X-Forwarded-For": "2404:8000:1096:2247::1", "X-Ruka-Pin": "4321"},
    )
    # Passes auth guard and reaches job lookup (404)
    assert res_with_pin.status_code == 404


def test_publish_uploads_original_and_persists_lyrics(tmp_path: Path, monkeypatch):
    import app.cloud_service as cloud_mod

    job_dir = tmp_path / "job1"
    job_dir.mkdir()
    (job_dir / "instrumental.wav").write_bytes(b"RIFF0000WAVE")
    (job_dir / "vocals.wav").write_bytes(b"RIFF0000WAVE")
    (job_dir / "original.wav").write_bytes(b"RIFF0000WAVE")
    (job_dir / "lyrics.lrc").write_text("[00:05.00] Yoru ni kakeru", encoding="utf-8")

    def _fake_encode(src: Path, dst: Path, bitrate: str = "160k") -> bool:
        dst.write_bytes(b"ID3FAKE")
        return True

    uploaded = []

    def _fake_upload(local_file: Path, object_key: str) -> str:
        uploaded.append(object_key)
        return f"https://cdn.example/{object_key}"

    class _FakeResp:
        def raise_for_status(self):
            return None

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def patch(self, url, **kw):
            return _FakeResp()

    monkeypatch.setattr(cloud_mod, "_get_env", lambda k, d="": "demo-proj" if k == "FIREBASE_PROJECT_ID" else d)
    monkeypatch.setattr(cloud_mod, "encode_mp3", _fake_encode)
    monkeypatch.setattr(cloud_mod, "_upload_stem", _fake_upload)
    monkeypatch.setattr(cloud_mod, "_firestore_auth_headers_and_params", lambda require_service_account=False: ({}, {}))
    monkeypatch.setattr(cloud_mod.httpx, "Client", _FakeClient)

    result = cloud_mod.publish_job_to_cloud(
        job={
            "id": "job1",
            "title": "Yoru ni Kakeru",
            "stems": {"instrumental": "instrumental.wav", "vocals": "vocals.wav", "original": "original.wav"},
            "duration_sec": 261.0,
        },
        job_dir=job_dir,
        lrc_text="",
    )
    assert uploaded == [
        "tracks/job1/instrumental.mp3",
        "tracks/job1/vocals.mp3",
        "tracks/job1/original.mp3",
    ]
    assert result["original_url"] == "https://cdn.example/tracks/job1/original.mp3"
    assert result["lrc"] == "[00:05.00] Yoru ni kakeru"


def test_romanize_lyrics_endpoint():
    res = client.post(
        "/api/lyrics/romanize",
        json={"lines": ["さよなら", "ありがとう", "Hello World"]},
    )
    assert res.status_code == 200
    body = res.json()
    assert len(body["lines"]) == 3
    assert "sayonara" in body["lines"][0].lower()
    assert "arigatou" in body["lines"][1].lower()


def test_pwa_service_worker_and_manifest():
    sw_res = client.get("/sw.js")
    assert sw_res.status_code == 200
    assert "ruka-cloud-audio" in sw_res.text

    man_res = client.get("/static/manifest.json")
    assert man_res.status_code == 200
    assert man_res.json()["short_name"] == "PROJECT RUKA"


def test_lyrics_timing_survives_publish_and_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "IS_VERCEL", False)
    monkeypatch.setattr(main_mod, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "get_job", lambda uid: {"id": uid})
    folder = tmp_path / "test"
    folder.mkdir()
    route = "/api/jobs/test/lyrics"
    assert client.put(route, json={"lrc": "[00:00.50]Caption", "offset": -0.5}).is_success
    assert (folder / "lyrics.offset").read_text() == "-0.5"
    assert client.put(route, json={"lrc": "", "offset": 9999}).status_code == 400
    assert (folder / "lyrics.lrc").exists()
    assert client.put(route, json={"lrc": ""}).is_success
    assert not (folder / "lyrics.offset").exists()
    assert not (folder / "lyrics.lrc").exists()
