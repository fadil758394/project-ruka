"""Exercise process boundaries without a model, network access or real tracks."""
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from app import lyrics_service as lyrics
from app import main


@pytest.fixture
def studio(tmp_path, monkeypatch):
    job = tmp_path / "example"
    job.mkdir()
    (job / "vocals.wav").touch()
    (job / "lyrics.lrc").write_text("keep these lyrics", encoding="utf8")
    monkeypatch.setattr(main, "IS_VERCEL", False)
    monkeypatch.setattr(main, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(main, "get_job", lambda _: {"stems": {"vocals": "vocals.wav"}})
    monkeypatch.setattr(lyrics, "detect_whisper_available", lambda: True)
    monkeypatch.setattr(lyrics, "profile", lambda: {"device": "cpu", "threads": 3, "whisper_model": "tiny"})
    return TestClient(main.app), job


def test_abrupt_child_exit_leaves_server_and_lyrics_intact(studio, monkeypatch):
    client, job = studio
    monkeypatch.setattr(lyrics, "_worker_command", lambda: [sys.executable, "-c", "import os; os._exit(37)"])
    response = client.post("/api/jobs/example/lyrics/whisper", json={"model_size": "auto"})
    assert response.status_code == 400
    assert "0x00000025" in response.json()["detail"]
    assert (job / "lyrics.lrc").read_text() == "keep these lyrics"
    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code == 200


def test_fresh_cpu_worker_recovers_and_returns_unicode(studio, monkeypatch):
    client, job = studio
    script = """
import json, os, sys
request = json.load(sys.stdin)
if request["model_size"] != "tiny":
    os._exit(37)
assert request['device'] == 'cpu' and request['threads'] <= 2 and request['lightweight']
print(json.dumps(dict(source='whisper', lrc='[00:00.00]'+chr(12354), lines=1)))
"""
    calls = []
    def command():
        calls.append(1)
        return [sys.executable, "-c", script]
    monkeypatch.setattr(lyrics, "_worker_command", command)
    response = client.post("/api/jobs/example/lyrics/whisper", json={"model_size":"base"})
    assert response.status_code == 200 and len(calls) == 2
    assert (job / "lyrics.lrc").read_text(encoding="utf8").endswith(chr(12354))


def test_bad_worker_output_cannot_overwrite_existing_lyrics(studio, monkeypatch):
    client, job = studio
    monkeypatch.setattr(lyrics, "_worker_command", lambda: [sys.executable, "-c", "print('bad data')"])
    response = client.post("/api/jobs/example/lyrics/whisper", json={"model_size":"tiny"})
    assert response.status_code == 400
    assert (job / "lyrics.lrc").read_text() == "keep these lyrics"


def test_timeout_and_launch_errors(studio, monkeypatch):
    for failure in (subprocess.TimeoutExpired("worker", 1), OSError("private path")):
        def fail(*args, **kwargs):
            raise failure
        monkeypatch.setattr(lyrics.subprocess, "run", fail)
        with pytest.raises(RuntimeError, match="timed out|Could not start"):
            lyrics._run_worker({})


def test_windowed_launcher_uses_console_interpreter_with_pipes(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    assert lyrics._worker_command()[0] == str(tmp_path / "python.exe")
