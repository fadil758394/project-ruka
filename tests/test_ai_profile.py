import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import ai_profile as ai


def test_low_memory_cpu():
    p = ai.defaults(4, 0, 2)
    assert p["device"] == "cpu" and p["whisper_model"] == "tiny"
    assert p["segment"] == 3 and p["threads"] == 1
    assert ai.defaults(8, 0, 8)["whisper_model"] == "base"
    assert ai.defaults(16, 0, 4)["whisper_model"] == "tiny"


def test_gpu_tiers():
    assert ai.defaults(16, 2, 4)["device"] == "cpu"
    assert ai.defaults(16, 4, 8)["default_model"] == "htdemucs"
    assert ai.defaults(16, 8, 8)["default_model"] == "htdemucs_ft"


@pytest.mark.parametrize("line,expected", [
    ("4096, 610.62, 8.6", "cu126"), ("2048, 610.62, 7.5", "cpu"),
    ("8192, 575.10, 12.0", "cu128"), ("8192, 511.0, 8.0", "cpu"),
    ("unknown", "cpu"),
])
def test_setup_backend(monkeypatch, line, expected):
    setup = runpy.run_path(str(Path(__file__).parents[1] / "packaging/windows/setup_ai.py"))
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(setup["subprocess"], "check_output", lambda *a, **kw: line)
    assert setup["backend"]() == expected


def test_retry_only_for_gpu_errors(monkeypatch):
    cuda = SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None,
                           get_device_properties=lambda i: SimpleNamespace(total_memory=4 * 2**30))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda, set_num_threads=lambda n: None))
    calls = []

    @ai.adaptive
    def job(message):
        calls.append(ai.profile()["device"])
        if calls[-1] == "cuda":
            raise RuntimeError(message)

    job("CUDA out of memory")
    assert calls == ["cuda", "cpu"]
    with pytest.raises(RuntimeError, match="invalid audio"):
        job("invalid audio")
    assert calls == ["cuda", "cpu", "cuda"]
