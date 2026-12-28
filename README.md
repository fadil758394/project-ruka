# PROJECT RUKA

A hybrid **Vocal-to-Instrumental & Japanese Karaoke Studio** built with **FastAPI**, **Web Audio API**, and optional **Demucs AI** stem separation:

1. **Local AI Studio** — Upload your own audio files (`.wav`, `.mp3`, `.flac`, `.m4a`, `.ogg`, `.aac`, `.wma`, `.webm`) and extract instrumental + vocal stems using:
   - **Fast DSP (STFT Mid-Side)** — Instant, built-in frequency-selective center-channel suppression that preserves sub-bass and airy stereo highs.
   - **AI Demucs (`htdemucs_ft`, `htdemucs`, `mdx_extra`)** — Studio-quality neural separation into **2 stems** (Instrumental + Vocals) or **4 stems** (Drums, Bass, Other, Vocals) with automatic CUDA GPU detection and a single-worker queue to prevent GPU VRAM OOM.
   - **Japanese Vocal Guide (DAM / JOYSOUND style)** — Scrolling piano-roll pitch bar extracted in a background Web Worker, optional microphone pitch tracking & hit scoring, and synth guide tone.
   - **Key Shift (±6 semitones), Speed Control & Synced Lyrics (`.lrc`)** — Real-time pitch/key transposition synced with the Vocal Guide, plus `.lrc` synced lyric display saved per track.
   - **Karaoke Folders & Synchronized Multi-Track Mixer** — Organize tracks into folders/playlists with auto-next queue playback, lazy-loaded original stem, Mute/Solo/Volume, WAV/MP3 direct download, and peak-normalized custom mixdown export.

2. **Live Tab Reducer** — Real-time browser-side vocal reducer designed to run alongside **YouTube Music** in Chrome or Edge using tab audio capture (`getDisplayMedia`) with zero downloading:
   - Phase-coherent center vocal cancellation with adjustable bass-preserve, high-air crossovers, and de-hiss filter
   - 2.2 kHz vocal presence notch, bass boost, treble air, and master monitor volume
   - Presets (`Clean Karaoke`, `Karaoke Max`, `Bass-Safe`, `Vocal Solo`, `Original`)
   - Instant A/B bypass and 60 FPS dual-spectrum FFT visualizer

3. **YouTube Music Hub** — Search songs, load playlist metadata from a URL/ID, save a queue of bookmarks, preview embeds, launch tracks in YouTube Music for live reduction, and download authorized tracks as MP3 when running locally. Uses an optional **YouTube Data API v3** key (`.env` or localhost Settings button) or falls back to `ytmusicapi` metadata search.

## Quick Start (Windows)

1. Double-click **`setup_and_run.bat`** — creates `.venv`, installs core dependencies, starts the server, and opens `http://127.0.0.1:8000`.
2. *(Optional, for studio-grade AI separation)* Double-click **`install_ai.bat`** to install PyTorch (CUDA) + Demucs into `.venv`.

## Manual Start

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Running Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

## Optional YouTube Data API v3 Key

Copy `.env.example` to `.env` and set `YOUTUBE_API_KEY=...`, or paste your key in **YouTube Music Hub → API Key** (restricted to `localhost` for security).

## Deployment Notes (Vercel)

When deployed on Vercel (`IS_VERCEL=True`), **Local AI Studio** file upload/separation and YouTube MP3 downloads are not run in the serverless function. **Live Tab Reducer** and **YouTube Music Hub** metadata continue to work in Web-Only mode. To enable MP3 downloads from the Vercel frontend, run the app on a local/persistent server and connect it with the **🔌 Backend** button (for example, using `start_tunnel.bat`), or deploy the backend on a VPS, Railway, Render, or Cloud Run.
