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

4. **Lyrics Video Studio (`Lyrics Video` tab + CLI)** — Render YouTube-ready karaoke & lyric videos directly from any processed track:
   - **Karaoke Channel** default preset (`instrumental` audio, DAM/JOYSOUND-style scrolling vocal pitch guide, karaoke `\kf` sweep, countdown dots) plus one-click **Classic Lyric Video** preset.
   - **Japanese Kanji/Kana + Auto Romaji (`cutlet` / `unidic-lite` with `pykakasi` fallback) + Editable Romaji Override + Optional Translation (EN/ID)** matched by timestamp or line order.
   - **Visuals & Branding**: 5 gradient themes, custom image or looping MP4 background (with blur/dim/vignette), waveform/bars/spectrum visualizer, intro title card (auto-skipped when vocals start before 3.2s), **Lyrics Size** slider, and optional top-right channel watermark.
   - **Formats & Key**: `1080p YouTube (16:9)`, `720p Fast (16:9)`, and `Shorts / Reels (1080×1920, 9:16)` at 30/60 FPS, plus key shift (`±6` semitones via FFmpeg `rubberband`) and optional quiet guide vocal mix.
   - **YouTube Upload Bundle**: Outputs `video.mp4` (`h264_nvenc` GPU with automatic `libx264` fallback, `AAC 256k 48kHz`, `+faststart`), `captions.srt` (CC), `lyrics.ass`, `thumbnail.jpg`, and ready-to-copy `youtube_meta.txt` (Title, Description, Tags).
   - **CLI usage**:
     ```powershell
     .venv\Scripts\python.exe tools\make_lyrics_video.py --job <job_id> --theme midnight_neon --channel @MyChannel
     .venv\Scripts\python.exe tools\make_lyrics_video.py --job <job_id> --format shorts_1080x1920 --bg cover.jpg --out shorts.mp4
     ```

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

Run Project-Ruka-Setup.exe and leave **Create a Project Ruka Studio desktop
shortcut** checked. Double-click **Project Ruka Studio**, or choose **Project
Ruka** from Start. The v0.3 desktop window uses Microsoft Edge WebView2.
It starts the local studio automatically. Wait for active jobs to finish before
closing the window. Closing stops the server it started. If a studio was
already running on port 8000, it stays running.

For browser tab capture or if WebView2 is unavailable, choose **Project Ruka
Browser** from Start. Keep that console open and press Ctrl+C to stop it.
Close both modes before updating or uninstalling.

The installer includes offline Fast DSP. Leave **Download AI engines**
checked to install Demucs, Whisper and RVC in a private Python environment.
Allow several GB for downloads and additional space for caches and models.
Setup checks NVIDIA memory, compute capability and driver version, then tests
CUDA. Intel HD 620 and other unsupported adapters use the CPU. On failure,
use **Project Ruka AI Setup** from Start to retry, then restart the studio.
Silent installs skip downloads. Windows may warn about unsigned builds.

Models download on first use. Supply your own trusted, authorized RVC voice
model. AI tasks run one at a time. Recognized CUDA errors trigger one CPU retry.
Below 8 GB RAM, the defaults use tiny Whisper and shorter Demucs chunks.
The 4 GB RTX 2050 defaults to htdemucs. At 8 GB VRAM and 12 GB RAM or above,
the default is htdemucs_ft. You can change the model before submitting.
These are conservative presets. Long tracks can still exhaust memory.

Uninstall removes the private AI runtime. Model caches in your Windows
profile may remain. The setup shortcut can also upgrade a DSP-only install.

The library and settings live in the installation folder under storage.
Uninstalling leaves user-created data there. Back up storage before upgrading.
See [Windows build instructions](packaging/windows/README.md) for maintainers.

## Private karaoke invites (v0.3)

