from __future__ import annotations

from fastapi.testclient import TestClient

import app.main as main_mod
import app.rvc_service as rvc_mod
import app.video_service as video_mod

client = TestClient(main_mod.app)


def test_cors_blocks_untrusted_origin_and_allows_localhost():
    evil = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert evil.headers.get("access-control-allow-origin") != "*"
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example"

    local = client.options(
        "/api/health",
        headers={
            "Origin": "http://127.0.0.1:8000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert local.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"


def test_proxied_request_cannot_mutate_api_key():
    res = client.post(
        "/api/youtube/settings",
        json={"api_key": "fake"},
        headers={"CF-Connecting-IP": "203.0.113.10"},
    )
    assert res.status_code == 403

    res2 = client.post(
        "/api/youtube/settings",
        json={"api_key": "fake"},
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert res2.status_code == 403


def test_proxied_cloud_write_fails_closed_without_pin(monkeypatch):
    monkeypatch.setattr(main_mod, "get_cloud_access_pin", lambda: "")
    res = client.delete(
        "/api/cloud/tracks/fake-id",
        headers={"CF-Connecting-IP": "203.0.113.10"},
    )
    assert res.status_code == 403

    monkeypatch.setattr(main_mod, "get_cloud_access_pin", lambda: "secret-pin")
    res_wrong = client.delete(
        "/api/cloud/tracks/fake-id",
        headers={"CF-Connecting-IP": "203.0.113.10", "X-Ruka-Pin": "wrong"},
    )
    assert res_wrong.status_code == 401


def test_rvc_ssrf_blocks_private_loopback_and_credentials():
    blocked = [
        "http://127.0.0.1:8000/model.zip",
        "http://localhost/model.zip",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/model.zip",
        "http://192.168.1.1/model.zip",
        "http://user:pass@example.com/model.zip",
        "file:///etc/passwd",
    ]
    for url in blocked:
        try:
            rvc_mod._validate_public_url(url)
            raise AssertionError(f"Expected ValueError for {url}")
        except ValueError:
            pass


def test_ass_font_name_sanitization():
    assert video_mod._sanitize_font_name("Meiryo") == "Meiryo"
    assert video_mod._sanitize_font_name("Yu Gothic") == "Yu Gothic"
    injected = "Meiryo,10,0\nStyle: Evil,Arial,99"
    assert video_mod._sanitize_font_name(injected) == "Meiryo"
    ass = video_mod.build_ass_subtitles(
        cues=[],
        width=1280,
        height=720,
        theme=video_mod.VIDEO_THEMES["midnight_neon"],
        duration_sec=5.0,
        font_name=injected,
    )
    assert "Style: Evil" not in ass
