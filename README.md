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

When deployed on Vercel (`IS_VERCEL=True`), **Local AI Studio** file upload/separation and YouTube MP3 downloads are not run in the serverless function. **Live Tab Reducer** and **YouTube Music Hub** metadata continue to work in Web-Only mode. To enable AI Demucs & MP3 downloads from the Vercel frontend, connect a GPU backend via the **🔌 Backend** button using either **Google Colab (Free T4 GPU)** or your local PC (`start_tunnel.bat`).

## Free Cloud GPU via Google Colab

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/fadil758394/project-ruka/blob/main/colab/Project_Ruka_GPU_Server.ipynb)

1. Open [`colab/Project_Ruka_GPU_Server.ipynb`](colab/Project_Ruka_GPU_Server.ipynb) in Google Colab (or click **🔌 Backend → ⚡ Colab GPU** in the web app).
2. Switch runtime to **T4 GPU** (`Runtime → Change runtime type → T4 GPU`).
3. Run the cells in order, copy the generated `https://xxxx.trycloudflare.com` URL, and paste it into **🔌 Backend** on your Vercel app (or use the auto-connect link `https://<your-vercel-app>/?backend=https://xxxx.trycloudflare.com`).


## Windows installer (x64)

Run Project-Ruka-Setup.exe and open **Project Ruka** from Start. The console
starts a local server at http://127.0.0.1:8000 and opens your default browser.
Keep the console open while using the studio. Press Ctrl+C to quit before
updating or uninstalling. If port 8000 is occupied, close the other instance.

Fast DSP runs offline with bundled Python and FFmpeg. Online features require
internet access. Local Demucs, Whisper, RVC and model weights are excluded.
Use the source setup in Quick Start for optional local AI. Windows may warn about this
unsigned build. Verify its origin before running it.

The library and settings live in the installation folder under storage.
Uninstalling leaves user-created data there. Back up storage before upgrading.
See [Windows build instructions](packaging/windows/README.md) for maintainers.
