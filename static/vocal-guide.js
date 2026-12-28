/**
 * Japanese Karaoke-Style Vocal Guide (DAM / JOYSOUND Pitch Bar Display)
 *
 * Extracts a vocal melody pitch contour from the separated `vocals` stem
 * (or `original` fallback) and renders a 60 FPS scrolling piano-roll guide
 * with optional real-time microphone pitch tracking and guide synth tone.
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
   * Normalized Square Difference Function (McLeod Pitch Method) for clean vocal pitch detection.
   * Returns frequency in Hz or 0 if unvoiced/silent.
   */
  function detectPitchHz(samples, sampleRate, minHz = 80, maxHz = 950) {
    const n = samples.length;
    let rms = 0;
    for (let i = 0; i < n; i++) rms += samples[i] * samples[i];
    rms = Math.sqrt(rms / n);
    if (rms < 0.012) return 0;

    const minLag = Math.max(2, Math.floor(sampleRate / maxHz));
    const maxLag = Math.min(Math.floor(n / 2), Math.floor(sampleRate / minHz));
    if (maxLag <= minLag) return 0;

    let bestLag = -1;
    let bestNsdf = 0;

    for (let lag = minLag; lag <= maxLag; lag++) {
      let acf = 0;
      let m = 0;
      const limit = n - lag;
      for (let i = 0; i < limit; i++) {
        const a = samples[i];
        const b = samples[i + lag];
        acf += a * b;
        m += a * a + b * b;
      }
      const nsdf = m > 0 ? (2 * acf) / m : 0;
      if (nsdf > bestNsdf) {
        bestNsdf = nsdf;
        bestLag = lag;
      }
    }

    if (bestLag <= 0 || bestNsdf < 0.58) return 0;
    return sampleRate / bestLag;
  }

  /**
   * Analyze an AudioBuffer into merged horizontal pitch bars:
   * { bars: [{ start, end, midi }], minMidi, maxMidi }
   */
  function extractVocalPitchContour(audioBuffer) {
    if (!audioBuffer) return { bars: [], minMidi: 48, maxMidi: 72 };
    const sr = audioBuffer.sampleRate;
    const ch0 = audioBuffer.getChannelData(0);
    const ch1 = audioBuffer.numberOfChannels > 1 ? audioBuffer.getChannelData(1) : null;

    const hopSec = 0.04; // 25 fps analysis
    const hopSamples = Math.max(256, Math.floor(sr * hopSec));
    const winSamples = Math.min(2048, Math.floor(sr * 0.046));
    const frameBuf = new Float32Array(winSamples);

    const rawMidi = [];
    for (let pos = 0; pos + winSamples <= ch0.length; pos += hopSamples) {
      for (let i = 0; i < winSamples; i++) {
        frameBuf[i] = ch1 ? 0.5 * (ch0[pos + i] + ch1[pos + i]) : ch0[pos + i];
      }
      const hz = detectPitchHz(frameBuf, sr);
      if (hz > 0) {
        const midi = 69 + 12 * Math.log2(hz / 440);
        rawMidi.push(midi >= 36 && midi <= 88 ? midi : 0);
      } else {
        rawMidi.push(0);
      }
    }

    // 3-frame median filter to eliminate single-frame octave jumps
    const smooth = new Float32Array(rawMidi.length);
    for (let i = 0; i < rawMidi.length; i++) {
      const a = rawMidi[Math.max(0, i - 1)];
      const b = rawMidi[i];
      const c = rawMidi[Math.min(rawMidi.length - 1, i + 1)];
      if (b === 0) {
        smooth[i] = 0;
      } else if (a > 0 && c > 0) {
        const sorted = [a, b, c].sort((x, y) => x - y);
        smooth[i] = sorted[1];
      } else {
        smooth[i] = b;
      }
    }

    // Group consecutive voiced frames into pitch bars
    const bars = [];
    let cur = null;
    for (let i = 0; i < smooth.length; i++) {
      const m = smooth[i];
      const t = i * hopSec;
      if (m <= 0) {
        if (cur && cur.end - cur.start >= 0.07) bars.push(cur);
        cur = null;
        continue;
      }
      if (!cur) {
        cur = { start: t, end: t + hopSec, midi: m, count: 1 };
      } else if (Math.abs(m - cur.midi) <= 0.85) {
        cur.end = t + hopSec;
        cur.midi = (cur.midi * cur.count + m) / (cur.count + 1);
        cur.count += 1;
      } else {
        if (cur.end - cur.start >= 0.07) bars.push(cur);
        cur = { start: t, end: t + hopSec, midi: m, count: 1 };
      }
    }
    if (cur && cur.end - cur.start >= 0.07) bars.push(cur);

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

      // Optional Mic Pitch Overlay
      this.micActive = false;
      this.micStream = null;
      this.micCtx = null;
      this.micAnalyser = null;
      this.micBuf = null;
      this.micHistory = []; // { time, midi, hit }
      this.hitFrames = 0;
      this.totalGuideFrames = 0;

      // Optional Guide Synth Tone
      this.guideToneEnabled = false;
      this.toneCtx = null;
      this.toneOsc = null;
      this.toneGain = null;
    }

    loadFromBuffer(audioBuffer) {
      const contour = extractVocalPitchContour(audioBuffer);
      this.bars = contour.bars;
      this.minMidi = contour.minMidi;
      this.maxMidi = contour.maxMidi;
      this.micHistory = [];
      this.hitFrames = 0;
      this.totalGuideFrames = 0;
      this.updateScoreUI();
      this.render(0, false);
      if (this.statusEl) {
        this.statusEl.textContent = this.bars.length
          ? `${this.bars.length} vocal notes · Range ${midiToNoteName(this.minMidi + 2)}–${midiToNoteName(this.maxMidi - 2)}`
          : "No vocal melody detected";
      }
    }

    clear() {
      this.bars = [];
      this.micHistory = [];
      this.hitFrames = 0;
      this.totalGuideFrames = 0;
      this.stopGuideTone();
      this.render(0, false);
    }

    async toggleMic() {
      if (this.micActive) {
        this.stopMic();
        return false;
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw new Error("Microphone not supported in this browser.");
      }
      this.micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: false,
        },
      });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.micCtx = new AudioCtx({ latencyHint: "interactive" });
      const src = this.micCtx.createMediaStreamSource(this.micStream);
      this.micAnalyser = this.micCtx.createAnalyser();
      this.micAnalyser.fftSize = 2048;
      src.connect(this.micAnalyser);
      this.micBuf = new Float32Array(this.micAnalyser.fftSize);
      this.micActive = true;
      return true;
    }

    stopMic() {
      this.micActive = false;
      if (this.micStream) {
        this.micStream.getTracks().forEach((t) => t.stop());
        this.micStream = null;
      }
      if (this.micCtx) {
        this.micCtx.close().catch(() => {});
        this.micCtx = null;
      }
      this.micAnalyser = null;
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
      this.toneOsc.frequency.setTargetAtTime(midiToFreq(activeBar.midi), now, 0.025);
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
      this.scoreEl.textContent = `Pitch: ${noteLabel} · Hit: ${pct}%`;
    }

    render(currentTimeSec = 0, isPlaying = false) {
      if (!this.canvas) return;
      this.currentTime = currentTimeSec;
      this.isPlaying = isPlaying;

      const g = this.canvas.getContext("2d");
      const w = this.canvas.width;
      const h = this.canvas.height;

      // Background
      const bgGrad = g.createLinearGradient(0, 0, 0, h);
      bgGrad.addColorStop(0, "#090d18");
      bgGrad.addColorStop(1, "#0d1324");
      g.fillStyle = bgGrad;
      g.fillRect(0, 0, w, h);

      const leftPad = 40;
      const playheadX = Math.floor(leftPad + (w - leftPad) * 0.22);
      const pastSec = 1.4;
      const futureSec = 4.6;
      const pxPerSec = (w - leftPad) / (pastSec + futureSec);
      const midiSpan = Math.max(12, this.maxMidi - this.minMidi);

      const midiToY = (midi) => {
        const norm = (midi - this.minMidi) / midiSpan;
        return h - 14 - norm * (h - 28);
      };

      // Staff grid lines (every 2 semitones, emphasize C notes)
      g.font = "10px ui-monospace, Consolas, monospace";
      g.textAlign = "right";
      g.textBaseline = "middle";
      for (let m = Math.ceil(this.minMidi); m <= Math.floor(this.maxMidi); m++) {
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

      // Draw scrolling target melody bars
      const minVis = currentTimeSec - pastSec - 0.5;
      const maxVis = currentTimeSec + futureSec + 0.5;
      let activeBar = null;

      for (const bar of this.bars) {
        if (bar.end < minVis || bar.start > maxVis) continue;
        const x1 = playheadX + (bar.start - currentTimeSec) * pxPerSec;
        const x2 = playheadX + (bar.end - currentTimeSec) * pxPerSec;
        const barW = Math.max(4, x2 - x1);
        const y = midiToY(bar.midi);
        const barH = 9;

        const isHitNow = currentTimeSec >= bar.start && currentTimeSec <= bar.end;
        if (isHitNow) activeBar = bar;

        g.save();
        g.beginPath();
        const r = 4;
        g.roundRect(x1, y - barH / 2, barW, barH, r);
        if (isHitNow) {
          g.fillStyle = "#fbbf24";
          g.shadowColor = "rgba(251, 191, 36, 0.85)";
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
      }

      this._updateGuideTone(activeBar, isPlaying);

      // Mic pitch detection & trail
      let liveMidi = 0;
      if (this.micActive && this.micAnalyser && this.micBuf) {
        this.micAnalyser.getFloatTimeDomainData(this.micBuf);
        const hz = detectPitchHz(this.micBuf, this.micCtx.sampleRate);
        if (hz > 0) {
          liveMidi = 69 + 12 * Math.log2(hz / 440);
          // Octave-fold into song range if singing an octave apart
          while (liveMidi < this.minMidi - 2 && liveMidi + 12 <= this.maxMidi + 2) liveMidi += 12;
          while (liveMidi > this.maxMidi + 2 && liveMidi - 12 >= this.minMidi - 2) liveMidi -= 12;

          const hit = activeBar ? Math.abs(liveMidi - activeBar.midi) <= 1.35 : false;
          if (isPlaying && activeBar) {
            this.totalGuideFrames += 1;
            if (hit) this.hitFrames += 1;
          }
          this.micHistory.push({ time: currentTimeSec, midi: liveMidi, hit });
          if (this.micHistory.length > 180) this.micHistory.shift();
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
          g.arc(x, y, pt.hit ? 3.5 : 2.8, 0, Math.PI * 2);
          g.fill();
        }
      }

      // Live pitch cursor at playhead
      if (liveMidi > 0) {
        const cy = midiToY(liveMidi);
        g.save();
        g.fillStyle = "#ffffff";
        g.shadowColor = "#34d399";
        g.shadowBlur = 10;
        g.beginPath();
        g.arc(playheadX, cy, 5, 0, Math.PI * 2);
        g.fill();
        g.restore();
      }

      // Playhead vertical line
      g.strokeStyle = "rgba(248, 250, 252, 0.78)";
      g.lineWidth = 2;
      g.beginPath();
      g.moveTo(playheadX, 4);
      g.lineTo(playheadX, h - 4);
      g.stroke();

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
        g.fillText(`♪ ${midiToNoteName(activeBar.midi)}`, w - 43, 19);
      }
    }
  }

  window.JapaneseVocalGuide = JapaneseVocalGuide;
})();
