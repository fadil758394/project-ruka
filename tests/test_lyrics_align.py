from __future__ import annotations

from fastapi.testclient import TestClient

import app.lyrics_service as ls
import app.main as main_mod

client = TestClient(main_mod.app)


def test_align_japanese_homophones_and_skip_symbols():
    timed = (
        "[ti:Test]\n"
        "[00:00.11] さくらのまうなかでゆれていた きみのえがお\n"
        "[00:07.57] すこしだけないてた\n"
        "[00:14.00] ♫\n"
        "[00:28.61] きらきらひかるあさ\n"
    )
    plain = (
        "桜の舞う中で揺れていた 君の笑顔\n"
        "少しだけ泣いてた\n"
        "きらきら光る朝\n"
    )
    res = ls.align_plain_lyrics_to_lrc(timed, plain, mode="smart")
    assert res["mode"] == "smart"
    # Verify exact original timestamps stayed locked onto the official Kanji lines!
    assert "[ti:Test]" in res["lrc"]
    assert "[00:00.11] 桜の舞う中で揺れていた 君の笑顔" in res["lrc"]
    assert "[00:07.57] 少しだけ泣いてた" in res["lrc"]
    assert "[00:14.00] ♫" in res["lrc"]
    assert "[00:28.61] きらきら光る朝" in res["lrc"]
    assert res["stats"].get("symbol") == 1
    assert res["stats"].get("matched", 0) >= 3


def test_align_handles_1_to_2_split():
    timed = (
        "[00:01.00] sakura no mau naka de sukoshi dake naiteta\n"
        "[00:07.00] kirakira hikaru asa\n"
    )
    plain = (
        "sakura no mau naka de\n"
        "sukoshi dake naiteta\n"
        "kirakira hikaru asa\n"
    )
    res = ls.align_plain_lyrics_to_lrc(timed, plain, mode="smart")
    assert res["stats"].get("split", 0) >= 1
    assert "[00:01.00] sakura no mau naka de" in res["lrc"]
    assert "sukoshi dake naiteta" in res["lrc"]
    assert "[00:07.00] kirakira hikaru asa" in res["lrc"]


def test_align_handles_2_to_1_merge():
    timed = (
        "[00:01.00] sakura no mau\n"
        "[00:03.50] naka de yureteita\n"
        "[00:07.00] sukoshi dake naiteta\n"
    )
    plain = (
        "sakura no mau naka de yureteita\n"
        "sukoshi dake naiteta\n"
    )
    res = ls.align_plain_lyrics_to_lrc(timed, plain, mode="smart")
    assert "[00:01.00] sakura no mau naka de yureteita" in res["lrc"]
    assert "[00:07.00] sukoshi dake naiteta" in res["lrc"]


def test_align_index_mode_strict_order():
    timed = "[00:02.00] wrong one\n[00:05.00] wrong two\n"
    plain = "official first\nofficial second\n"
    res = ls.align_plain_lyrics_to_lrc(timed, plain, mode="index")
    assert res["mode"] == "index"
    assert res["lrc"] == "[00:02.00] official first\n[00:05.00] official second"


def test_api_align_endpoint_and_size_guard():
    r = client.post(
        "/api/lyrics/align",
        json={
            "timed_lrc": "[00:01.00] helo world\n",
            "plain_lyrics": "hello world\n",
            "mode": "smart",
        },
    )
    assert r.status_code == 200
    assert r.json()["lrc"] == "[00:01.00] hello world"

    r_big = client.post(
        "/api/lyrics/align",
        json={"timed_lrc": "a" * 160_000, "plain_lyrics": "hi"},
    )
    assert r_big.status_code == 413