**Listener** — In Studio, scroll to Cloud Karaoke Library, enter your
`RUKA-XXXX-XXXX-XXXX-XXXX` code and choose **Join library**. Use
**Play** or **+ Queue**. **Leave** clears the invite from the studio session.
No Firebase or Supabase credentials are required. Legacy signed links still work until expiry. Treat the code as a password.
Anyone who gets it can save or forward the instrumental and included extras.

### Local Whisper in v0.3.1

Whisper runs in a separate process. CPU systems with up to four logical
processors use the tiny model in Auto mode. If a larger model or GPU worker
exits unexpectedly, Ruka tries a fresh lightweight CPU worker once. If that
fails, the studio displays an error and keeps the previous lyrics. Note the
exit code when reporting a crash. You can load a timed LRC file instead.

### Shared lyrics and vocal guides in v0.3.1

Listeners can skip **Download AI engines**. Select **Play** to load the timed
lyrics and pitch bars automatically. The microphone is optional for scoring.
If an old invite has no lyrics or guide, request a new code. **Copy code**
returns the existing snapshot and does not add new data.

On the owner PC, open each local track and load, edit or generate a timed
.LRC file before sharing. Review the lyrics and adjust timing. Keep the
separated vocals.wav in the job folder. Node.js on the owner PATH runs
the studio pitch detector locally. In **Owner → Private library**, check
the available extras. **Include saved timed lyrics** and **Include pitch
guide from vocals** default to on when supported. Clear either checkbox
to omit that feature. Only share material you have permission to distribute.

Create a new code to include the current extras. Untimed metadata is omitted.
The guide consists of note start and end times and pitches. Original audio,
isolated vocal recordings and microphone data are excluded. Missing or
unvoiced stems cannot provide a pitch guide. If the owner has no Whisper
installation, a manually loaded timed LRC works too.

**Owner** — Use the source checkout on a trusted Windows PC with the local
studio dependencies installed. Use a private Supabase bucket named
`ruka-friends` with no public read policies. Keep SUPABASE_URL and
SUPABASE_SECRET_KEY in the ignored `ruka-cloud-keys/.env` on that PC.
Never distribute this folder or its backups. Do not put these keys into the
listener installer or send them to a friend.

For a new owner checkout, install the desktop dependencies and enroll the
current Windows account once. Enrollment restricts the key folder and its
RAR backup to that account and SYSTEM. Use a trusted checkout and lock
Windows when away. Anyone using the unlocked account can manage invites.

```powershell
.\.venv\Scripts\python.exe -m pip install --target .venv/desktop -r packaging/windows/desktop.lock
.\tools\enroll_owner.ps1
.\.venv\Scripts\pythonw.exe tools/studio.pyw
```

1. In the source desktop app, process authorized tracks locally. Choose
   **Owner → Private library**. This native menu is absent from the browser
   and listener installer. The old batch shortcut also opens the studio.
2. Check **Share** beside the tracks you want, edit the titles, choose
   **Create and copy 7-day code**, and confirm the upload.
3. Send the clipboard code privately. Clear the clipboard and any clipboard
   history. Make a separate invite per person for independent revocation.
4. Revoke an invite in the owner tool to delete its catalog and MP3 copies.
   Keep the local invite records until then. Storage persists after expiry.
   Cached copies may remain available after deletion. Downloads cannot be recalled.

For an existing invite, select its row and click **Copy code**. This preserves
the original expiry and shares no additional songs. Codes can be pasted with
or without the RUKA prefix and hyphens. The owner record stores the code on
the enrolled PC. Keep the entire keys folder private.

The listener uses the project’s public Supabase endpoint to fetch a small
encrypted file in `ruka-codes`, then decrypts the signed catalog URL locally
using the code. Only sealed lookup files belong in this bucket. The catalog
and audio remain in the private `ruka-friends` bucket. Revocation removes
both the lookup and private objects. Previously cached copies may persist.

Each invite is a snapshot. Later changes require a new invite. Sharing new
copies uses storage and bandwidth. This workflow leaves existing Firestore
entries and legacy public audio unchanged. The older **Publish** workflow
is separate and may share originals, vocals and metadata via public URLs.
