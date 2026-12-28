# KaraokeSynth Studio

A hybrid **Vocal-to-Instrumental** studio built with **FastAPI**, **Web Audio API**, and optional **Demucs AI** stem separation:

1. **Local AI Studio** — Upload your own audio files (`.wav`, `.mp3`, `.flac`, `.m4a`, `.ogg`) and extract instrumental + vocal stems using:
   - **Fast DSP (STFT Mid-Side)** — Instant, built-in frequency-selective center-channel suppression that preserves sub-bass and airy stereo highs.
   - **AI Demucs (`htdemucs`, `htdemucs_ft`, `mdx_extra`)** — Studio-quality neural separation into **2 stems** (Instrumental + Vocals) or **4 stems** (Drums, Bass, Other, Vocals). Automatically detects CUDA GPUs (e.g. RTX 2050).
   - Synchronized multi-track waveform mixer with Mute/Solo/Volume, playback speed, A/B compare, WAV/MP3 export, and client-side custom mixdown WAV export.

2. **Live Tab Reducer** — Real-time browser-side vocal reducer designed to run alongside **YouTube Music** in Chrome or Edge using tab audio capture (`getDisplayMedia`) with zero downloading:
   - Center vocal band cancellation with adjustable bass-preserve and high-air crossovers
   - 2.2 kHz vocal presence notch, bass boost, treble air, and master monitor volume
   - Presets (`Balanced Karaoke`, `Aggressive Cut`, `Bass-Safe`, `Vocal Solo`, `Original`)
   - Instant A/B bypass and 60 FPS dual-spectrum FFT visualizer
   - Tip: mute the YouTube Music tab in your browser to avoid hearing echo/double audio.

3. **YouTube Music Hub (Metadata-Only)** — Search songs, load playlist metadata from a URL/ID, save a queue of bookmarks, preview embeds, and launch tracks in YouTube Music for live reduction. Uses an optional **YouTube Data API v3** key (`.env` or Settings button) or falls back to `ytmusicapi` metadata search. Does **not** download or extract copyrighted audio streams.

## Quick Start (Windows)

1. Double-click **`setup_and_run.bat`** — creates `.venv`, installs core dependencies, starts the server, and opens `http://127.0.0.1:8000`.
2. *(Optional, for studio-grade AI separation)* Double-click **`install_ai.bat`** to install PyTorch (CUDA) + Demucs into `.venv`.

## Manual Start

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Optional YouTube Data API v3 Key

Copy `.env.example` to `.env` and set `YOUTUBE_API_KEY=...`, or paste your key in the **YouTube Music Hub → API Key** panel in the UI.
