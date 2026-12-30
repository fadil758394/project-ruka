"""Run with the installed runtime from the installation directory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

import numpy as np
import soundfile as sf

from app.separator import get_ffmpeg_binary, run_fast_dsp_separation

os.environ["PATH"] = os.environ["SystemRoot"] + r"\System32"
subprocess.run([get_ffmpeg_binary(), "-version"], stdout=subprocess.DEVNULL, check=True)
with tempfile.TemporaryDirectory() as tmp:
    audio = np.random.default_rng(42).normal(0, 0.05, (44100, 2)).astype("float32")
    stems = run_fast_dsp_separation(audio, 44100, Path(tmp), strength=0.9)
    assert set(stems) == {"instrumental", "vocals"}
    for name in stems.values():
        assert sf.info(Path(tmp) / name).channels == 2
print("FFmpeg and Fast DSP passed")

server = subprocess.Popen([sys.executable, "-B", "launch.py", "--no-browser"])
try:
    for _ in range(90):
        assert server.poll() is None, "Studio exited early"
        try:
            with urlopen("http://127.0.0.1:8000/api/health", timeout=3) as response:
                assert response.status == 200
            break
        except OSError:
            time.sleep(1)
    else:
        raise TimeoutError("Studio failed to start")
    with urlopen("http://127.0.0.1:8000/", timeout=5) as response:
        assert b"PROJECT RUKA" in response.read().upper()
    assert server.poll() is None
    print("Studio and health check passed")
finally:
    server.terminate()
    server.wait()
