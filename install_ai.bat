@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment first...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)

echo Installing CUDA-enabled PyTorch (for NVIDIA GPUs such as RTX 2050)...
.venv\Scripts\python.exe -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 (
  echo cu128 unavailable; trying cu126...
  .venv\Scripts\python.exe -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu126
)
if errorlevel 1 (
  echo CUDA wheel unavailable; installing default PyTorch build instead...
  .venv\Scripts\python.exe -m pip install torch torchaudio
)

echo Installing Demucs AI stem separator...
.venv\Scripts\python.exe -m pip install demucs
if errorlevel 1 (
  echo Standard Demucs install hit an issue; retrying without optional encoders...
  .venv\Scripts\python.exe -m pip install --no-deps demucs julius dora-search einops openunmix pyyaml tqdm retrying treetable
)

echo Installing faster-whisper (AI auto-lyrics .LRC generator)...
.venv\Scripts\python.exe -m pip install faster-whisper

echo Verifying AI installation...
.venv\Scripts\python.exe -c "import torch, demucs; print('torch:', torch.__version__, 'cuda:', torch.cuda.is_available(), 'demucs ok')"
echo.
echo Done! Restart setup_and_run.bat (or refresh the browser) to enable AI Demucs in the Studio tab.
pause
