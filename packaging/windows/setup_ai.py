"""Run locally from Windows Setup or the AI Setup shortcut, never from HTTP."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
AI = ROOT / "ai-v2"
UV = ROOT / "uv.exe"


def backend():
    try:
        result = subprocess.check_output([
            str(Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"),
            "--query-gpu=memory.total,driver_version,compute_cap",
            "--format=csv,noheader,nounits",
        ], timeout=10, text=True)
        memory, driver, capability = result.splitlines()[0].split(",")
        if int(memory) >= 3000 and int(driver.split(".")[0]) >= 560:
            if 6 <= float(capability) < 10:
                return "cu126"
            if float(capability) >= 10 and int(driver.split(".")[0]) >= 572:
                return "cu128"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return "cpu"


def install(target):
    print(f"Installing Project Ruka AI ({target}). Downloads can take several minutes.", flush=True)
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(AI / "python"),
               UV_CACHE_DIR=str(AI / "cache"), UV_HTTP_TIMEOUT="180")
    venv = AI / target
    python = venv / "Scripts" / "python.exe"

    def run(*args):
        subprocess.run(args, cwd=ROOT, env=env, check=True)

    if not python.exists():
        run(UV, "venv", "--managed-python", "--python", "3.11.18", venv)
    lock = ROOT / "ai.lock"
    if target == "cu128":
        lock = AI / "blackwell.lock"
        lock.write_text((ROOT / "ai.lock").read_text().replace(
            "torch==2.6.0", "torch==2.7.1").replace(
            "torchaudio==2.6.0", "torchaudio==2.7.1").replace(
            "torchvision==0.21.0", "torchvision==0.22.1"))
    run(UV, "pip", "install", "--python", python, "--torch-backend", target, "-r", lock)
    check = ("import torch, torchaudio, demucs.apply, faster_whisper, app.main;"
             "from infer_rvc_python import BaseLoader")
    if target != "cpu":
        check += "; print(torch.ones(1, device='cuda').sum().item())"
    run(python, "-EsB", "-c", check)
    (AI / "ready").write_text(target)
    print("AI installed. Models download on first use. Restart Project Ruka.")


if __name__ == "__main__":
    try:
        AI.mkdir(exist_ok=True)
        target = backend()
        try:
            install(target)
        except subprocess.CalledProcessError:
            if target == "cpu":
                raise
            print("CUDA setup failed. Trying CPU instead.")
            install("cpu")
    except (OSError, subprocess.SubprocessError) as error:
        print(error)
        print("AI setup failed. Fast DSP still works. Retry via Project Ruka AI Setup.")
        if sys.stdin.isatty():
            input("Press Enter to continue.")
        sys.exit(1)
