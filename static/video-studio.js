(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  if (!$("panel-video")) return;

  const normalizeBackendUrl = (raw) => {
    const val = String(raw || "").trim().replace(/\/+$/, "");
    if (!val) return "";
    return /^https?:\/\//i.test(val) ? val : `https://${val}`;
  };
  const apiUrl = (path) => {
    try {
      const base = normalizeBackendUrl(localStorage.getItem("ruka_backend_url") || "");
      return base ? `${base}${path}` : path;
    } catch (_) {
      return path;
    }
  };
  const fmtTime = (sec) => {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  };
  const fmtBytes = (bytes) => {
    if (!bytes || bytes <= 0) return "—";
    if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    return `${Math.round(bytes / 1024)} KB`;
  };
  const esc = (str) =>
    String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function toast(message, type = "") {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.className = `toast ${type}`;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  // ---------- State ----------
  let caps = { enabled: true, encoder: "libx264", themes: [], pitch_guide_available: false };
  let themeMap = {};
  let activeThemeId = "midnight_neon";
  let sourceJobs = [];
  let currentSourceJobId = "";
  let currentSourceInfo = null;
  let pitchBars = [];
  let previewCues = [];
  let romanizeTimer = null;
  let bgFile = null;
  let bgImageEl = null;
  let bgObjectUrl = "";
  let videoPollTimer = null;
  let previewRafId = null;
  let renderedVideos = [];

  const JP_RE = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]/;
  const TS_RE = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;
  const META_RE = /^\s*\[([a-zA-Z]+):([^\]]*)\]\s*$/;

  const FALLBACK_THEMES = [
    {
      id: "midnight_neon", label: "Midnight Neon",
      bg_top: "#070b18", bg_mid: "#111b3a", bg_bottom: "#080d1e",
      glow_a: "#0ea5e9", glow_b: "#7c3aed", accent: "#38bdf8",
      text_primary: "#f8fafc", text_romaji: "#bae6fd", text_dim: "#94a3b8",
      pitch_active: "#fde047", pitch_bar: "#38bdf8", vis_color: "#38bdf8",
    },
    {
      id: "sakura_night", label: "Sakura Night",
      bg_top: "#120818", bg_mid: "#2b1332", bg_bottom: "#0f0916",
      glow_a: "#ec4899", glow_b: "#8b5cf6", accent: "#f472b6",
      text_primary: "#fff1f2", text_romaji: "#fbcfe8", text_dim: "#c4b5c9",
      pitch_active: "#fde68a", pitch_bar: "#f472b6", vis_color: "#f472b6",
    },
    {
      id: "sunset_glow", label: "Sunset Glow",
      bg_top: "#160c14", bg_mid: "#3b1c24", bg_bottom: "#120b10",
      glow_a: "#f97316", glow_b: "#f59e0b", accent: "#fbbf24",
      text_primary: "#fffbeb", text_romaji: "#fde68a", text_dim: "#d6b8a8",
      pitch_active: "#67e8f9", pitch_bar: "#fbbf24", vis_color: "#fb923c",
    },
    {
      id: "emerald_lofi", label: "Emerald Lo-Fi",
      bg_top: "#071312", bg_mid: "#0f2e2b", bg_bottom: "#061010",
      glow_a: "#10b981", glow_b: "#06b6d4", accent: "#34d399",
      text_primary: "#ecfdf5", text_romaji: "#a7f3d0", text_dim: "#90b8ab",
      pitch_active: "#fde047", pitch_bar: "#34d399", vis_color: "#34d399",
    },
    {
      id: "studio_minimal", label: "Studio Minimal",
      bg_top: "#090a0d", bg_mid: "#191c24", bg_bottom: "#090a0d",
      glow_a: "#64748b", glow_b: "#334155", accent: "#ffffff",
      text_primary: "#ffffff", text_romaji: "#cbd5e1", text_dim: "#94a3b8",
      pitch_active: "#38bdf8", pitch_bar: "#e2e8f0", vis_color: "#e2e8f0",
    },
  ];

  // ---------- Channel watermark persistence ----------
  try {
    const savedChannel = localStorage.getItem("ruka_video_channel");
    if (savedChannel) $("videoChannelInput").value = savedChannel;
  } catch (_) {}
  $("videoChannelInput").addEventListener("input", () => {
    try { localStorage.setItem("ruka_video_channel", $("videoChannelInput").value.trim()); } catch (_) {}
    drawPreview();
  });

  // ---------- Load capabilities, jobs, and rendered videos ----------
  async function initVideoStudio() {
    renderThemeSwatches(FALLBACK_THEMES);
    try {
      const r = await fetch(apiUrl("/api/video/capabilities"));
      if (r.ok) {
        caps = await r.json();
        const pill = $("videoEncoderPill");
        if (!caps.enabled) {
          pill.textContent = "Backend Required";
          pill.className = "pill pill-warn";
          $("videoDisabledNotice").classList.remove("hidden");
        } else if (caps.nvenc_available) {
          pill.textContent = "GPU: h264_nvenc";
          pill.className = "pill pill-ok";
          $("videoDisabledNotice").classList.add("hidden");
        } else {
          pill.textContent = "CPU: libx264";
          pill.className = "pill pill-live";
          $("videoDisabledNotice").classList.add("hidden");
        }
        if (Array.isArray(caps.themes) && caps.themes.length) {
          renderThemeSwatches(caps.themes);
        }
      }
    } catch (_) {}

    await Promise.all([loadSourceJobs(), loadRenderedVideos()]);
    updateCanvasAspect();
    drawPreview();
  }

  function renderThemeSwatches(themes) {
    themeMap = {};
    themes.forEach((t) => { themeMap[t.id] = t; });
    const wrap = $("videoThemeSwatches");
    wrap.innerHTML = themes
      .map(
        (t) => `
        <button
          type="button"
          class="theme-swatch ${t.id === activeThemeId ? "active" : ""}"
          data-theme-id="${esc(t.id)}"
          style="background: linear-gradient(135deg, ${t.bg_mid}, ${t.glow_a}66, ${t.bg_bottom}); border-color: ${t.id === activeThemeId ? t.accent : "rgba(148,163,184,0.22)"}"
          title="${esc(t.label)}"
        >
          <span class="swatch-dot" style="background:${t.accent}"></span>
          <span>${esc(t.label)}</span>
        </button>
      `
      )
      .join("");
    wrap.querySelectorAll("[data-theme-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeThemeId = btn.dataset.themeId;
        renderThemeSwatches(Object.values(themeMap));
        drawPreview();
      });
    });
  }

  async function loadSourceJobs() {
    try {
      const r = await fetch(apiUrl("/api/jobs"));
      if (!r.ok) return;
      const data = await r.json();
      sourceJobs = (data.jobs || []).filter((j) => j.status === "completed");
      const sel = $("videoSourceJob");
      const prev = sel.value;
      sel.innerHTML =
        `<option value="">— Select a completed track —</option>` +
        sourceJobs
          .map((j) => `<option value="${esc(j.id)}">${esc(j.title)} (${fmtTime(j.duration_sec || 0)})</option>`)
          .join("");
      if (sourceJobs.some((j) => j.id === prev)) {
        sel.value = prev;
      }
      updateRenderButtonState();
    } catch (_) {}
  }

  function updateRenderButtonState() {
    $("btnRenderVideo").disabled = !caps.enabled || !currentSourceJobId;
  }

  async function selectSourceJob(jobId) {
    currentSourceJobId = jobId || "";
    pitchBars = [];
    currentSourceInfo = null;
    const audioEl = $("videoPreviewAudio");
    audioEl.pause();
    audioEl.removeAttribute("src");
    $("btnVideoPreviewPlay").textContent = "▶";
    $("btnVideoPreviewPlay").disabled = true;
    $("videoPreviewSeek").disabled = true;
    $("videoPreviewSeek").value = "0";
    $("videoPreviewTime").textContent = "0:00 / 0:00";

    if (!currentSourceJobId) {
      $("videoPreviewMeta").textContent = "Pick a track on the right to preview synced lyrics, Romaji, translation & pitch guide.";
      updateRenderButtonState();
      drawPreview();
      return;
    }

    try {
      const r = await fetch(apiUrl(`/api/video/source/${encodeURIComponent(currentSourceJobId)}`));
      if (!r.ok) throw new Error("Failed to load track metadata");
      const info = await r.json();
      currentSourceInfo = info;

      $("videoTitleInput").value = info.title || "";
      $("videoArtistInput").value = info.artist || "";
      $("videoLrcInput").value = info.lrc || "";
      $("videoRomajiInput").value = "";
      $("videoLrcOffset").value = String(info.lrc_offset || 0);
      $("videoOffsetVal").textContent = `${Number(info.lrc_offset || 0).toFixed(2)}s`;

      $("chkVideoPitchGuide").disabled = !info.has_pitch_guide;
      if (!info.has_pitch_guide) {
        $("chkVideoPitchGuide").checked = false;
      }

      loadPreviewAudio();
      parsePreviewCues(true);
      $("videoPreviewMeta").textContent = `${info.title}${info.artist ? " — " + info.artist : ""} · ${fmtTime(info.duration_sec || 0)}${info.lrc ? " · Lyrics loaded" : " · No saved LRC yet"}`;
      updateRenderButtonState();
      drawPreview();

      if (info.has_pitch_guide) {
        $("videoPreviewMeta").textContent += " · Loading pitch guide…";
        const pr = await fetch(apiUrl(`/api/jobs/${encodeURIComponent(currentSourceJobId)}/pitch-guide`));
        if (pr.ok) {
          const pd = await pr.json();
          if (currentSourceJobId === info.job_id) {
            pitchBars = Array.isArray(pd.bars) ? pd.bars : [];
            $("videoPreviewMeta").textContent = `${info.title}${info.artist ? " — " + info.artist : ""} · ${fmtTime(info.duration_sec || 0)} · ${pitchBars.length} pitch notes`;
            drawPreview();
          }
        }
      }
    } catch (err) {
      toast(err.message || "Could not load track info", "error");
    }
  }

  function loadPreviewAudio() {
    if (!currentSourceJobId) return;
    const mode = $("videoAudioMode").value;
    const stem = mode === "original" ? "original" : "instrumental";
    const audioEl = $("videoPreviewAudio");
    const wasPlaying = !audioEl.paused;
    const prevTime = audioEl.currentTime || 0;
    audioEl.src = apiUrl(`/api/jobs/${encodeURIComponent(currentSourceJobId)}/stems/${stem}?format=wav`);
    audioEl.onloadedmetadata = () => {
      const dur = audioEl.duration || currentSourceInfo?.duration_sec || 0;
      $("videoPreviewSeek").max = String(Math.max(1, dur));
      $("videoPreviewSeek").disabled = false;
      $("btnVideoPreviewPlay").disabled = false;
      if (prevTime > 0 && prevTime < dur) audioEl.currentTime = prevTime;
      $("videoPreviewTime").textContent = `${fmtTime(audioEl.currentTime)} / ${fmtTime(dur)}`;
      if (wasPlaying) audioEl.play().catch(() => {});
      drawPreview();
    };
  }

  // ---------- LRC + Translation + Romaji Parsing for Live Preview ----------
  function parseLocalTranslationLines(text) {
    const timed = [];
    const plain = [];
    for (const raw of String(text || "").replace(/\r\n/g, "\n").split("\n")) {
      const line = raw.trim();
      if (!line) continue;
      TS_RE.lastIndex = 0;
      const matches = [...line.matchAll(TS_RE)];
      if (matches.length) {
        const last = matches[matches.length - 1];
        const body = line.slice(last.index + last[0].length).trim();
        if (!body) continue;
        matches.forEach((m) => {
          const t = Number(m[1]) * 60 + Number(m[2]) + Number(m[3] || 0) / Math.pow(10, (m[3] || "0").length);
          timed.push([t, body]);
        });
      } else if (!META_RE.test(line)) {
        plain.push(line);
      }
    }
    timed.sort((a, b) => a[0] - b[0]);
    return { timed, plain };
  }

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const SMALL_KANA = /^[ぁぃぅぇぉゃゅょっゎァィゥェォャュョッヮー]$/;
  const SYMBOL_ONLY_RE = /^[\s♪♫♩♬🎵🎶〜～・….\-—_]+$/;

  function midiToNoteName(m) {
    return `${NOTE_NAMES[((m % 12) + 12) % 12]}${Math.floor(m / 12) - 1}`;
  }

  function splitLyricTokens(text) {
    const clean = String(text || "").trim();
    if (!clean || SYMBOL_ONLY_RE.test(clean)) return [];
    if (!JP_RE.test(clean)) return clean.split(/\s+/).filter(Boolean);
    const chars = Array.from(clean.replace(/\s+/g, ""));
    const tokens = [];
    for (const ch of chars) {
      if (SMALL_KANA.test(ch) && tokens.length) tokens[tokens.length - 1] += ch;
      else tokens.push(ch);
    }
    return tokens;
  }

  function buildPitchBarLabels(bars, cues) {
    const labels = new Map();
    if (!bars.length || !cues.length) return labels;
    for (const cue of cues) {
      const tokens = splitLyricTokens(cue.text);
      if (!tokens.length) continue;
      const matched = [];
      for (let i = 0; i < bars.length; i++) {
        const mid = 0.5 * (bars[i][0] + bars[i][1]) / 1000;
        if (mid >= cue.start - 0.15 && mid < cue.end - 0.05) matched.push(i);
      }
      if (!matched.length) continue;
      const nBars = matched.length;
      const nTok = tokens.length;
      if (nTok <= nBars) {
        for (let t = 0; t < nTok; t++) {
          const slot = Math.min(nBars - 1, Math.floor((t * nBars) / nTok));
          const bi = matched[slot];
          labels.set(bi, labels.has(bi) ? labels.get(bi) + tokens[t] : tokens[t]);
        }
      } else {
        const joiner = JP_RE.test(cue.text) ? "" : " ";
        for (let s = 0; s < nBars; s++) {
          const t0 = Math.floor((s * nTok) / nBars);
          const t1 = Math.floor(((s + 1) * nTok) / nBars);
          if (t1 > t0) labels.set(matched[s], tokens.slice(t0, t1).join(joiner));
        }
      }
    }
    return labels;
  }

  function parsePreviewCues(triggerRomaji = false) {
    const lrcText = $("videoLrcInput").value || "";
    const offset = Number($("videoLrcOffset").value || 0);
    const { timed: rTimed, plain: rPlain } = parseLocalTranslationLines($("videoRomajiInput")?.value || "");
    const { timed: tTimed, plain: tPlain } = parseLocalTranslationLines($("videoTransInput").value || "");
    const rawEntries = [];
    let headerOffset = 0;

    for (const raw of lrcText.replace(/\r\n/g, "\n").split("\n")) {
      const line = raw.trim();
      if (!line) continue;
      TS_RE.lastIndex = 0;
      const matches = [...line.matchAll(TS_RE)];
      if (!matches.length) {
        const mm = line.match(META_RE);
        if (mm && mm[1].toLowerCase() === "offset") {
          const parsed = Number(mm[2].trim());
          if (Number.isFinite(parsed)) headerOffset = parsed / 1000;
        }
        continue;
      }
      const last = matches[matches.length - 1];
      const text = line.slice(last.index + last[0].length).trim();
      matches.forEach((m) => {
        const t = Number(m[1]) * 60 + Number(m[2]) + Number(m[3] || 0) / Math.pow(10, (m[3] || "0").length);
        rawEntries.push([t, text]);
      });
    }
    rawEntries.sort((a, b) => a[0] - b[0]);

    const prevRomajiByText = {};
    previewCues.forEach((c) => { if (c.romajiAuto) prevRomajiByText[c.text] = c.romajiAuto; });

    const cues = [];
    let cIdx = 0;
    const totalOffset = offset + headerOffset;
    for (let i = 0; i < rawEntries.length; i++) {
      const [rawT, text] = rawEntries[i];
      if (!text) continue;
      const start = Math.max(0, rawT + totalOffset);
      const nextStart = i + 1 < rawEntries.length ? Math.max(start + 0.4, rawEntries[i + 1][0] + totalOffset) : start + 6;
      const end = Math.min(nextStart, start + 12);

      let romajiOverride = "";
      if (rTimed.length) {
        let best = rTimed[0];
        let bestDiff = Math.abs(best[0] - rawT);
        for (const pair of rTimed) {
          const d = Math.abs(pair[0] - rawT);
          if (d < bestDiff) { best = pair; bestDiff = d; }
        }
        if (bestDiff <= 1.2) romajiOverride = best[1];
      } else if (rPlain.length && cIdx < rPlain.length) {
        romajiOverride = rPlain[cIdx];
      }

      let translation = "";
      if (tTimed.length) {
        let best = tTimed[0];
        let bestDiff = Math.abs(best[0] - rawT);
        for (const pair of tTimed) {
          const d = Math.abs(pair[0] - rawT);
          if (d < bestDiff) { best = pair; bestDiff = d; }
        }
        if (bestDiff <= 1.2) translation = best[1];
      } else if (tPlain.length && cIdx < tPlain.length) {
        translation = tPlain[cIdx];
      }

      const romajiAuto = prevRomajiByText[text] || "";
      cues.push({
        start,
        end,
        text,
        romajiAuto,
        romaji: romajiOverride || romajiAuto,
        translation,
      });
      cIdx++;
    }
    previewCues = cues;

    if (triggerRomaji) {
      clearTimeout(romanizeTimer);
      romanizeTimer = setTimeout(fetchPreviewRomaji, 350);
    }
    drawPreview();
  }

  async function fetchPreviewRomaji() {
    if (!$("chkVideoRomaji").checked) return;
    const jpLines = [...new Set(previewCues.filter((c) => JP_RE.test(c.text) && !c.romajiAuto).map((c) => c.text))];
    if (!jpLines.length) return;
    try {
      const r = await fetch(apiUrl("/api/lyrics/romanize"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lines: jpLines.slice(0, 250) }),
      });
      if (!r.ok) return;
      const data = await r.json();
      const map = {};
      jpLines.slice(0, 250).forEach((orig, idx) => { map[orig] = (data.lines || [])[idx] || ""; });
      previewCues.forEach((c) => {
        if (map[c.text]) {
          c.romajiAuto = map[c.text];
          if (!c.romaji) c.romaji = c.romajiAuto;
        }
      });
      drawPreview();
    } catch (_) {}
  }

  // ---------- Live Canvas Frame Renderer ----------
  function updateCanvasAspect() {
    const fmt = $("videoFormatSelect").value;
    const canvas = $("videoPreviewCanvas");
    const badge = $("videoFormatBadge");
    if (fmt === "shorts_1080x1920") {
      canvas.width = 432;
      canvas.height = 768;
      badge.textContent = "9:16 · Shorts";
    } else if (fmt === "youtube_720p") {
      canvas.width = 800;
      canvas.height = 450;
      badge.textContent = "16:9 · 720p";
    } else {
      canvas.width = 960;
      canvas.height = 540;
      badge.textContent = "16:9 · 1080p";
    }
  }

  function drawPreview() {
    const canvas = $("videoPreviewCanvas");
    const g = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    const isPortrait = h > w;
    const scale = isPortrait ? w / 1080 : h / 1080;
    const theme = themeMap[activeThemeId] || FALLBACK_THEMES[0];
    const audioEl = $("videoPreviewAudio");
    const dur = audioEl.duration || currentSourceInfo?.duration_sec || 0;
    const t = Number(audioEl.currentTime || $("videoPreviewSeek").value || 0);

    // 1. Background (custom image or theme gradient)
    g.save();
    if (bgImageEl && bgImageEl.complete && bgImageEl.naturalWidth > 0) {
      const blurPx = Math.round(Number($("videoBgBlur").value || 0) * scale);
      const dim = Number($("videoBgDim").value || 0) / 100;
      const ir = bgImageEl.naturalWidth / bgImageEl.naturalHeight;
      const cr = w / h;
      let dw = w, dh = h, dx = 0, dy = 0;
      if (ir > cr) { dw = h * ir; dx = (w - dw) / 2; }
      else { dh = w / ir; dy = (h - dh) / 2; }
      if (blurPx > 0) g.filter = `blur(${blurPx}px)`;
      g.drawImage(bgImageEl, dx - blurPx, dy - blurPx, dw + blurPx * 2, dh + blurPx * 2);
      g.filter = "none";
      if (dim > 0) {
        g.fillStyle = `rgba(0,0,0,${dim})`;
        g.fillRect(0, 0, w, h);
      }
    } else {
      const grad = g.createLinearGradient(0, 0, w * 0.25, h);
      grad.addColorStop(0, theme.bg_top);
      grad.addColorStop(0.5, theme.bg_mid);
      grad.addColorStop(1, theme.bg_bottom);
      g.fillStyle = grad;
      g.fillRect(0, 0, w, h);

      const ga = g.createRadialGradient(w * 0.22, h * 0.28, 4, w * 0.22, h * 0.28, w * 0.42);
      ga.addColorStop(0, theme.glow_a + "44");
      ga.addColorStop(1, "transparent");
      g.fillStyle = ga;
      g.fillRect(0, 0, w, h);

      const gb = g.createRadialGradient(w * 0.8, h * 0.72, 4, w * 0.8, h * 0.72, w * 0.45);
      gb.addColorStop(0, theme.glow_b + "40");
      gb.addColorStop(1, "transparent");
      g.fillStyle = gb;
      g.fillRect(0, 0, w, h);
    }
    // Vignette
    const vig = g.createRadialGradient(w / 2, h / 2, w * 0.2, w / 2, h / 2, Math.max(w, h) * 0.72);
    vig.addColorStop(0, "transparent");
    vig.addColorStop(1, "rgba(0,0,0,0.42)");
    g.fillStyle = vig;
    g.fillRect(0, 0, w, h);
    g.restore();

    const font = `"${$("videoFontSelect").value}", "Meiryo", "Noto Sans JP", sans-serif`;
    const showPitch = $("chkVideoPitchGuide").checked && pitchBars.length > 0;
    const showRomaji = $("chkVideoRomaji").checked;
    const showPrevNext = $("chkVideoPrevNext").checked;
    const showTitleCard = $("chkVideoTitleCard").checked;
    const showCountdown = $("chkVideoCountdown").checked;
    const hasVis = $("videoVisualizerSelect").value !== "none";
    const keyShift = Number($("videoKeyShift").value || 0);
    const title = $("videoTitleInput").value.trim() || "Song Title";
    const artist = $("videoArtistInput").value.trim();
    const channel = $("videoChannelInput").value.trim();

    // 2. Local AI Studio / JOYSOUND-style pitch guide ribbon with note axis & syllables
    if (showPitch) {
      const mx = w * (isPortrait ? 0.04 : 0.045);
      const axisW = w * (isPortrait ? 0.055 : 0.036);
      const bw = w - mx * 2;
      const trackX = mx + axisW;
      const trackW = bw - axisW;
      const bh = h * (isPortrait ? 0.15 : 0.21);
      const by = h * (isPortrait ? 0.09 : 0.082);
      const padTop = bh * 0.10;
      const padBot = bh * 0.21;
      const innerH = Math.max(20, bh - padTop - padBot);
      const barH = Math.max(5, bh * 0.082);

      g.fillStyle = "rgba(9, 13, 24, 0.72)";
      g.fillRect(mx, by, bw, bh);
      g.fillStyle = theme.accent + "88";
      g.fillRect(mx, by, bw, 1.5);
      g.fillRect(mx, by + bh - 1.5, bw, 1.5);

      const winSec = isPortrait ? 4.2 : 5.6;
      const phFrac = 0.22;
      const phX = trackX + trackW * phFrac;
      const pxPerSec = trackW / winSec;
      const tMin = t - winSec * phFrac - 0.5;
      const tMax = t + winSec * (1 - phFrac) + 0.5;

      const sampleMidis = pitchBars.slice(0, 800).map((b) => Number(b[2]) + keyShift);
      let pLow = Math.floor(Math.min(...sampleMidis)) - 1.5;
      let pHigh = Math.ceil(Math.max(...sampleMidis)) + 1.5;
      if (pHigh - pLow < 12) {
        const c = 0.5 * (pLow + pHigh);
        pLow = c - 6;
        pHigh = c + 6;
      }
      const midiToY = (mVal) => by + padTop + (1 - Math.max(0, Math.min(1, (mVal - pLow) / (pHigh - pLow)))) * innerH;

      // Left note axis + C/F staff lines
      const noteFs = Math.max(9, Math.round(bh * 0.088));
      g.font = `700 ${noteFs}px ui-monospace, Consolas, monospace`;
      g.textAlign = "right";
      g.textBaseline = "middle";
      for (let m = Math.ceil(pLow); m <= Math.floor(pHigh); m++) {
        const isC = ((m % 12) + 12) % 12 === 0;
        const isF = ((m % 12) + 12) % 12 === 5;
        if (!isC && !isF && m % 3 !== 0) continue;
        const ly = midiToY(m);
        g.strokeStyle = isC ? theme.accent + "55" : "rgba(255,255,255,0.10)";
        g.lineWidth = isC ? 1.2 : 0.7;
        g.beginPath();
        g.moveTo(trackX, ly);
        g.lineTo(mx + bw, ly);
        g.stroke();
        if (isC || isF) {
          g.fillStyle = isC ? theme.accent : "rgba(203,213,225,0.65)";
          g.fillText(midiToNoteName(m), trackX - 5, ly);
        }
      }

      const barLabels = buildPitchBarLabels(pitchBars, previewCues);
      const sylFs = Math.max(10, Math.round(bh * 0.125));

      g.save();
      g.beginPath();
      g.rect(trackX, by, trackW, bh);
      g.clip();

      // Vertical phrase markers
      g.strokeStyle = "rgba(255,255,255,0.18)";
      g.lineWidth = 1;
      for (const cue of previewCues) {
        if (cue.start < tMin || cue.start > tMax) continue;
        const lx = phX + (cue.start - t) * pxPerSec;
        g.beginPath();
        g.moveTo(lx, by);
        g.lineTo(lx, by + bh);
        g.stroke();
      }

      for (let bi = 0; bi < pitchBars.length; bi++) {
        const b = pitchBars[bi];
        const s = b[0] / 1000;
        const e = b[1] / 1000;
        if (e < tMin || s > tMax) continue;
        const midi = Math.max(pLow, Math.min(pHigh, Number(b[2]) + keyShift));
        const yCenter = midiToY(midi);
        const yTop = yCenter - barH / 2;
        const xPx = phX + (s - t) * pxPerSec;
        const wPx = Math.max(5, (e - s) * pxPerSec);
        const active = t >= s && t <= e;
        const passed = e < t;
        g.fillStyle = active ? theme.pitch_active : passed ? theme.pitch_bar + "55" : theme.pitch_bar;
        g.fillRect(xPx, yTop, wPx, barH);

        const lbl = barLabels.get(bi);
        if (lbl) {
          g.font = `${active ? "700" : "600"} ${active ? sylFs + 1 : sylFs}px ${font}`;
          g.textAlign = "left";
          g.textBaseline = "top";
          g.lineWidth = 2;
          g.strokeStyle = "rgba(0,0,0,0.85)";
          g.strokeText(lbl, xPx, yTop + barH + 2);
          g.fillStyle = active ? theme.pitch_active : passed ? "rgba(148,163,184,0.6)" : "#f8fafc";
          g.fillText(lbl, xPx, yTop + barH + 2);
        }
      }
      g.restore();

      g.fillStyle = "rgba(255,255,255,0.9)";
      g.fillRect(phX - 1.5, by, 3, bh);
    }

    // 3. Corner watermark & song badge
    g.textBaseline = "top";
    if (channel) {
      g.font = `600 ${Math.max(11, Math.round(24 * scale))}px ${font}`;
      g.textAlign = "right";
      g.fillStyle = "rgba(255,255,255,0.62)";
      g.fillText(channel, w - w * 0.04, h * 0.028);
    }

    const firstStart = previewCues.length ? previewCues[0].start : 6;
    const showCenterIntro = showTitleCard && firstStart >= 3.2;
    const introEnd = showCenterIntro ? Math.min(5.5, firstStart - 0.35) : 0;
    const showIntroNow = showCenterIntro && t < introEnd;
    if (showTitleCard && !showIntroNow && title) {
      g.font = `700 ${Math.max(11, Math.round(26 * scale))}px ${font}`;
      g.textAlign = "left";
      g.fillStyle = "rgba(255,255,255,0.75)";
      g.fillText(artist ? `${title}  —  ${artist}` : title, w * 0.04, h * 0.028);
    }

    // 4. Active / Intro text (big TV-karaoke scale with auto-fit!)
    const userScale = Number($("videoLyricScale")?.value || 1.0);
    const lscale = scale * userScale;
    const cx = w / 2;
    g.textAlign = "center";
    g.textBaseline = "middle";

    let activeIdx = previewCues.findIndex((c) => t >= c.start && t <= c.end);
    if (activeIdx === -1 && !showIntroNow && previewCues.length && t === 0) {
      activeIdx = 0;
    }

    const hasTrans = previewCues.some((c) => c.translation);
    let yCenter = showPitch
      ? h * (isPortrait ? 0.48 : hasTrans ? 0.50 : 0.54)
      : h * (isPortrait ? 0.45 : hasTrans ? 0.45 : 0.49);
    if (hasVis) yCenter = Math.min(yCenter, h * (hasTrans ? 0.52 : 0.56));

    const fsAct = Math.round((isPortrait ? 92 : 124) * lscale);
    const fsRom = Math.round((isPortrait ? 48 : 62) * lscale);
    const fsTrans = Math.round((isPortrait ? 40 : 52) * lscale);
    const fsDim = Math.round((isPortrait ? 44 : 58) * lscale);
    const maxW = w * (isPortrait ? 0.92 : 0.94);

    if (showIntroNow && title) {
      g.font = `700 ${Math.round((isPortrait ? 72 : 86) * scale)}px ${font}`;
      g.lineWidth = Math.max(2, 6 * scale);
      g.strokeStyle = "rgba(0,0,0,0.7)";
      g.strokeText(title, cx, h * (showPitch ? 0.50 : 0.45), maxW);
      g.fillStyle = theme.text_primary;
      g.fillText(title, cx, h * (showPitch ? 0.50 : 0.45), maxW);
      if (artist) {
        g.font = `500 ${Math.round((isPortrait ? 38 : 46) * scale)}px ${font}`;
        g.fillStyle = theme.accent;
        g.fillText(artist, cx, h * (showPitch ? 0.59 : 0.55), maxW);
      }
    } else if (activeIdx >= 0) {
      const cue = previewCues[activeIdx];
      if (showPrevNext && activeIdx > 0) {
        g.font = `500 ${fsDim}px ${font}`;
        g.fillStyle = theme.text_dim + "cc";
        g.fillText(previewCues[activeIdx - 1].text, cx, yCenter - fsAct * 1.12, maxW);
      }

      // Active line with simulated karaoke sweep fill
      g.font = `700 ${fsAct}px ${font}`;
      g.lineWidth = Math.max(2, 6 * lscale);
      g.strokeStyle = "rgba(0,0,0,0.8)";
      g.strokeText(cue.text, cx, yCenter, maxW);
      g.fillStyle = theme.text_primary;
      g.fillText(cue.text, cx, yCenter, maxW);

      if ($("videoKaraokeStyle").value === "sweep") {
        // Match Local AI Studio's JOYSOUND sweep timing: span the full line duration (capped at 10s)
        const durCue = Math.max(0.4, Math.min(cue.end - cue.start, 10.0));
        const frac = t === 0 && audioEl.paused ? 0.45 : Math.max(0, Math.min(1, (t - cue.start) / durCue));
        const textW = Math.min(maxW, g.measureText(cue.text).width);
        g.save();
        g.beginPath();
        g.rect(cx - textW / 2, yCenter - fsAct, textW * frac, fsAct * 2);
        g.clip();
        g.fillStyle = theme.accent;
        g.fillText(cue.text, cx, yCenter, maxW);
        g.restore();
      }

      const yRom = yCenter + fsAct * 0.78;
      if (showRomaji && cue.romaji) {
        g.font = `700 ${fsRom}px ${font}`;
        g.lineWidth = Math.max(1.5, 4 * lscale);
        g.strokeText(cue.romaji, cx, yRom, maxW);
        g.fillStyle = theme.text_romaji;
        g.fillText(cue.romaji, cx, yRom, maxW);
      }

      const yTr = showRomaji ? yRom + fsRom * 1.18 : yRom;
      if (cue.translation) {
        g.font = `italic 500 ${fsTrans}px ${font}`;
        g.lineWidth = Math.max(1.5, 3.2 * lscale);
        g.strokeText(cue.translation, cx, yTr, maxW);
        g.fillStyle = "rgba(248,250,252,0.86)";
        g.fillText(cue.translation, cx, yTr, maxW);
      }

      if (showPrevNext && activeIdx + 1 < previewCues.length) {
        let yNext = yCenter + fsAct * 1.12;
        if (showRomaji && hasTrans) yNext = yTr + fsTrans * 1.40;
        else if (showRomaji) yNext = yRom + fsRom * 1.38;
        else if (hasTrans) yNext = yTr + fsTrans * 1.40;
        g.font = `500 ${fsDim}px ${font}`;
        g.fillStyle = theme.text_dim + "cc";
        g.fillText(previewCues[activeIdx + 1].text, cx, yNext, maxW);
      }
    } else if (showCountdown && previewCues.length) {
      const nextCue = previewCues.find((c) => c.start > t && c.start - t <= 3.1);
      if (nextCue) {
        const rem = Math.ceil(nextCue.start - t);
        const dots = rem >= 3 ? "●   ●   ●" : rem === 2 ? "●   ●" : "●";
        g.font = `700 ${Math.round(fsDim * 1.15)}px ${font}`;
        g.fillStyle = theme.accent;
        g.fillText(dots, cx, yCenter - fsAct * 0.92);
      }
    } else if (!previewCues.length && !showIntroNow) {
      g.font = `500 ${Math.round(36 * scale)}px ${font}`;
      g.fillStyle = "rgba(148,163,184,0.65)";
      g.fillText("Paste or import timed .LRC lyrics to preview", cx, yCenter);
    }

    // 5. Visualizer strip below bigger lyrics (matches exact ffmpeg placement)
    const vis = $("videoVisualizerSelect").value;
    if (vis !== "none") {
      const vw = w * (isPortrait ? 0.86 : 0.78);
      const vh = h * (isPortrait ? 0.07 : 0.085);
      const vx = (w - vw) / 2;
      const vy = h * (isPortrait ? 0.87 : 0.89);
      if (vis === "bars") {
        const nBars = 42;
        const step = vw / nBars;
        g.fillStyle = theme.vis_color + "cc";
        for (let i = 0; i < nBars; i++) {
          const amp = 0.2 + 0.75 * Math.abs(Math.sin(t * 4.5 + i * 0.42)) * (0.5 + 0.5 * Math.cos(i * 0.18));
          const bh = vh * amp;
          g.fillRect(vx + i * step + 1, vy + vh - bh, Math.max(2, step - 3), bh);
        }
      } else {
        g.strokeStyle = theme.vis_color + "cc";
        g.lineWidth = Math.max(1.5, 3 * scale);
        g.beginPath();
        for (let x = 0; x <= vw; x += 6) {
          const norm = x / vw;
          const env = Math.sin(norm * Math.PI);
          const wave = Math.sin(norm * 24 + t * 8) * Math.cos(norm * 9 - t * 3);
          const yy = vy + vh / 2 + wave * (vh * 0.42) * env;
          if (x === 0) g.moveTo(vx + x, yy);
          else g.lineTo(vx + x, yy);
        }
        g.stroke();
      }
    }

    if (dur > 0) {
      $("videoPreviewTime").textContent = `${fmtTime(t)} / ${fmtTime(dur)}`;
    }
  }

  function startPreviewLoop() {
    cancelAnimationFrame(previewRafId);
    const tick = () => {
      const audioEl = $("videoPreviewAudio");
      if (!audioEl.paused) {
        $("videoPreviewSeek").value = String(audioEl.currentTime);
        drawPreview();
        previewRafId = requestAnimationFrame(tick);
      }
    };
    previewRafId = requestAnimationFrame(tick);
  }

  // ---------- Event Wiring ----------
  $("videoSourceJob").addEventListener("change", (e) => selectSourceJob(e.target.value));
  $("btnVideoRefreshSources").addEventListener("click", () => {
    loadSourceJobs();
    toast("Library synced");
  });
  $("videoAudioMode").addEventListener("change", () => {
    $("videoGuideVocalRow").classList.toggle("hidden", $("videoAudioMode").value !== "guide_mix");
    loadPreviewAudio();
  });
  $("videoGuideVocalPct").addEventListener("input", (e) => {
    $("videoGuideVocalVal").textContent = `${e.target.value}%`;
  });
  $("videoFormatSelect").addEventListener("change", () => {
    updateCanvasAspect();
    drawPreview();
  });
  $("videoFontSelect").addEventListener("change", drawPreview);
  $("videoVisualizerSelect").addEventListener("change", drawPreview);
  $("videoKaraokeStyle").addEventListener("change", drawPreview);
  $("videoKeyShift").addEventListener("change", drawPreview);
  $("videoTitleInput").addEventListener("input", drawPreview);
  $("videoArtistInput").addEventListener("input", drawPreview);
  ["chkVideoPitchGuide", "chkVideoRomaji", "chkVideoPrevNext", "chkVideoTitleCard", "chkVideoCountdown"].forEach((id) => {
    $(id).addEventListener("change", () => {
      if (id === "chkVideoRomaji") fetchPreviewRomaji();
      drawPreview();
    });
  });

  $("videoLrcInput").addEventListener("input", () => parsePreviewCues(true));
  $("videoRomajiInput").addEventListener("input", () => parsePreviewCues(false));
  $("videoTransInput").addEventListener("input", () => parsePreviewCues(false));
  $("videoLyricScale").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    const lbl = v <= 0.8 ? "Compact" : v <= 0.95 ? "Large" : v <= 1.1 ? "XL" : v <= 1.3 ? "TV XXL" : "MAX";
    $("videoLyricScaleVal").textContent = `${v.toFixed(2)}× (${lbl})`;
    drawPreview();
  });
  $("btnAutoFillRomaji").addEventListener("click", async () => {
    const lrcLines = ($("videoLrcInput").value || "").replace(/\r\n/g, "\n").split("\n");
    const timed = [];
    for (const raw of lrcLines) {
      const line = raw.trim();
      if (!line) continue;
      TS_RE.lastIndex = 0;
      const matches = [...line.matchAll(TS_RE)];
      if (!matches.length) continue;
      const last = matches[matches.length - 1];
      const text = line.slice(last.index + last[0].length).trim();
      const tsPrefix = line.slice(0, last.index + last[0].length);
      if (text) timed.push({ tsPrefix, text });
    }
    if (!timed.length) {
      toast("Add synced .LRC lyrics first", "error");
      return;
    }
    try {
      const r = await fetch(apiUrl("/api/lyrics/romanize"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lines: timed.map((x) => x.text) }),
      });
      if (!r.ok) throw new Error("Romanization failed");
      const data = await r.json();
      const romLines = data.lines || [];
      $("videoRomajiInput").value = timed
        .map((x, i) => `${x.tsPrefix} ${romLines[i] || ""}`.trimEnd())
        .join("\n");
      parsePreviewCues(false);
      toast(`Filled Romaji using ${data.engine || "auto"} — edit any line freely!`, "success");
    } catch (err) {
      toast(err.message || "Could not auto-fill Romaji", "error");
    }
  });
  $("videoLrcOffset").addEventListener("input", (e) => {
    $("videoOffsetVal").textContent = `${Number(e.target.value).toFixed(2)}s`;
    parsePreviewCues(false);
  });

  $("videoLrcFileInput").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    $("videoLrcInput").value = await f.text();
    parsePreviewCues(true);
    toast(`Loaded ${f.name}`, "success");
    e.target.value = "";
  });
  $("videoTransFileInput").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    $("videoTransInput").value = await f.text();
    parsePreviewCues(false);
    toast(`Loaded translation ${f.name}`, "success");
    e.target.value = "";
  });

  $("videoBgInput").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (bgObjectUrl) URL.revokeObjectURL(bgObjectUrl);
    bgFile = f;
    bgObjectUrl = URL.createObjectURL(f);
    $("videoBgLabel").textContent = f.name;
    $("btnClearVideoBg").classList.remove("hidden");
    $("videoBgAdjustRow").classList.remove("hidden");
    if (f.type.startsWith("image/")) {
      const img = new Image();
      img.onload = () => { bgImageEl = img; drawPreview(); };
      img.src = bgObjectUrl;
    } else {
      bgImageEl = null;
      drawPreview();
      toast("Video loop background selected (applied during render)", "success");
    }
  });
  $("btnClearVideoBg").addEventListener("click", () => {
    bgFile = null;
    bgImageEl = null;
    if (bgObjectUrl) URL.revokeObjectURL(bgObjectUrl);
    bgObjectUrl = "";
    $("videoBgInput").value = "";
    $("videoBgLabel").textContent = "Upload Image / MP4 Loop";
    $("btnClearVideoBg").classList.add("hidden");
    $("videoBgAdjustRow").classList.add("hidden");
    drawPreview();
  });
  $("videoBgBlur").addEventListener("input", (e) => {
    $("videoBgBlurVal").textContent = e.target.value;
    drawPreview();
  });
  $("videoBgDim").addEventListener("input", (e) => {
    $("videoBgDimVal").textContent = `${e.target.value}%`;
    drawPreview();
  });

  $("btnVideoPreviewPlay").addEventListener("click", () => {
    const audioEl = $("videoPreviewAudio");
    if (!audioEl.src) return;
    if (audioEl.paused) {
      audioEl.play().then(() => {
        $("btnVideoPreviewPlay").textContent = "❚❚";
        startPreviewLoop();
      }).catch(() => {});
    } else {
      audioEl.pause();
      $("btnVideoPreviewPlay").textContent = "▶";
    }
  });
  $("videoPreviewAudio").addEventListener("ended", () => {
    $("btnVideoPreviewPlay").textContent = "▶";
  });
  $("videoPreviewSeek").addEventListener("input", (e) => {
    const audioEl = $("videoPreviewAudio");
    const val = Number(e.target.value);
    if (audioEl.readyState >= 1) audioEl.currentTime = val;
    drawPreview();
  });

  // One-click channel presets
  $("btnVideoPresetKaraoke").addEventListener("click", () => {
    $("btnVideoPresetKaraoke").classList.add("active");
    $("btnVideoPresetLyric").classList.remove("active");
    $("videoAudioMode").value = "instrumental";
    $("videoGuideVocalRow").classList.add("hidden");
    $("videoKaraokeStyle").value = "sweep";
    $("chkVideoPitchGuide").checked = Boolean(currentSourceInfo ? currentSourceInfo.has_pitch_guide : true);
    $("chkVideoCountdown").checked = true;
    $("chkVideoPrevNext").checked = true;
    $("chkVideoRomaji").checked = true;
    loadPreviewAudio();
    drawPreview();
  });
  $("btnVideoPresetLyric").addEventListener("click", () => {
    $("btnVideoPresetLyric").classList.add("active");
    $("btnVideoPresetKaraoke").classList.remove("active");
    $("videoAudioMode").value = "original";
    $("videoGuideVocalRow").classList.add("hidden");
    $("videoKaraokeStyle").value = "highlight";
    $("chkVideoPitchGuide").checked = false;
    $("chkVideoCountdown").checked = false;
    $("chkVideoPrevNext").checked = true;
    $("chkVideoRomaji").checked = true;
    loadPreviewAudio();
    drawPreview();
  });

  // ---------- Render Video ----------
  $("btnRenderVideo").addEventListener("click", async () => {
    if (!currentSourceJobId) return;
    window.RukaNotify?.requestPermission();
    const fd = new FormData();
    fd.append("job_id", currentSourceJobId);
    fd.append("title", $("videoTitleInput").value.trim());
    fd.append("artist", $("videoArtistInput").value.trim());
    fd.append("channel_name", $("videoChannelInput").value.trim());
    fd.append("lrc_text", $("videoLrcInput").value);
    fd.append("romaji_text", $("videoRomajiInput").value);
    fd.append("translation_text", $("videoTransInput").value);
    fd.append("lrc_offset", $("videoLrcOffset").value);
    fd.append("audio_mode", $("videoAudioMode").value);
    fd.append("guide_vocal_pct", $("videoGuideVocalPct").value);
    fd.append("key_shift", $("videoKeyShift").value);
    fd.append("format_id", $("videoFormatSelect").value);
    fd.append("fps", $("videoFpsSelect").value);
    fd.append("theme_id", activeThemeId);
    fd.append("font_name", $("videoFontSelect").value);
    fd.append("karaoke_style", $("videoKaraokeStyle").value);
    fd.append("visualizer", $("videoVisualizerSelect").value);
    fd.append("lyric_scale", $("videoLyricScale").value);
    fd.append("show_romaji", $("chkVideoRomaji").checked ? "true" : "false");
    fd.append("show_prev_next", $("chkVideoPrevNext").checked ? "true" : "false");
    fd.append("show_title_card", $("chkVideoTitleCard").checked ? "true" : "false");
    fd.append("show_countdown", $("chkVideoCountdown").checked ? "true" : "false");
    fd.append("show_pitch_guide", $("chkVideoPitchGuide").checked ? "true" : "false");
    fd.append("bg_blur", $("videoBgBlur").value);
    fd.append("bg_dim", String(Number($("videoBgDim").value) / 100));
    if (bgFile) fd.append("bg_file", bgFile);

    $("btnRenderVideo").disabled = true;
    $("videoRenderProgressWrap").classList.remove("hidden");
    $("videoRenderProgressText").textContent = "Starting render…";
    $("videoRenderProgressPct").textContent = "2%";
    $("videoRenderProgressFill").style.width = "2%";

    try {
      const r = await fetch(apiUrl("/api/video/render"), { method: "POST", body: fd });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Render failed to start");
      toast("Rendering YouTube MP4…", "success");
      pollVideoJob(data.id);
      loadRenderedVideos();
    } catch (err) {
      toast(err.message, "error");
      $("videoRenderProgressWrap").classList.add("hidden");
      updateRenderButtonState();
    }
  });

  function pollVideoJob(videoId) {
    clearInterval(videoPollTimer);
    videoPollTimer = setInterval(async () => {
      try {
        const r = await fetch(apiUrl(`/api/video/jobs/${encodeURIComponent(videoId)}`));
        if (!r.ok) return;
        const job = await r.json();
        $("videoRenderProgressText").textContent = job.message || job.status;
        $("videoRenderProgressPct").textContent = `${job.progress || 0}%`;
        $("videoRenderProgressFill").style.width = `${job.progress || 0}%`;
        if (job.status === "completed") {
          clearInterval(videoPollTimer);
          toast(`Video ready: ${job.title}`, "success");
          window.RukaNotify?.send("YouTube MP4 Ready", `${job.title} — ${job.message || "Done!"}`, true);
          updateRenderButtonState();
          await loadRenderedVideos();
        } else if (job.status === "failed") {
          clearInterval(videoPollTimer);
          toast(job.error || "Render failed", "error");
          window.RukaNotify?.send("Video Render Failed", `${job.title}: ${job.error || "Error"}`, false);
          $("videoRenderProgressText").textContent = `Failed: ${job.error || "Unknown error"}`;
          updateRenderButtonState();
          loadRenderedVideos();
        }
      } catch (_) {}
    }, 1000);
  }

  // ---------- Rendered Videos Library ----------
  async function loadRenderedVideos() {
    try {
      const r = await fetch(apiUrl("/api/video/jobs"));
      if (!r.ok) return;
      const data = await r.json();
      renderedVideos = data.videos || [];
      const wrap = $("renderedVideosList");
      if (!renderedVideos.length) {
        wrap.innerHTML = `<p class="muted small">No rendered videos yet.</p>`;
        return;
      }

      wrap.innerHTML = renderedVideos
        .map((v) => {
          const dotCls = v.status === "completed" ? "ok" : v.status === "failed" ? "warn" : "live";
          const resLabel = v.width && v.height ? `${v.height}p` : "";
          const metaParts = [resLabel, `${v.fps}fps`, fmtBytes(v.file_size_bytes)].filter(Boolean).join(" · ");
          return `
            <div class="video-list-row" title="${esc(v.message || "")}">
              <span class="row-dot ${dotCls}"></span>
              <span class="video-list-title">${esc(v.title)}${v.artist ? ` <span class="muted">— ${esc(v.artist)}</span>` : ""}</span>
              <span class="video-list-meta mono">${esc(v.status === "completed" ? metaParts : (v.message || v.status))}</span>
              <div class="video-list-actions">
                ${
                  v.status === "completed"
                    ? `
                      <button class="btn btn-primary btn-xs" type="button" data-play-video="${esc(v.id)}" title="Watch video">▶</button>
                      <a class="btn btn-secondary btn-xs" download href="${esc(apiUrl(`/api/video/jobs/${encodeURIComponent(v.id)}/file/mp4?download=true`))}" title="Download MP4">MP4</a>
                      <a class="btn btn-ghost btn-xs" download href="${esc(apiUrl(`/api/video/jobs/${encodeURIComponent(v.id)}/file/srt?download=true`))}" title="Download SRT captions">SRT</a>
                      <a class="btn btn-ghost btn-xs" download href="${esc(apiUrl(`/api/video/jobs/${encodeURIComponent(v.id)}/file/ass?download=true`))}" title="Download ASS subtitles">ASS</a>
                      ${v.files?.thumbnail ? `<a class="btn btn-ghost btn-xs" download href="${esc(apiUrl(`/api/video/jobs/${encodeURIComponent(v.id)}/file/thumbnail?download=true`))}" title="Download Thumbnail">JPG</a>` : ""}
                      ${v.youtube_meta ? `<button class="btn btn-ghost btn-xs" type="button" data-meta-video="${esc(v.id)}" title="Copy YouTube Title/Description/Tags">Info</button>` : ""}
                    `
                    : ""
                }
                <button class="btn btn-ghost btn-xs" type="button" data-del-video="${esc(v.id)}" title="Delete">✕</button>
              </div>
            </div>
          `;
        })
        .join("");

      wrap.querySelectorAll("[data-play-video]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const rec = renderedVideos.find((x) => x.id === btn.dataset.playVideo);
          if (!rec) return;
          $("videoPlayerTitle").textContent = `${rec.title}${rec.artist ? " — " + rec.artist : ""}`;
          $("videoRenderedPlayer").src = apiUrl(`/api/video/jobs/${encodeURIComponent(rec.id)}/file/mp4`);
          $("videoPlayerModal").classList.remove("hidden");
          $("videoRenderedPlayer").play().catch(() => {});
        });
      });

      wrap.querySelectorAll("[data-meta-video]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const rec = renderedVideos.find((x) => x.id === btn.dataset.metaVideo);
          if (!rec?.youtube_meta) return;
          $("metaTitleOut").value = rec.youtube_meta.title || "";
          $("metaDescOut").value = rec.youtube_meta.description || "";
          $("metaTagsOut").value = rec.youtube_meta.tags_csv || "";
          $("videoMetaDrawer").classList.remove("hidden");
        });
      });

      wrap.querySelectorAll("[data-del-video]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = btn.dataset.delVideo;
          await fetch(apiUrl(`/api/video/jobs/${encodeURIComponent(id)}`), { method: "DELETE" });
          loadRenderedVideos();
          toast("Rendered video deleted");
        });
      });
    } catch (_) {}
  }

  $("btnRefreshVideos").addEventListener("click", loadRenderedVideos);
  $("btnCloseVideoPlayer").addEventListener("click", () => {
    $("videoRenderedPlayer").pause();
    $("videoRenderedPlayer").removeAttribute("src");
    $("videoPlayerModal").classList.add("hidden");
  });
  $("btnCloseVideoMeta").addEventListener("click", () => {
    $("videoMetaDrawer").classList.add("hidden");
  });

  function copyField(inputId, label) {
    const val = $(inputId).value;
    navigator.clipboard?.writeText(val).then(
      () => toast(`${label} copied!`, "success"),
      () => toast("Could not copy automatically", "error")
    );
  }
  $("btnCopyMetaTitle").addEventListener("click", () => copyField("metaTitleOut", "YouTube Title"));
  $("btnCopyMetaDesc").addEventListener("click", () => copyField("metaDescOut", "Description"));
  $("btnCopyMetaTags").addEventListener("click", () => copyField("metaTagsOut", "Tags"));

  // Sync source tracks whenever user opens the Lyrics Video tab
  document.querySelectorAll('.tab-btn[data-tab="video"]').forEach((btn) => {
    btn.addEventListener("click", () => {
      loadSourceJobs();
      loadRenderedVideos();
      drawPreview();
    });
  });

  initVideoStudio();
})();
