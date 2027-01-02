/**
 * Japanese Karaoke-Style Vocal Guide (JOYSOUND Bunseki Saiten Pitch Bar Display)
 *
 * Extracts an accurate vocal melody pitch contour (MPM First-Key-Maximum +
 * Parabolic Interpolation + 5-frame median smoothing) from the separated
 * `vocals` stem (or `original` fallback), renders a 60 FPS scrolling piano-roll
 * guide with JOYSOUND-style synced lyrics directly on the notes + karaoke sweep
 * ribbon, and provides real-time microphone pitch tracking, live VU meter, and
 * optional echo monitor / guide synth tone.
 */
(() => {
  "use strict";

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

  function midiToNoteName(midi) {
    const r = Math.round(midi);
    const name = NOTE_NAMES[((r % 12) + 12) % 12];
    const oct = Math.floor(r / 12) - 1;
    return `${name}${oct}`;
  }

  function midiToFreq(midi) {
    return 440 * Math.pow(2, (midi - 69) / 12);
  }

  /**
   * High-accuracy McLeod Pitch Method (MPM):
   * 1. DC removal + 1st-order high-pass (~75 Hz) to reject rumble/bleed
   * 2. Normalized Square Difference Function (NSDF)
   * 3. First-Key-Maximum peak picking (threshold = 0.85 * maxPeak after first zero-crossing)
   *    to eliminate 1-octave-down errors
   * 4. Parabolic interpolation around the chosen lag for sub-semitone accuracy
   */
  function detectPitchHz(samples, sampleRate, minHz = 80, maxHz = 1000, rmsMin = 0.01, nsdfMin = 0.55) {
    const n = samples.length;
    if (n < 64) return 0;

    // 1. Remove DC offset and apply lightweight 1st-order high-pass (~75 Hz)
    let mean = 0;
    for (let i = 0; i < n; i++) mean += samples[i];
    mean /= n;

    const clean = new Float32Array(n);
    const rc = 1 / (2 * Math.PI * 75);
    const dt = 1 / sampleRate;
    const alpha = rc / (rc + dt);
    let prevX = samples[0] - mean;
    let prevY = 0;
    let sumSq = 0;
    for (let i = 0; i < n; i++) {
      const x = samples[i] - mean;
      const y = alpha * (prevY + x - prevX);
      clean[i] = y;
      prevX = x;
      prevY = y;
      sumSq += y * y;
    }

    const rms = Math.sqrt(sumSq / n);
    if (rms < rmsMin) return 0;

    const minLag = Math.max(2, Math.floor(sampleRate / maxHz));
    const maxLag = Math.min(Math.floor(n / 2), Math.floor(sampleRate / minHz));
    if (maxLag <= minLag + 2) return 0;

    // 2. Compute NSDF from lag=1..maxLag so we accurately locate the first negative crossing
    const nsdf = new Float32Array(maxLag + 2);
    for (let lag = 1; lag <= maxLag + 1; lag++) {
      let acf = 0;
      let m = 0;
      const limit = n - lag;
      for (let i = 0; i < limit; i++) {
        const a = clean[i];
        const b = clean[i + lag];
        acf += a * b;
        m += a * a + b * b;
      }
      nsdf[lag] = m > 0 ? (2 * acf) / m : 0;
    }

    // 3. MPM Key Maxima: skip initial positive lobe until first zero-crossing (<= 0)
    let lag = 1;
    while (lag <= maxLag && nsdf[lag] > 0) lag++;

    const peakLags = [];
    const peakVals = [];
    let maxPeak = 0;

    while (lag <= maxLag) {
      while (lag <= maxLag && nsdf[lag] <= 0) lag++;
      let bestL = -1;
      let bestV = 0;
      while (lag <= maxLag && nsdf[lag] > 0) {
        if (nsdf[lag] > bestV) {
          bestV = nsdf[lag];
          bestL = lag;
        }
        lag++;
      }
      if (bestL >= minLag && bestL <= maxLag && bestV > 0) {
        peakLags.push(bestL);
        peakVals.push(bestV);
        if (bestV > maxPeak) maxPeak = bestV;
      }
    }

    if (!peakLags.length || maxPeak < nsdfMin) return 0;

    // Pick FIRST key maximum >= 0.85 * maxPeak (prevents octave-down errors)
    const threshold = maxPeak * 0.85;
    let chosenLag = peakLags[0];
    for (let i = 0; i < peakLags.length; i++) {
      if (peakVals[i] >= threshold) {
        chosenLag = peakLags[i];
        break;
      }
    }

    // 4. Parabolic interpolation around chosenLag for sub-sample precision
    let refinedLag = chosenLag;
    if (chosenLag > 1 && chosenLag <= maxLag) {
      const y0 = nsdf[chosenLag - 1];
      const y1 = nsdf[chosenLag];
      const y2 = nsdf[chosenLag + 1];
      const denom = 2 * (y0 - 2 * y1 + y2);
      if (Math.abs(denom) > 1e-9) {
        const delta = Math.max(-0.5, Math.min(0.5, (y0 - y2) / denom));
        refinedLag = chosenLag + delta;
      }
    }

    if (refinedLag <= 0) return 0;
    const hz = sampleRate / refinedLag;
    return hz >= minHz && hz <= maxHz ? hz : 0;
  }

  /**
   * Analyze a mono Float32Array into JOYSOUND-style semitone-clean melody bars:
   * { bars: [{ start, end, midi }], minMidi, maxMidi }
   */
  function extractVocalPitchContourFromMono(mono, sr) {
    if (!mono || !mono.length) return { bars: [], minMidi: 48, maxMidi: 72 };

    const hopSec = 0.03; // ~33 fps finer temporal resolution
    const hopSamples = Math.max(256, Math.floor(sr * hopSec));
    const winSamples = Math.min(2048, Math.floor(sr * 0.046));
    const frameBuf = new Float32Array(winSamples);

    const rawMidi = [];
    for (let pos = 0; pos + winSamples <= mono.length; pos += hopSamples) {
      for (let i = 0; i < winSamples; i++) {
        frameBuf[i] = mono[pos + i];
      }
      const hz = detectPitchHz(frameBuf, sr, 80, 1000, 0.01, 0.55);
      if (hz > 0) {
        const midi = 69 + 12 * Math.log2(hz / 440);
        rawMidi.push(midi >= 36 && midi <= 88 ? midi : 0);
      } else {
        rawMidi.push(0);
      }
    }

    // 5-frame median filter over voiced frames to eliminate consonant/octave spikes
    const smooth = new Float32Array(rawMidi.length);
    for (let i = 0; i < rawMidi.length; i++) {
      if (rawMidi[i] === 0) {
        smooth[i] = 0;
        continue;
      }
      const win = [];
      for (let k = Math.max(0, i - 2); k <= Math.min(rawMidi.length - 1, i + 2); k++) {
        if (rawMidi[k] > 0) win.push(rawMidi[k]);
      }
      if (win.length >= 3) {
        win.sort((x, y) => x - y);
        smooth[i] = win[Math.floor(win.length / 2)];
      } else {
        smooth[i] = rawMidi[i];
      }
    }

    // Bridge 1-frame micro-gaps (<= 60ms) between identical pitch frames
    for (let i = 1; i < smooth.length - 1; i++) {
      if (smooth[i] === 0 && smooth[i - 1] > 0 && smooth[i + 1] > 0) {
        if (Math.abs(smooth[i - 1] - smooth[i + 1]) <= 0.75) {
          smooth[i] = 0.5 * (smooth[i - 1] + smooth[i + 1]);
        }
      }
    }

    // Group consecutive voiced frames into pitch bars (tighter 0.65 semitone tolerance)
    const rawBars = [];
    let cur = null;
    for (let i = 0; i < smooth.length; i++) {
      const m = smooth[i];
      const t = i * hopSec;
      if (m <= 0) {
        if (cur && cur.end - cur.start >= 0.06) rawBars.push(cur);
        cur = null;
        continue;
      }
      if (!cur) {
        cur = { start: t, end: t + hopSec, midi: m, count: 1 };
      } else if (Math.abs(m - cur.midi) <= 0.65) {
        cur.end = t + hopSec;
        cur.midi = (cur.midi * cur.count + m) / (cur.count + 1);
        cur.count += 1;
      } else {
        if (cur.end - cur.start >= 0.06) rawBars.push(cur);
        cur = { start: t, end: t + hopSec, midi: m, count: 1 };
      }
    }
    if (cur && cur.end - cur.start >= 0.06) rawBars.push(cur);

    // Snap bars cleanly to musical semitones (JOYSOUND style) and merge tiny same-note gaps
    const bars = [];
    for (const b of rawBars) {
      const snappedMidi = Math.round(b.midi);
      const prev = bars.length ? bars[bars.length - 1] : null;
      if (prev && prev.midi === snappedMidi && b.start - prev.end <= 0.065) {
        prev.end = b.end;
      } else {
        bars.push({ start: b.start, end: b.end, midi: snappedMidi });
      }
    }

    let minMidi = 84;
    let maxMidi = 48;
    for (const bar of bars) {
      if (bar.midi < minMidi) minMidi = bar.midi;
      if (bar.midi > maxMidi) maxMidi = bar.midi;
    }
    if (!bars.length) {
      minMidi = 48;
      maxMidi = 72;
    } else {
      minMidi = Math.floor(minMidi - 3);
      maxMidi = Math.ceil(maxMidi + 3);
      if (maxMidi - minMidi < 16) {
        const pad = Math.ceil((16 - (maxMidi - minMidi)) / 2);
        minMidi -= pad;
        maxMidi += pad;
      }
    }

    return { bars, minMidi, maxMidi };
  }

  function extractVocalPitchContour(audioBuffer) {
    if (!audioBuffer) return { bars: [], minMidi: 48, maxMidi: 72 };
    const ch0 = audioBuffer.getChannelData(0);
    const ch1 = audioBuffer.numberOfChannels > 1 ? audioBuffer.getChannelData(1) : null;
    const mono = new Float32Array(ch0.length);
    if (ch1) {
      for (let i = 0; i < ch0.length; i++) mono[i] = 0.5 * (ch0[i] + ch1[i]);
    } else {
      mono.set(ch0);
    }
    return extractVocalPitchContourFromMono(mono, audioBuffer.sampleRate);
  }

  function createPitchWorker() {
    if (typeof Worker === "undefined" || typeof Blob === "undefined") return null;
    try {
      const workerCode = [
        detectPitchHz.toString(),
        extractVocalPitchContourFromMono.toString(),
        "self.onmessage = function(e) {",
        "  const { mono, sr, token } = e.data;",
        "  const result = extractVocalPitchContourFromMono(mono, sr);",
        "  self.postMessage({ token, result });",
        "};",
      ].join("\n");
      const blob = new Blob([workerCode], { type: "application/javascript" });
      const url = URL.createObjectURL(blob);
      const worker = new Worker(url);
      worker._blobUrl = url;
      return worker;
    } catch (_) {
      return null;
    }
  }

  /**
   * Split a lyric line into displayable syllable/word chunks for note-level placement.
   * For Japanese/CJK text without spaces, split into individual characters (keeping small kana attached);
   * for Latin/Indonesian/English text, split by whitespace words.
   */
  function splitLyricTokens(text) {
    const clean = String(text || "").trim();
    if (!clean) return [];
    const hasCjk = /[\u3040-\u30ff\u3400-\u9fff]/.test(clean);
    if (!hasCjk) {
      return clean.split(/\s+/).filter(Boolean);
    }
    const chars = Array.from(clean.replace(/\s+/g, ""));
    const smallKana = /^[ぁぃぅぇぉゃゅょっゎァィゥェォャュョッヮー]$/;
    const tokens = [];
    for (const ch of chars) {
      if (smallKana.test(ch) && tokens.length) {
        tokens[tokens.length - 1] += ch;
      } else {
        tokens.push(ch);
      }
    }
    return tokens;
  }

  class JapaneseVocalGuide {
    constructor(canvas, statusEl, scoreEl) {
      this.canvas = canvas;
      this.statusEl = statusEl;
      this.scoreEl = scoreEl;

      this.bars = [];
      this.minMidi = 48;
      this.maxMidi = 72;
      this.currentTime = 0;
      this.isPlaying = false;
      this.playbackRate = 1.0;
      this._worker = null;
      this._loadToken = 0;

      // Synced JOYSOUND Lyrics Overlay
      this.lyricsEntries = []; // [{ time, text }]
      this.romajiLines = [];
      this.lyricsOffsetSec = 0.0;
      this._barLabels = new Map(); // barIndex -> string

      // Real-time Microphone Pitch Tracking & Monitor
      this.micActive = false;
      this.micStream = null;
      this.micCtx = null;
      this.micAnalyser = null;
      this.micSrc = null;
      this.micInputGain = null;
      this.micCompressor = null;
      this.micMonitorGain = null;
      this.micEchoDelay = null;
      this.micEchoFeedback = null;
      this.micEchoWet = null;
      this.monitorEnabled = false;
      this.micBuf = null;
      this.micLevel = 0; // 0..1 live VU level
      this.micHistory = []; // { time, midi, hit }
      this.hitFrames = 0;
      this.totalGuideFrames = 0;
      this._micRafId = null;

      // Optional Guide Synth Tone
      this.guideToneEnabled = false;
      this.toneCtx = null;
      this.toneOsc = null;
      this.toneGain = null;
    }

    _terminateWorker() {
      if (this._worker) {
        try { this._worker.terminate(); } catch (_) {}
        if (this._worker._blobUrl) {
          try { URL.revokeObjectURL(this._worker._blobUrl); } catch (_) {}
        }
        this._worker = null;
      }
    }

    setPlaybackRate(rate) {
      const r = Number(rate);
      this.playbackRate = Number.isFinite(r) && r > 0 ? r : 1.0;
    }

    _getPitchShiftSemitones() {
      return this.playbackRate === 1.0 ? 0 : 12 * Math.log2(this.playbackRate);
    }

    /**
     * Supply synced LRC lyrics (and optional Romaji lines) to render JOYSOUND-style
     * directly on the melody notes and in the scrolling karaoke ribbon.
     */
    setLyricsData(entries = [], romajiLines = [], offsetSec = 0) {
      this.lyricsEntries = Array.isArray(entries) ? entries : [];
      this.romajiLines = Array.isArray(romajiLines) ? romajiLines : [];
      this.lyricsOffsetSec = Number.isFinite(Number(offsetSec)) ? Number(offsetSec) : 0;
      this._rebuildBarLabels();
      this.render(this.currentTime, this.isPlaying);
    }

    /**
     * Map each LRC line's syllables/words onto the melody bars falling within
     * that line's time window so lyrics appear directly under the notes.
     */
    _rebuildBarLabels() {
      this._barLabels = new Map();
      if (!this.bars.length || !this.lyricsEntries.length) return;

      const offset = this.lyricsOffsetSec || 0;
      for (let i = 0; i < this.lyricsEntries.length; i++) {
        const entry = this.lyricsEntries[i];
        const lineStart = entry.time - offset;
        const nextEntry = this.lyricsEntries[i + 1];
        const lineEnd = nextEntry
          ? Math.min(nextEntry.time - offset, lineStart + 10)
          : lineStart + 6;
        if (lineEnd <= lineStart) continue;

        const tokens = splitLyricTokens(entry.text);
        if (!tokens.length) continue;

        // Collect bar indices whose midpoint falls in [lineStart - 0.15, lineEnd - 0.05]
        const matchedIndices = [];
        for (let b = 0; b < this.bars.length; b++) {
          const bar = this.bars[b];
          const mid = 0.5 * (bar.start + bar.end);
          if (mid >= lineStart - 0.15 && mid < lineEnd - 0.05) {
            matchedIndices.push(b);
          }
        }
        if (!matchedIndices.length) continue;

        // Distribute tokens proportionally across the matched melody bars
        const nBars = matchedIndices.length;
        const nTok = tokens.length;
        if (nTok <= nBars) {
          for (let t = 0; t < nTok; t++) {
            const barSlot = Math.min(nBars - 1, Math.floor((t * nBars) / nTok));
            const bIdx = matchedIndices[barSlot];
            const prev = this._barLabels.get(bIdx);
            this._barLabels.set(bIdx, prev ? prev + tokens[t] : tokens[t]);
          }
        } else {
          for (let s = 0; s < nBars; s++) {
            const tStart = Math.floor((s * nTok) / nBars);
            const tEnd = Math.floor(((s + 1) * nTok) / nBars);
            if (tEnd > tStart) {
              const joiner = /[\u3040-\u30ff\u3400-\u9fff]/.test(entry.text) ? "" : " ";
              const chunk = tokens.slice(tStart, tEnd).join(joiner);
              this._barLabels.set(matchedIndices[s], chunk);
            }
          }
        }
      }
    }

    _applyContour(contour) {
      this.bars = contour.bars || [];
      this.minMidi = contour.minMidi ?? 48;
      this.maxMidi = contour.maxMidi ?? 72;
      this._rebuildBarLabels();
      this.render(this.currentTime, this.isPlaying);
      if (this.statusEl) {
        this.statusEl.textContent = this.bars.length
          ? `${this.bars.length} vocal notes · Range ${midiToNoteName(this.minMidi + 2)}–${midiToNoteName(this.maxMidi - 2)}`
          : "No vocal melody detected";
      }
    }

    loadSharedGuide(bars = []) {
      this.clear();
      this.updateScoreUI();
      if (!bars.length) {
        if (this.statusEl) this.statusEl.textContent = "No vocal guide in this invite. Ask for a new code with pitch data.";
        return;
      }
      let minMidi = 84, maxMidi = 48;
      for (const bar of bars) {
        minMidi = Math.min(minMidi, bar.midi);
        maxMidi = Math.max(maxMidi, bar.midi);
      }
      const padding = Math.max(3, Math.ceil((16 - maxMidi + minMidi) / 2));
      this._applyContour({bars, minMidi: minMidi - padding, maxMidi: maxMidi + padding});
    }

    loadFromBuffer(audioBuffer) {
      this._terminateWorker();
      const token = ++this._loadToken;
      this.bars = [];
      this._barLabels = new Map();
      this.micHistory = [];
      this.hitFrames = 0;
      this.totalGuideFrames = 0;
      this.updateScoreUI();
      this.render(0, false);

      if (!audioBuffer) {
        if (this.statusEl) this.statusEl.textContent = "No vocal melody detected";
        return;
      }

      const worker = createPitchWorker();
      if (!worker) {
        this._applyContour(extractVocalPitchContour(audioBuffer));
        return;
      }

      if (this.statusEl) this.statusEl.textContent = "Analyzing vocal melody…";
      this._worker = worker;

      const ch0 = audioBuffer.getChannelData(0);
      const ch1 = audioBuffer.numberOfChannels > 1 ? audioBuffer.getChannelData(1) : null;
      const mono = new Float32Array(ch0.length);
      if (ch1) {
        for (let i = 0; i < ch0.length; i++) mono[i] = 0.5 * (ch0[i] + ch1[i]);
      } else {
        mono.set(ch0);
      }

      worker.onmessage = (e) => {
        if (!e.data || e.data.token !== this._loadToken) return;
        this._terminateWorker();
        this._applyContour(e.data.result);
      };
      worker.onerror = () => {
        if (token !== this._loadToken) return;
        this._terminateWorker();
        this._applyContour(extractVocalPitchContour(audioBuffer));
      };
      worker.postMessage({ mono, sr: audioBuffer.sampleRate, token }, [mono.buffer]);
    }

    clear() {
      this._terminateWorker();
      this._loadToken += 1;
      this.bars = [];
      this._barLabels = new Map();
      this.micHistory = [];
      this.hitFrames = 0;
      this.totalGuideFrames = 0;
      this.stopGuideTone();
      this.render(0, false);
    }

    _startMicLoop() {
      if (this._micRafId !== null) return;
      const tick = () => {
        if (!this.micActive) {
          this._micRafId = null;
          return;
        }
        // When song is paused, keep rendering so live mic pitch & VU meter respond immediately
        if (!this.isPlaying) {
          this.render(this.currentTime, false);
        }
        this._micRafId = requestAnimationFrame(tick);
      };
      this._micRafId = requestAnimationFrame(tick);
    }

    _stopMicLoop() {
      if (this._micRafId !== null) {
        cancelAnimationFrame(this._micRafId);
        this._micRafId = null;
      }
    }

    async toggleMic() {
      if (this.micActive) {
        this.stopMic();
        return false;
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        const hint = window.isSecureContext === false
          ? "Browser memblokir mic di HTTP non-localhost. Buka lewat HTTPS atau localhost."
          : "Mikrofon tidak didukung di browser ini.";
        throw new Error(hint);
      }

      // Disable browser speech noiseSuppression & echoCancellation so singing notes aren't gated/cut!
      try {
        this.micStream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: false,
            noiseSuppression: false,
            autoGainControl: true,
          },
        });
      } catch (err) {
        if (err && (err.name === "OverconstrainedError" || err.name === "TypeError")) {
          this.micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } else if (err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")) {
          throw new Error("Izin mikrofon ditolak browser. Klik ikon gembok di address bar lalu izinkan Microphone.");
        } else if (err && (err.name === "NotFoundError" || err.name === "DevicesNotFoundError")) {
          throw new Error("Mikrofon tidak terdeteksi. Cek pengaturan input audio Windows / headset kamu.");
        } else {
          throw err;
        }
      }

      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.micCtx = new AudioCtx({ latencyHint: "interactive" });
      // CRITICAL: Resume AudioContext explicitly after await getUserMedia() so Chrome/Edge doesn't stay suspended!
      if (this.micCtx.state === "suspended") {
        await this.micCtx.resume().catch(() => {});
      }

      const src = this.micCtx.createMediaStreamSource(this.micStream);
      this.micSrc = src;

      // Boost quiet laptop mics gently before pitch analysis & monitor
      const inputGain = this.micCtx.createGain();
      inputGain.gain.value = 1.8;
      this.micInputGain = inputGain;

      this.micAnalyser = this.micCtx.createAnalyser();
      this.micAnalyser.fftSize = 2048;
      this.micAnalyser.smoothingTimeConstant = 0.0;

      src.connect(inputGain);
      inputGain.connect(this.micAnalyser);

      // Optional Mic Monitor with subtle karaoke echo + limiter (OFF by default; best with earphones)
      const compressor = this.micCtx.createDynamicsCompressor();
      compressor.threshold.value = -14;
      compressor.ratio.value = 4;
      compressor.connect(this.micCtx.destination);
      this.micCompressor = compressor;

      const dryGain = this.micCtx.createGain();
      const delay = this.micCtx.createDelay(0.5);
      const feedback = this.micCtx.createGain();
      const wetGain = this.micCtx.createGain();
      delay.delayTime.value = 0.14;
      feedback.gain.value = 0.24;
      dryGain.gain.value = this.monitorEnabled ? 0.8 : 0.0;
      wetGain.gain.value = this.monitorEnabled ? 0.3 : 0.0;

      inputGain.connect(dryGain);
      dryGain.connect(compressor);
      inputGain.connect(delay);
      delay.connect(feedback);
      feedback.connect(delay);
      delay.connect(wetGain);
      wetGain.connect(compressor);

      this.micMonitorGain = dryGain;
      this.micEchoDelay = delay;
      this.micEchoFeedback = feedback;
      this.micEchoWet = wetGain;

      this.micBuf = new Float32Array(this.micAnalyser.fftSize);
      this.micLevel = 0;
      this.micActive = true;
      this._startMicLoop();
      return true;
    }

    stopMic() {
      this.micActive = false;
      this.micLevel = 0;
      this._stopMicLoop();
      if (this.micStream) {
        this.micStream.getTracks().forEach((t) => t.stop());
        this.micStream = null;
      }
      if (this.micCtx) {
        this.micCtx.close().catch(() => {});
        this.micCtx = null;
      }
      this.micAnalyser = null;
      this.micSrc = null;
      this.micInputGain = null;
      this.micCompressor = null;
      this.micMonitorGain = null;
      this.micEchoDelay = null;
      this.micEchoFeedback = null;
      this.micEchoWet = null;
    }

    setMonitor(enabled) {
      this.monitorEnabled = Boolean(enabled);
      if (this.micCtx && this.micCtx.state === "suspended") {
        this.micCtx.resume().catch(() => {});
      }
      if (this.micCtx && this.micMonitorGain && this.micEchoWet) {
        const now = this.micCtx.currentTime;
        this.micMonitorGain.gain.setTargetAtTime(this.monitorEnabled ? 0.8 : 0.0, now, 0.02);
        this.micEchoWet.gain.setTargetAtTime(this.monitorEnabled ? 0.3 : 0.0, now, 0.02);
      }
      return this.monitorEnabled;
    }

    getScoreSummary() {
      const total = this.totalGuideFrames || 0;
      const hit = this.hitFrames || 0;
      const pct = total > 0 ? Math.round((hit / total) * 100) : 0;
      let grade = "C";
      if (pct >= 90) grade = "S";
      else if (pct >= 75) grade = "A";
      else if (pct >= 60) grade = "B";
      return {
        active: this.micActive && total >= 10,
        pct,
        grade,
        hitFrames: hit,
        totalFrames: total,
      };
    }

    setGuideTone(enabled) {
      this.guideToneEnabled = Boolean(enabled);
      if (!this.guideToneEnabled) this.stopGuideTone();
    }

    stopGuideTone() {
      if (this.toneGain && this.toneCtx) {
        try {
          this.toneGain.gain.setTargetAtTime(0, this.toneCtx.currentTime, 0.02);
        } catch (_) {}
      }
    }

    _updateGuideTone(activeBar, isPlaying) {
      if (!this.guideToneEnabled || !isPlaying || !activeBar) {
        this.stopGuideTone();
        return;
      }
      if (!this.toneCtx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        this.toneCtx = new AudioCtx();
        this.toneOsc = this.toneCtx.createOscillator();
        this.toneOsc.type = "triangle";
        this.toneGain = this.toneCtx.createGain();
        this.toneGain.gain.value = 0;
        this.toneOsc.connect(this.toneGain);
        this.toneGain.connect(this.toneCtx.destination);
        this.toneOsc.start();
      }
      if (this.toneCtx.state === "suspended") this.toneCtx.resume();
      const now = this.toneCtx.currentTime;
      this.toneOsc.frequency.setTargetAtTime(midiToFreq(activeBar.midi + this._getPitchShiftSemitones()), now, 0.025);
      this.toneGain.gain.setTargetAtTime(0.055, now, 0.025);
    }

    updateScoreUI(liveMidi = 0) {
      if (!this.scoreEl) return;
      if (!this.micActive) {
        this.scoreEl.textContent = "Mic: OFF";
        return;
      }
      const noteLabel = liveMidi > 0 ? midiToNoteName(liveMidi) : "—";
      const pct =
        this.totalGuideFrames > 0
          ? Math.round((this.hitFrames / this.totalGuideFrames) * 100)
          : 100;
      const lvlPct = Math.round(Math.min(1, this.micLevel) * 100);
      this.scoreEl.textContent = `Pitch: ${noteLabel} · Hit: ${pct}% · Mic: ${lvlPct}%`;
    }

    _drawJoysoundLyricsRibbon(g, w, h, staffBottom, leftPad, currentTimeSec) {
      const ribbonY = staffBottom + 4;
      const ribbonH = h - ribbonY;

      // Subtle glass divider strip
      g.fillStyle = "rgba(15, 23, 42, 0.88)";
      g.fillRect(0, ribbonY, w, ribbonH);
      g.strokeStyle = "rgba(56, 189, 248, 0.25)";
      g.lineWidth = 1;
      g.beginPath();
      g.moveTo(0, ribbonY);
      g.lineTo(w, ribbonY);
      g.stroke();

      if (!this.lyricsEntries.length) {
        g.fillStyle = "rgba(148, 163, 184, 0.45)";
        g.font = "11px system-ui, -apple-system, sans-serif";
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillText("Muat lirik (.lrc / Auto LRC / AI Whisper) untuk tampilan lirik JOYSOUND di atas nada", w / 2, ribbonY + ribbonH / 2);
        return;
      }

      const effectiveSec = currentTimeSec + (this.lyricsOffsetSec || 0);
      let activeIdx = -1;
      for (let i = 0; i < this.lyricsEntries.length; i++) {
        if (this.lyricsEntries[i].time <= effectiveSec + 0.08) activeIdx = i;
        else break;
      }

      const centerX = Math.floor(leftPad + (w - leftPad) * 0.5);
      const maxTextW = w - leftPad - 24;

      if (activeIdx < 0) {
        // Intro countdown before first lyric line
        const first = this.lyricsEntries[0];
        const waitSec = Math.max(0, first.time - effectiveSec);
        const preview = waitSec <= 5 ? `● ● ●  ${first.text}` : `♪  ${first.text}`;
        g.font = "bold 15px 'Noto Sans JP', system-ui, sans-serif";
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillStyle = "rgba(226, 232, 240, 0.72)";
        g.fillText(preview, centerX, ribbonY + ribbonH * 0.46, maxTextW);
        return;
      }

      const cur = this.lyricsEntries[activeIdx];
      const next = this.lyricsEntries[activeIdx + 1];
      const lineStart = cur.time;
      const lineEnd = next ? Math.min(next.time, lineStart + 10) : lineStart + 5;
      const dur = Math.max(0.4, lineEnd - lineStart);
      const progress = Math.max(0, Math.min(1, (effectiveSec - lineStart) / dur));

      const romaji = this.romajiLines[activeIdx] && this.romajiLines[activeIdx] !== cur.text
        ? this.romajiLines[activeIdx]
        : "";
      const mainY = romaji ? ribbonY + 17 : ribbonY + ribbonH * 0.48;

      // JOYSOUND karaoke wipe/sweep text rendering
      g.save();
      g.font = "bold 16px 'Noto Sans JP', system-ui, sans-serif";
      g.textAlign = "center";
      g.textBaseline = "middle";
      const measuredW = Math.min(maxTextW, g.measureText(cur.text).width);
      const textLeft = centerX - measuredW / 2;

      // Base un-swept lyric with dark outline
      g.lineWidth = 3;
      g.strokeStyle = "rgba(2, 6, 23, 0.9)";
      g.strokeText(cur.text, centerX, mainY, maxTextW);
      g.fillStyle = "rgba(241, 245, 249, 0.92)";
      g.fillText(cur.text, centerX, mainY, maxTextW);

      // Clipped golden/cyan JOYSOUND sweep highlight
      if (progress > 0) {
        g.save();
        g.beginPath();
        g.rect(textLeft - 4, ribbonY, (measuredW + 8) * progress, ribbonH);
        g.clip();
        const sweepGrad = g.createLinearGradient(textLeft, mainY - 10, textLeft, mainY + 10);
        sweepGrad.addColorStop(0, "#fef08a");
        sweepGrad.addColorStop(0.5, "#fbbf24");
        sweepGrad.addColorStop(1, "#38bdf8");
        g.fillStyle = sweepGrad;
        g.fillText(cur.text, centerX, mainY, maxTextW);
        g.restore();
      }

      // Romaji sub-line or next-line preview
      if (romaji) {
        g.font = "11px system-ui, -apple-system, sans-serif";
        g.fillStyle = "rgba(125, 211, 252, 0.9)";
        g.fillText(romaji, centerX, ribbonY + 37, maxTextW);
      } else if (next && next.text) {
        g.font = "11px 'Noto Sans JP', system-ui, sans-serif";
        g.fillStyle = "rgba(148, 163, 184, 0.65)";
        g.fillText(`Next: ${next.text}`, centerX, ribbonY + 38, maxTextW);
      }
      g.restore();
    }

    render(currentTimeSec = 0, isPlaying = false) {
      if (!this.canvas) return;
      this.currentTime = currentTimeSec;
      this.isPlaying = isPlaying;

      const g = this.canvas.getContext("2d");
      const w = this.canvas.width;
      const h = this.canvas.height;

      // Reserve bottom 50px for JOYSOUND Karaoke Lyrics Ribbon
      const ribbonHeight = 50;
      const staffTop = 10;
      const staffBottom = Math.max(80, h - ribbonHeight);
      const staffHeight = staffBottom - staffTop;

      // Background
      const bgGrad = g.createLinearGradient(0, 0, 0, staffBottom);
      bgGrad.addColorStop(0, "#090d18");
      bgGrad.addColorStop(1, "#0d1324");
      g.fillStyle = bgGrad;
      g.fillRect(0, 0, w, h);

      const leftPad = 42;
      const playheadX = Math.floor(leftPad + (w - leftPad) * 0.22);
      const pastSec = 1.4;
      const futureSec = 4.6;
      const pxPerSec = (w - leftPad) / (pastSec + futureSec);
      const pitchShift = this._getPitchShiftSemitones();
      const viewMinMidi = this.minMidi + pitchShift;
      const viewMaxMidi = this.maxMidi + pitchShift;
      const midiSpan = Math.max(12, viewMaxMidi - viewMinMidi);

      const midiToY = (midi) => {
        const norm = (midi - viewMinMidi) / midiSpan;
        return staffBottom - 18 - norm * Math.max(20, staffHeight - 30);
      };

      // Staff grid lines (emphasize C and F notes)
      g.font = "10px ui-monospace, Consolas, monospace";
      g.textAlign = "right";
      g.textBaseline = "middle";
      for (let m = Math.ceil(viewMinMidi); m <= Math.floor(viewMaxMidi); m++) {
        const isC = ((m % 12) + 12) % 12 === 0;
        const isF = ((m % 12) + 12) % 12 === 5;
        if (!isC && !isF && m % 3 !== 0) continue;
        const y = midiToY(m);
        g.strokeStyle = isC ? "rgba(56, 189, 248, 0.22)" : "rgba(148, 163, 184, 0.08)";
        g.lineWidth = isC ? 1 : 0.7;
        g.beginPath();
        g.moveTo(leftPad, y);
        g.lineTo(w, y);
        g.stroke();

        if (isC || isF) {
          g.fillStyle = isC ? "#7dd3fc" : "rgba(148, 163, 184, 0.55)";
          g.fillText(midiToNoteName(m), leftPad - 6, y);
        }
      }

      // Phrase start markers on timeline (from LRC timestamps)
      const minVis = currentTimeSec - pastSec - 0.5;
      const maxVis = currentTimeSec + futureSec + 0.5;
      if (this.lyricsEntries.length) {
        const offset = this.lyricsOffsetSec || 0;
        g.save();
        g.setLineDash([3, 3]);
        g.strokeStyle = "rgba(125, 211, 252, 0.16)";
        g.lineWidth = 1;
        for (const entry of this.lyricsEntries) {
          const t = entry.time - offset;
          if (t < minVis || t > maxVis) continue;
          const x = playheadX + (t - currentTimeSec) * pxPerSec;
          if (x < leftPad) continue;
          g.beginPath();
          g.moveTo(x, staffTop);
          g.lineTo(x, staffBottom);
          g.stroke();
        }
        g.restore();
      }

      // Draw scrolling target melody bars + JOYSOUND syllable labels directly under notes
      let activeBar = null;
      let lastLabelRight = leftPad;

      for (let bIdx = 0; bIdx < this.bars.length; bIdx++) {
        const bar = this.bars[bIdx];
        if (bar.end < minVis || bar.start > maxVis) continue;
        const x1 = playheadX + (bar.start - currentTimeSec) * pxPerSec;
        const x2 = playheadX + (bar.end - currentTimeSec) * pxPerSec;
        const barW = Math.max(5, x2 - x1);
        const y = midiToY(bar.midi + pitchShift);
        const barH = 9;

        const isHitNow = currentTimeSec >= bar.start && currentTimeSec <= bar.end;
        if (isHitNow) activeBar = bar;

        g.save();
        g.beginPath();
        g.roundRect(x1, y - barH / 2, barW, barH, 4);
        if (isHitNow) {
          g.fillStyle = "#fbbf24";
          g.shadowColor = "rgba(251, 191, 36, 0.9)";
          g.shadowBlur = 12;
        } else if (bar.end < currentTimeSec) {
          g.fillStyle = "rgba(56, 189, 248, 0.35)";
        } else {
          g.fillStyle = "#38bdf8";
          g.shadowColor = "rgba(56, 189, 248, 0.45)";
          g.shadowBlur = 6;
        }
        g.fill();
        g.restore();

        // Draw mapped lyric syllable/word right below this melody note bar
        const label = this._barLabels.get(bIdx);
        if (label && x1 >= leftPad - 4 && x1 < w - 10) {
          g.save();
          g.font = isHitNow
            ? "bold 11px 'Noto Sans JP', system-ui, sans-serif"
            : "10px 'Noto Sans JP', system-ui, sans-serif";
          const lblW = g.measureText(label).width;
          if (x1 >= lastLabelRight + 3) {
            const labelY = Math.min(staffBottom - 7, y + barH / 2 + 10);
            g.textAlign = "left";
            g.textBaseline = "middle";
            g.lineWidth = 2.5;
            g.strokeStyle = "rgba(9, 13, 24, 0.92)";
            g.strokeText(label, x1, labelY);
            g.fillStyle = isHitNow
              ? "#fef08a"
              : bar.end < currentTimeSec
                ? "rgba(148, 163, 184, 0.55)"
                : "rgba(226, 232, 240, 0.92)";
            g.fillText(label, x1, labelY);
            lastLabelRight = x1 + lblW;
          }
          g.restore();
        }
      }

      this._updateGuideTone(activeBar, isPlaying);

      // Mic pitch detection, live VU level & trail
      let liveMidi = 0;
      if (this.micActive && this.micAnalyser && this.micBuf && this.micCtx) {
        if (this.micCtx.state === "suspended") {
          this.micCtx.resume().catch(() => {});
        }
        this.micAnalyser.getFloatTimeDomainData(this.micBuf);
        // Compute live RMS VU level (0..1)
        let sq = 0;
        for (let i = 0; i < this.micBuf.length; i++) sq += this.micBuf[i] * this.micBuf[i];
        const rawRms = Math.sqrt(sq / this.micBuf.length);
        const instantLevel = Math.min(1, rawRms * 5.5);
        this.micLevel = instantLevel > this.micLevel
          ? instantLevel
          : this.micLevel * 0.82 + instantLevel * 0.18;

        const hz = detectPitchHz(this.micBuf, this.micCtx.sampleRate, 75, 1050, 0.004, 0.42);
        if (hz > 0) {
          liveMidi = 69 + 12 * Math.log2(hz / 440);
          // Octave-fold into song range if singing an octave apart
          while (liveMidi < viewMinMidi - 2 && liveMidi + 12 <= viewMaxMidi + 2) liveMidi += 12;
          while (liveMidi > viewMaxMidi + 2 && liveMidi - 12 >= viewMinMidi - 2) liveMidi -= 12;

          const hit = activeBar ? Math.abs(liveMidi - (activeBar.midi + pitchShift)) <= 1.35 : false;
          if (isPlaying && activeBar) {
            this.totalGuideFrames += 1;
            if (hit) this.hitFrames += 1;
          }
          this.micHistory.push({ time: currentTimeSec, midi: liveMidi, hit });
          if (this.micHistory.length > 220) this.micHistory.shift();
        }
      }
      this.updateScoreUI(liveMidi);

      // Draw mic pitch history trail
      if (this.micHistory.length) {
        for (const pt of this.micHistory) {
          if (pt.time < minVis || pt.time > currentTimeSec + 0.1) continue;
          const x = playheadX + (pt.time - currentTimeSec) * pxPerSec;
          if (x < leftPad) continue;
          const y = midiToY(pt.midi);
          g.fillStyle = pt.hit ? "#34d399" : "#f472b6";
          g.beginPath();
          g.arc(x, y, pt.hit ? 3.8 : 2.8, 0, Math.PI * 2);
          g.fill();
        }
      }

      // Live pitch cursor at playhead
      if (liveMidi > 0) {
        const cy = midiToY(liveMidi);
        const hitNow = activeBar && Math.abs(liveMidi - (activeBar.midi + pitchShift)) <= 1.35;
        g.save();
        g.fillStyle = hitNow ? "#fef08a" : "#ffffff";
        g.shadowColor = hitNow ? "#fbbf24" : "#34d399";
        g.shadowBlur = hitNow ? 14 : 10;
        g.beginPath();
        g.arc(playheadX, cy, hitNow ? 6 : 5, 0, Math.PI * 2);
        g.fill();
        g.restore();
      }

      // Playhead vertical line (staff area only)
      g.strokeStyle = "rgba(248, 250, 252, 0.78)";
      g.lineWidth = 2;
      g.beginPath();
      g.moveTo(playheadX, 4);
      g.lineTo(playheadX, staffBottom - 2);
      g.stroke();

      // Live Mic VU Meter badge (top-left of staff when Mic is ON)
      if (this.micActive) {
        const meterX = leftPad + 8;
        const meterY = 8;
        const meterW = 84;
        const meterH = 14;
        g.save();
        g.fillStyle = "rgba(15, 23, 42, 0.78)";
        g.strokeStyle = "rgba(52, 211, 153, 0.45)";
        g.lineWidth = 1;
        g.beginPath();
        g.roundRect(meterX, meterY, meterW, meterH, 4);
        g.fill();
        g.stroke();

        const fillW = Math.max(0, Math.round((meterW - 22) * Math.min(1, this.micLevel)));
        if (fillW > 0) {
          const vuGrad = g.createLinearGradient(meterX + 18, 0, meterX + meterW - 4, 0);
          vuGrad.addColorStop(0, "#34d399");
          vuGrad.addColorStop(0.7, "#fbbf24");
          vuGrad.addColorStop(1, "#f43f5e");
          g.fillStyle = vuGrad;
          g.beginPath();
          g.roundRect(meterX + 18, meterY + 3, fillW, meterH - 6, 2);
          g.fill();
        }
        g.fillStyle = "#6ee7b7";
        g.font = "9px ui-monospace, Consolas, monospace";
        g.textAlign = "left";
        g.textBaseline = "middle";
        g.fillText("🎤", meterX + 4, meterY + meterH / 2 + 0.5);
        g.restore();
      }

      // Active note badge at top-right
      if (activeBar) {
        g.fillStyle = "rgba(251, 191, 36, 0.18)";
        g.strokeStyle = "rgba(251, 191, 36, 0.65)";
        g.lineWidth = 1;
        g.beginPath();
        g.roundRect(w - 76, 8, 66, 22, 6);
        g.fill();
        g.stroke();
        g.fillStyle = "#fde68a";
        g.font = "bold 11px ui-monospace, Consolas, monospace";
        g.textAlign = "center";
        g.textBaseline = "middle";
        g.fillText(`♪ ${midiToNoteName(activeBar.midi + pitchShift)}`, w - 43, 19);
      }

      // Bottom JOYSOUND Synced Lyrics Ribbon
      this._drawJoysoundLyricsRibbon(g, w, h, staffBottom, leftPad, currentTimeSec);
    }
  }

  // Expose pure functions for automated testing & diagnostics
  JapaneseVocalGuide.detectPitchHz = detectPitchHz;
  JapaneseVocalGuide.extractVocalPitchContourFromMono = extractVocalPitchContourFromMono;
  window.JapaneseVocalGuide = JapaneseVocalGuide;
})();
