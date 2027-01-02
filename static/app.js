(() => {
  "use strict";

  // ---------- Helpers ----------
  const $ = (id) => document.getElementById(id);

  // Remote AI Backend URL (allows Vercel frontend to connect to local GPU via Cloudflare Tunnel)
  function normalizeBackendUrl(raw) {
    const val = String(raw || "").trim().replace(/\/+$/, "");
    if (!val) return "";
    if (!/^https?:\/\//i.test(val)) return `https://${val}`;
    return val;
  }

  let backendBaseUrl = (() => {
    try {
      const qs = new URLSearchParams(window.location.search).get("backend");
      if (qs) {
        const cleaned = normalizeBackendUrl(qs);
        localStorage.setItem("ruka_backend_url", cleaned);
        return cleaned;
      }
      return normalizeBackendUrl(localStorage.getItem("ruka_backend_url") || "");
    } catch (_) {
      return "";
    }
  })();

  function apiUrl(path) {
    return backendBaseUrl ? `${backendBaseUrl}${path}` : path;
  }

  const _nativeFetch = window.fetch.bind(window);
  function fetch(input, init) {
    const url = typeof input === "string" ? input : input?.url || "";
    if (backendBaseUrl && backendBaseUrl.includes("ngrok") && url.startsWith(backendBaseUrl)) {
      const nextInit = { ...(init || {}) };
      const headers = new Headers(nextInit.headers || undefined);
      headers.set("ngrok-skip-browser-warning", "true");
      nextInit.headers = headers;
      return _nativeFetch(input, nextInit);
    }
    return _nativeFetch(input, init);
  }

  async function readJsonSafe(res) {
    const raw = await res.text();
    const ct = res.headers.get("content-type") || "";
    const looksHtml = raw.trimStart().startsWith("<") || ct.includes("text/html");
    if (looksHtml) {
      throw new Error(
        `Server mengembalikan halaman HTML (HTTP ${res.status}), bukan JSON. ` +
        `Pastikan backend GPU Colab/lokal masih berjalan & sudah di-update (jalankan ulang Cell 1 & Cell 4 di Colab).`
      );
    }
    try {
      return raw ? JSON.parse(raw) : {};
    } catch (_) {
      throw new Error(`Respons server tidak valid (HTTP ${res.status}): ${raw.slice(0, 120)}`);
    }
  }
  const fmtTime = (sec) => {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  };

  let toastTimer = null;
  function toast(message, type = "") {
    const el = $("toast");
    el.textContent = message;
    el.className = `toast ${type}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function safeUrl(raw) {
    const val = String(raw || "").trim();
    if (!val) return "#";
    try {
      const u = new URL(val, window.location.origin);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : "#";
    } catch (_) {
      return "#";
    }
  }

  // ---------- Tabs ----------
  function switchTab(name) {
    if (name !== "studio" && typeof vocalGuide !== "undefined" && vocalGuide) {
      vocalGuide.stopGuideTone();
    }
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `panel-${name}`);
    });
  }

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // ---------- State ----------
  let healthState = {
    ai: { demucs_available: false },
    youtube: { mode: "unconfigured" },
    deployment: { is_vercel: false, studio_upload_enabled: true, can_edit_api_key: true },
  };
  let selectedFile = null;
  let activePollTimer = null;
  let activePollJobId = null;
  let mixerLoadToken = 0;
  let currentJob = null;
  let allJobs = [];
  let cloudTracks = [];
  let invite = "";
  let cloudVersion = 0;
  let cloudTrackIds = new Set();
  let karaokeQueue = []; // [{ type: 'cloud'|'local', id, title, track?, job? }]
  let lyricsOffsetSec = 0.0;
  let showRomaji = false;
  let currentRomajiLines = [];
  let playlists = [];
  let activeFolderFilter = "__all__"; // "__all__", "__unsorted__", or playlist id
  let playbackQueue = []; // array of completed job objects in current folder queue

  // Multi-track Audio Mixer State
  const mixer = {
    ctx: null,
    buffers: {},   // stemName -> AudioBuffer
    gains: {},     // stemName -> GainNode
    sources: {},   // stemName -> AudioBufferSourceNode
    volumes: {},   // stemName -> 0..1.5
    muted: {},     // stemName -> bool
    solo: {},      // stemName -> bool
    playing: false,
    startedAt: 0,
    offset: 0,
    duration: 0,
    speed: 1.0,
    keyShift: 0,
    rafId: null,
  };

  const STEM_COLORS = {
    instrumental: "#38bdf8",
    vocals: "#f472b6",
    drums: "#fbbf24",
    bass: "#34d399",
    other: "#a78bfa",
    original: "#94a3b8",
  };

  // ---------- Health Check ----------
  let appliedDefaultEngine = false;
  async function loadHealth(retries = 2) {
    const aiPill = $("pillAi");
    if (aiPill) {
      aiPill.textContent = "AI: Checking…";
      aiPill.className = "pill pill-warn";
    }
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const fetchOpts = { cache: "no-store" };
        if (backendBaseUrl && backendBaseUrl.includes("ngrok")) {
          fetchOpts.headers = { "ngrok-skip-browser-warning": "true" };
        }
        const res = await fetch(apiUrl("/api/health"), fetchOpts);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        healthState = data;
        updateLyricsTools();

        if (data.ai && data.ai.demucs_available) {
          aiPill.textContent = (data.ai.device === "cuda" || (!data.ai.device && data.ai.cuda_available))
            ? `AI: Demucs (${data.ai.gpu_name || "CUDA"})`
            : "AI: Demucs (CPU)";
          aiPill.className = "pill pill-ok";
          // Zero-work best-quality default: switch to AI Demucs once detected
          if (!appliedDefaultEngine) {
            appliedDefaultEngine = true;
            $("engineSelect").value = "demucs";
            $("modelSelect").value = data.ai.default_model || "htdemucs";
          }
        } else {
          aiPill.textContent = "AI: Not Installed";
          aiPill.className = "pill pill-warn";
        }

        const ytPill = $("pillYt");
        const mode = data.youtube?.mode;
        if (mode === "youtube_data_api_v3") {
          ytPill.textContent = "YT Hub: API v3";
          ytPill.className = "pill pill-ok";
        } else if (mode === "ytmusicapi") {
          ytPill.textContent = "YT Hub: Metadata";
          ytPill.className = "pill pill-live";
        } else {
          ytPill.textContent = "YT Hub: Setup Needed";
          ytPill.className = "pill pill-warn";
        }
        const canDownloadYoutube = Boolean(
          data.youtube?.download_available && !data.deployment?.is_vercel
        );
        if (canDownloadYoutube) {
          ytPill.textContent = "YT Hub: MP3 Ready";
          ytPill.className = "pill pill-ok";
        }
        const downloadNotice = $("ytDownloadNotice");
        if (downloadNotice) {
          const noticeText = $("ytDownloadNoticeText");
          if (data.deployment?.is_vercel) {
            noticeText.textContent =
              "Unduh MP3 tidak dijalankan langsung di Vercel. Jalankan backend di komputer/server persistent, lalu hubungkan lewat tombol 🔌 Backend.";
            downloadNotice.classList.remove("hidden");
          } else if (!data.youtube?.download_available) {
            noticeText.textContent =
              "Unduh MP3 belum siap di backend ini. Pastikan yt-dlp dan FFmpeg terpasang.";
            downloadNotice.classList.remove("hidden");
          } else {
            downloadNotice.classList.add("hidden");
          }
        }

        const isVercel = Boolean(data.deployment?.is_vercel);
        const canEditKey = data.deployment?.can_edit_api_key !== false;
        const vercelNotice = $("vercelStudioNotice");
        if (vercelNotice) vercelNotice.classList.toggle("hidden", !isVercel);
        const fileInput = $("audioFileInput");
        if (fileInput) fileInput.disabled = isVercel;
        const btnYtKey = $("btnToggleYtSettings");
        if (btnYtKey) btnYtKey.classList.toggle("hidden", !canEditKey);
        if (!canEditKey && $("ytSettingsBox")) $("ytSettingsBox").classList.add("hidden");

        updateEngineUI();
        return true;
      } catch (err) {
        console.error(`Health check attempt ${attempt + 1} failed:`, err);
        if (attempt < retries) {
          await new Promise((r) => setTimeout(r, 1500));
        }
      }
    }
    if (aiPill) {
      aiPill.textContent = backendBaseUrl ? "AI: Unreachable" : "AI: Offline";
      aiPill.className = "pill pill-warn";
    }
    return false;
  }

  // ---------- Studio Upload & Engine Controls ----------
  function updateEngineUI() {
    const engine = $("engineSelect").value;
    const isDemucs = engine === "demucs";
    $("dspOptions").classList.toggle("hidden", isDemucs);
    $("modelField").classList.toggle("hidden", !isDemucs);

    const demucsReady = Boolean(healthState.ai?.demucs_available);
    $("demucsNotice").classList.toggle("hidden", !isDemucs || demucsReady);

    const modeSelect = $("modeSelect");
    const fourOpt = modeSelect.querySelector('option[value="4stems"]');
    if (fourOpt) {
      fourOpt.disabled = !isDemucs;
      if (!isDemucs && modeSelect.value === "4stems") modeSelect.value = "2stems";
    }

    const studioEnabled = healthState.deployment?.studio_upload_enabled !== false;
    $("btnStartSeparate").disabled = !studioEnabled || !selectedFile || (isDemucs && !demucsReady);
  }

  $("engineSelect").addEventListener("change", updateEngineUI);
  $("dspStrength").addEventListener("input", (e) => {
    $("dspStrengthVal").textContent = `${e.target.value}%`;
  });
  $("dspLowCut").addEventListener("input", (e) => {
    $("dspLowCutVal").textContent = `${e.target.value} Hz`;
  });
  $("dspHighCut").addEventListener("input", (e) => {
    $("dspHighCutVal").textContent = `${e.target.value} Hz`;
  });

  function setSelectedFile(file) {
    selectedFile = file;
    $("dropzoneTitle").textContent = file
      ? `${file.name} (${(file.size / (1024 * 1024)).toFixed(1)} MB)`
      : "Drop a song here or click to browse";
    updateEngineUI();
  }

  $("audioFileInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) setSelectedFile(file);
  });

  const dropzone = $("dropzone");
  ["dragenter", "dragover"].forEach((ev) =>
    dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    })
  );
  ["dragleave", "drop"].forEach((ev) =>
    dropzone.addEventListener(ev, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    })
  );
  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) setSelectedFile(file);
  });

  // Start Separation Job
  $("btnStartSeparate").addEventListener("click", async () => {
    if (!selectedFile) return;
    window.RukaNotify?.requestPermission();

    const fd = new FormData();
    fd.append("file", selectedFile);
    fd.append("engine", $("engineSelect").value);
    fd.append("mode", $("modeSelect").value);
    fd.append("model_name", $("modelSelect").value);
    fd.append("strength", String(Number($("dspStrength").value) / 100));
    fd.append("low_cut_hz", $("dspLowCut").value);
    fd.append("high_cut_hz", $("dspHighCut").value);
    fd.append("folder_id", $("uploadFolderSelect").value || "");

    $("btnStartSeparate").disabled = true;
    $("synthesisDirectDownload").classList.add("hidden");
    $("jobProgressWrap").classList.remove("hidden");
    $("jobProgressText").textContent = "Uploading audio…";
    $("jobProgressPct").textContent = "2%";
    $("jobProgressFill").style.width = "2%";

    try {
      const res = await fetch(apiUrl("/api/separate"), { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Upload failed");

      toast("Separation started!", "success");
      pollJob(data.id);
      loadJobs();
    } catch (err) {
      toast(err.message, "error");
      $("jobProgressWrap").classList.add("hidden");
      updateEngineUI();
    }
  });

  function pollJob(jobId) {
    clearInterval(activePollTimer);
    activePollJobId = jobId;
    activePollTimer = setInterval(async () => {
      try {
        const res = await fetch(apiUrl(`/api/jobs/${jobId}`));
        if (!res.ok) return;
        const job = await res.json();

        $("jobProgressText").textContent = job.message || job.status;
        $("jobProgressPct").textContent = `${job.progress || 0}%`;
        $("jobProgressFill").style.width = `${job.progress || 0}%`;

        if (job.status === "completed") {
          clearInterval(activePollTimer);
          activePollTimer = null;
          activePollJobId = null;
          toast(`Ready: ${job.title}`, "success");
          window.RukaNotify?.send("Instrumental Ready", `${job.title} — ${job.message || "Done!"}`, true);
          updateSynthesisDownloadBox(job);
          updateEngineUI();
          await loadJobs();
          await openJobInMixer(job);
        } else if (job.status === "failed") {
          clearInterval(activePollTimer);
          activePollTimer = null;
          activePollJobId = null;
          toast(job.error || "Separation failed", "error");
          window.RukaNotify?.send("Separation Failed", `${job.title}: ${job.error || "Error"}`, false);
          $("jobProgressText").textContent = `Failed: ${job.error || "Unknown error"}`;
          updateEngineUI();
          loadJobs();
        }
      } catch (_) {}
    }, 900);
  }

  // ---------- Library / Karaoke Playlist Folders ----------
  function getFilteredJobs() {
    if (activeFolderFilter === "__all__") return allJobs;
    if (activeFolderFilter === "__unsorted__") return allJobs.filter((j) => !j.folder_id);
    return allJobs.filter((j) => j.folder_id === activeFolderFilter);
  }

  function renderUploadFolderSelect() {
    const sel = $("uploadFolderSelect");
    const prev = sel.value;
    sel.innerHTML =
      `<option value="">Unsorted (All Tracks)</option>` +
      playlists
        .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
        .join("");
    if (playlists.some((p) => p.id === prev)) {
      sel.value = prev;
    } else if (
      activeFolderFilter !== "__all__" &&
      activeFolderFilter !== "__unsorted__" &&
      playlists.some((p) => p.id === activeFolderFilter)
    ) {
      sel.value = activeFolderFilter;
    }
  }

  function renderFolderBar() {
    const bar = $("folderBar");
    const unsortedCount = allJobs.filter((j) => !j.folder_id).length;

    const pills = [
      { id: "__all__", label: "All Tracks", count: allJobs.length },
      { id: "__unsorted__", label: "Unsorted", count: unsortedCount },
      ...playlists.map((p) => ({
        id: p.id,
        label: `📁 ${p.name}`,
        count: allJobs.filter((j) => j.folder_id === p.id).length,
      })),
    ];

    bar.innerHTML = pills
      .map(
        (p) => `
          <button class="folder-pill ${activeFolderFilter === p.id ? "active" : ""}" data-folder-pill="${escapeHtml(p.id)}">
            <span>${escapeHtml(p.label)}</span>
            <span class="folder-count">${p.count}</span>
          </button>
        `
      )
      .join("");

    bar.querySelectorAll("[data-folder-pill]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeFolderFilter = btn.dataset.folderPill;
        if (
          activeFolderFilter !== "__all__" &&
          activeFolderFilter !== "__unsorted__"
        ) {
          $("uploadFolderSelect").value = activeFolderFilter;
        }
        renderFolderBar();
        renderJobsList();
      });
    });

    const isCustomFolder =
      activeFolderFilter !== "__all__" &&
      activeFolderFilter !== "__unsorted__" &&
      playlists.some((p) => p.id === activeFolderFilter);
    $("folderActiveMeta").classList.toggle("hidden", !isCustomFolder);
    if (isCustomFolder) {
      const pl = playlists.find((p) => p.id === activeFolderFilter);
      const completedCount = getFilteredJobs().filter((j) => j.status === "completed").length;
      $("folderActiveName").textContent = `Folder: ${pl.name} · ${completedCount} playable track(s)`;
    }

    const playableInView = getFilteredJobs().filter((j) => j.status === "completed");
    $("btnPlayFolder").disabled = playableInView.length === 0;
  }

  function renderJobsList() {
    const container = $("jobsList");
    const jobs = getFilteredJobs();
    if (!jobs.length) {
      container.innerHTML = `<p class="muted small">${
        activeFolderFilter === "__all__"
          ? "No tracks processed yet."
          : "No tracks in this folder yet. Move a song here using its folder menu or extract a new song into it."
      }</p>`;
      return;
    }

    const folderOptions = (selectedId) =>
      `<option value="" ${!selectedId ? "selected" : ""}>Unsorted</option>` +
      playlists
        .map(
          (p) =>
            `<option value="${escapeHtml(p.id)}" ${
              selectedId === p.id ? "selected" : ""
            }>${escapeHtml(p.name)}</option>`
        )
        .join("");

    container.innerHTML = jobs
      .map((j) => {
        const engLabel = j.engine === "demucs" ? `Demucs (${j.model_name})` : "Fast DSP";
        const statusColor =
          j.status === "completed" ? "pill-ok" : j.status === "failed" ? "pill-warn" : "pill-live";
        const isCurrent = currentJob && currentJob.id === j.id;
        return `
          <div class="job-item ${isCurrent ? "playing-now" : ""}">
            <div class="job-info">
              <div class="job-title">${isCurrent ? "♪ " : ""}${escapeHtml(j.title)}</div>
              <div class="job-meta">
                <span class="pill ${statusColor}" style="padding:2px 7px;margin-right:6px;">${escapeHtml(j.status)}</span>
                ${cloudTrackIds.has(j.id) ? `<span class="pill pill-ok" style="padding:2px 7px;margin-right:6px;">☁ Published</span>` : ""}
                ${escapeHtml(engLabel)} · ${j.duration_sec ? fmtTime(j.duration_sec) : "—"} · ${escapeHtml(j.message || "")}
              </div>
            </div>
            <div class="job-actions">
              <select class="job-folder-select" data-move-job="${escapeHtml(j.id)}" title="Move to folder">
                ${folderOptions(j.folder_id)}
              </select>
              ${
                j.status === "completed"
                  ? `${
                      !invite && healthState.cloud?.publish_configured && healthState.deployment?.can_publish_cloud
                        ? `<button class="btn btn-ghost btn-sm" data-publish-job="${escapeHtml(j.id)}" title="Upload MP3 stems, original & lirik ke Cloud Library">${cloudTrackIds.has(j.id) ? "☁ Re-sync" : "☁ Publish"}</button>`
                        : ""
                    }<button class="btn btn-ghost btn-sm" data-queue-job="${escapeHtml(j.id)}" title="Tambahkan ke antrean Karaoke">+ Queue</button>
                     <a class="btn btn-secondary btn-sm" href="${escapeHtml(apiUrl(`/api/jobs/${j.id}/stems/instrumental?format=wav&download=true`))}" download="${escapeHtml(j.title)}_instrumental.wav" title="Download Instrumental WAV">↓ WAV</a>
                     <button class="btn btn-primary btn-sm" data-open-job="${escapeHtml(j.id)}">Play</button>`
                  : ""
              }
              <button class="btn btn-ghost btn-sm" data-del-job="${escapeHtml(j.id)}">Delete</button>
            </div>
          </div>
        `;
      })
      .join("");

    container.querySelectorAll("[data-move-job]").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const id = sel.dataset.moveJob;
        const folderId = sel.value || null;
        const r = await fetch(apiUrl(`/api/jobs/${id}/folder`), {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ folder_id: folderId }),
        });
        if (r.ok) {
          const updated = await r.json();
          const idx = allJobs.findIndex((x) => x.id === id);
          if (idx >= 0) allJobs[idx] = updated;
          renderFolderBar();
          renderJobsList();
          toast(folderId ? "Moved to folder!" : "Moved to Unsorted");
        } else {
          toast("Could not move track", "error");
        }
      });
    });

    container.querySelectorAll("[data-open-job]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const playable = getFilteredJobs().filter((j) => j.status === "completed");
        playbackQueue = playable;
        const r = await fetch(apiUrl(`/api/jobs/${btn.dataset.openJob}`));
        if (r.ok) await openJobInMixer(await r.json(), true);
      });
    });

    container.querySelectorAll("[data-queue-job]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const job = allJobs.find((x) => x.id === btn.dataset.queueJob);
        if (job) addToKaraokeQueue({ type: "local", id: job.id, title: job.title || "Untitled", job });
      });
    });

    container.querySelectorAll("[data-del-job]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.delJob;
        if (currentJob && currentJob.id === id) stopMixer();
        await fetch(apiUrl(`/api/jobs/${id}`), { method: "DELETE" });
        await loadJobs();
        toast("Track deleted");
      });
    });

    container.querySelectorAll("[data-publish-job]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.publishJob;
        const job = allJobs.find((x) => x.id === id);
        if (!job) return;
        const folderObj = playlists.find((p) => p.id === job.folder_id);
        let savedLrc = "";
        if (currentJob && currentJob.id === id && currentRawLrc) {
          savedLrc = currentRawLrc;
        }
        if (!savedLrc) {
          try { savedLrc = localStorage.getItem(`ruka_lrc_${id}`) || ""; } catch (_) {}
        }

        btn.disabled = true;
        btn.textContent = "Uploading…";
        toast(`Encoding MP3 & publishing "${job.title}" ke Cloud Library…`);
        try {
          const doPublish = async () => {
            const pubHeaders = { "Content-Type": "application/json" };
            const pin = getCloudPin();
            if (pin) pubHeaders["X-Ruka-Pin"] = pin;
            return fetch(apiUrl(`/api/jobs/${encodeURIComponent(id)}/publish`), {
              method: "POST",
              headers: pubHeaders,
              body: JSON.stringify({
                lrc: savedLrc,
                folder_name: folderObj ? folderObj.name : "",
                lrc_offset: getSavedLrcOffset(id),
              }),
            });
          };
          let r = await doPublish();
          if (r.status === 401) {
            const entered = window.prompt("Masukkan PIN Cloud Library untuk Publish:");
            if (entered) {
              try { localStorage.setItem("ruka_cloud_pin", entered.trim()); } catch (_) {}
              r = await doPublish();
            }
          }
          const data = await r.json();
          if (!r.ok) throw new Error(data.detail || "Publish gagal");
          toast(`Published "${job.title}" ke Cloud Library!`, "success");
          await loadCloudTracks();
        } catch (err) {
          toast(err.message || "Publish gagal", "error");
        } finally {
          btn.disabled = false;
          btn.textContent = "☁ Publish";
        }
      });
    });
  }

  async function loadPlaylists() {
    try {
      const res = await fetch(apiUrl("/api/playlists"));
      if (!res.ok) return;
      const data = await res.json();
      playlists = data.playlists || [];
      if (
        activeFolderFilter !== "__all__" &&
        activeFolderFilter !== "__unsorted__" &&
        !playlists.some((p) => p.id === activeFolderFilter)
      ) {
        activeFolderFilter = "__all__";
      }
      renderUploadFolderSelect();
      renderFolderBar();
      renderJobsList();
    } catch (_) {}
  }

  async function loadJobs() {
    try {
      const res = await fetch(apiUrl("/api/jobs"));
      const data = await res.json();
      allJobs = data.jobs || [];
      renderFolderBar();
      renderJobsList();

      const activeJob = allJobs.find((j) => j.status === "processing" || j.status === "queued");
      if (activeJob && activePollJobId !== activeJob.id) {
        $("jobProgressWrap").classList.remove("hidden");
        $("jobProgressText").textContent = activeJob.message || activeJob.status;
        $("jobProgressPct").textContent = `${activeJob.progress || 0}%`;
        $("jobProgressFill").style.width = `${activeJob.progress || 0}%`;
        pollJob(activeJob.id);
      }
    } catch (_) {}
  }

  $("btnNewFolder").addEventListener("click", async () => {
    const name = window.prompt("New karaoke folder / playlist name:");
    if (!name || !name.trim()) return;
    const r = await fetch(apiUrl("/api/playlists"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim() }),
    });
    if (r.ok) {
      const data = await r.json();
      playlists = data.playlists || [];
      activeFolderFilter = data.playlist.id;
      renderUploadFolderSelect();
      renderFolderBar();
      renderJobsList();
      toast(`Created folder "${data.playlist.name}"`, "success");
    } else {
      const err = await r.json().catch(() => ({}));
      toast(err.detail || "Could not create folder", "error");
    }
  });

  $("btnRenameFolder").addEventListener("click", async () => {
    const pl = playlists.find((p) => p.id === activeFolderFilter);
    if (!pl) return;
    const name = window.prompt("Rename folder:", pl.name);
    if (!name || !name.trim() || name.trim() === pl.name) return;
    const r = await fetch(apiUrl(`/api/playlists/${pl.id}`), {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: name.trim() }),
    });
    if (r.ok) {
      playlists = (await r.json()).playlists || [];
      renderUploadFolderSelect();
      renderFolderBar();
      renderJobsList();
      toast("Folder renamed", "success");
    }
  });

  $("btnDeleteFolder").addEventListener("click", async () => {
    const pl = playlists.find((p) => p.id === activeFolderFilter);
    if (!pl) return;
    if (!window.confirm(`Delete folder "${pl.name}"?\nYour extracted songs will NOT be deleted — they will move to Unsorted.`)) {
      return;
    }
    const r = await fetch(apiUrl(`/api/playlists/${pl.id}`), { method: "DELETE" });
    if (r.ok) {
      playlists = (await r.json()).playlists || [];
      activeFolderFilter = "__all__";
      renderUploadFolderSelect();
      await loadJobs();
      toast(`Folder "${pl.name}" deleted (songs kept in Unsorted)`);
    }
  });

  $("btnPlayFolder").addEventListener("click", async () => {
    const playable = getFilteredJobs().filter((j) => j.status === "completed");
    if (!playable.length) return;
    playbackQueue = playable;
    const r = await fetch(apiUrl(`/api/jobs/${playable[0].id}`));
    if (r.ok) {
      await openJobInMixer(await r.json(), true);
      toast(`Playing folder queue (${playable.length} tracks)`, "success");
    }
  });

  $("btnRefreshJobs").addEventListener("click", () => {
    loadPlaylists();
    loadJobs();
  });

  // ---------- Multi-Track Stem Mixer ----------
  function ensureMixerCtx() {
    if (!mixer.ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      mixer.ctx = new AudioCtx();
    }
    if (mixer.ctx.state === "suspended") mixer.ctx.resume();
    return mixer.ctx;
  }

  function stopMixerSources() {
    Object.values(mixer.sources).forEach((src) => {
      try { src.stop(); } catch (_) {}
      try { src.disconnect(); } catch (_) {}
    });
    mixer.sources = {};
    mixer.playing = false;
    cancelAnimationFrame(mixer.rafId);
    if (typeof vocalGuide !== "undefined" && vocalGuide) vocalGuide.stopGuideTone();
    $("btnMixerPlay").textContent = "▶";
  }

  // ---------- Japanese Karaoke Vocal Guide ----------
  const vocalGuide = window.JapaneseVocalGuide
    ? new window.JapaneseVocalGuide(
        $("vocalGuideCanvas"),
        $("vocalGuideStatus"),
        $("vocalGuideScore")
      )
    : null;
  let vocalGuideVisible = true;

  if ($("btnToggleVocalGuide")) {
    $("btnToggleVocalGuide").addEventListener("click", () => {
      vocalGuideVisible = !vocalGuideVisible;
      $("vocalGuideCanvas").classList.toggle("hidden", !vocalGuideVisible);
      $("btnToggleVocalGuide").textContent = vocalGuideVisible ? "Hide" : "Show";
      if (!vocalGuideVisible && vocalGuide) vocalGuide.stopGuideTone();
    });
  }

  if ($("btnToggleGuideMic") && vocalGuide) {
    $("btnToggleGuideMic").addEventListener("click", async () => {
      try {
        const active = await vocalGuide.toggleMic();
        $("btnToggleGuideMic").classList.toggle("active-toggle", active);
        $("btnToggleGuideMic").textContent = active ? "🎤 Mic: ON" : "🎤 Mic";
        if (!active && $("btnToggleGuideMonitor")) {
          vocalGuide.setMonitor(false);
          $("btnToggleGuideMonitor").classList.remove("active-toggle");
          $("btnToggleGuideMonitor").textContent = "🎧 Echo";
        }
        $("vocalGuideScore").className = active
          ? "mono small pill pill-live"
          : "mono small pill pill-muted";
        vocalGuide.render(getCurrentPlaybackTime(), mixer.playing);
      } catch (err) {
        toast(err.message || "Could not access microphone", "error");
      }
    });
  }

  if ($("btnToggleGuideTone") && vocalGuide) {
    $("btnToggleGuideTone").addEventListener("click", () => {
      const next = !vocalGuide.guideToneEnabled;
      vocalGuide.setGuideTone(next);
      $("btnToggleGuideTone").classList.toggle("active-toggle", next);
    });
  }

  if ($("btnToggleGuideMonitor") && vocalGuide) {
    $("btnToggleGuideMonitor").addEventListener("click", async () => {
      try {
        if (!vocalGuide.micActive) {
          const active = await vocalGuide.toggleMic();
          if ($("btnToggleGuideMic")) {
            $("btnToggleGuideMic").classList.toggle("active-toggle", active);
            $("btnToggleGuideMic").textContent = active ? "🎤 Mic: ON" : "🎤 Mic";
          }
          if ($("vocalGuideScore")) {
            $("vocalGuideScore").className = active
              ? "mono small pill pill-live"
              : "mono small pill pill-muted";
          }
        }
        const mon = vocalGuide.setMonitor(!vocalGuide.monitorEnabled);
        $("btnToggleGuideMonitor").classList.toggle("active-toggle", mon);
        $("btnToggleGuideMonitor").textContent = mon ? "🎧 Echo: ON" : "🎧 Echo";
        if (mon) toast("Mic Monitor + Echo aktif (gunakan earphone agar tidak feedback).", "success");
      } catch (err) {
        toast(err.message || "Gagal mengaktifkan mic monitor", "error");
      }
    });
  }

  function setStageMode(enabled) {
    document.body.classList.toggle("stage-mode", enabled);
    if ($("btnToggleStageMode")) {
      $("btnToggleStageMode").classList.toggle("active-toggle", enabled);
      $("btnToggleStageMode").textContent = enabled ? "✕ Exit Stage" : "⛶ Stage";
    }
    if (enabled) {
      if (document.documentElement.requestFullscreen && !document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
      }
    } else if (document.fullscreenElement && document.exitFullscreen) {
      document.exitFullscreen().catch(() => {});
    }
  }

  if ($("btnToggleStageMode")) {
    $("btnToggleStageMode").addEventListener("click", () => {
      setStageMode(!document.body.classList.contains("stage-mode"));
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("stage-mode")) {
      setStageMode(false);
    }
  });
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement && document.body.classList.contains("stage-mode")) {
      setStageMode(false);
    }
  });

  function stemDownloadUrl(jobId, stemName, format) {
    return apiUrl(`/api/jobs/${encodeURIComponent(jobId)}/stems/${encodeURIComponent(stemName)}?format=${format}&download=true`);
  }

  function updateSynthesisDownloadBox(job) {
    const box = $("synthesisDirectDownload");
    if (!box || !job || job.status !== "completed") return;
    const safeTitle = job.title || "track";
    $("synthDownloadTitle").textContent = safeTitle;

    const wavLink = $("synthDownloadWav");
    wavLink.href = stemDownloadUrl(job.id, "instrumental", "wav");
    wavLink.setAttribute("download", `${safeTitle}_instrumental.wav`);

    const mp3Link = $("synthDownloadMp3");
    mp3Link.href = stemDownloadUrl(job.id, "instrumental", "mp3");
    mp3Link.setAttribute("download", `${safeTitle}_instrumental.mp3`);

    const hasVocals = Boolean(job.stems?.vocals);
    const vocLink = $("synthDownloadVocals");
    vocLink.classList.toggle("hidden", !hasVocals);
    if (hasVocals) {
      vocLink.href = stemDownloadUrl(job.id, "vocals", "wav");
      vocLink.setAttribute("download", `${safeTitle}_vocals.wav`);
    }
    box.classList.remove("hidden");
  }

  function stopMixer() {
    stopMixerSources();
    mixer.offset = 0;
    if (vocalGuide) vocalGuide.stopGuideTone();
    updateMixerUIFrame();
  }

  function getOrderedStems(job) {
    const order = ["instrumental", "vocals", "drums", "bass", "other", "original"];
    const keys = Object.keys(job.stems || {});
    return order.filter((k) => keys.includes(k)).concat(keys.filter((k) => !order.includes(k)));
  }

  function applyMixerGains() {
    if (!mixer.ctx) return;
    const anySolo = Object.values(mixer.solo).some(Boolean);
    const now = mixer.ctx.currentTime;
    Object.keys(mixer.buffers).forEach((name) => {
      const gNode = mixer.gains[name];
      if (!gNode) return;
      const shouldPlay = anySolo ? Boolean(mixer.solo[name]) : !mixer.muted[name];
      const target = shouldPlay ? (mixer.volumes[name] ?? 1.0) : 0.0;
      gNode.gain.setTargetAtTime(target, now, 0.02);
    });
  }

  function clearMixerGains() {
    Object.values(mixer.gains).forEach((g) => {
      try { g.disconnect(); } catch (_) {}
    });
    mixer.gains = {};
  }

  async function ensureStemLoaded(name) {
    if (!currentJob || !currentJob.stems?.[name]) return false;
    if (mixer.buffers[name]) return true;
    const jobId = currentJob.id;
    const token = mixerLoadToken;
    try {
      const cloudUrl = currentJob.isCloud && currentJob.cloudStemUrls ? currentJob.cloudStemUrls[name] : "";
      const res = cloudUrl
        ? await fetch(cloudUrl, { mode: "cors" })
        : await fetch(apiUrl(`/api/jobs/${jobId}/stems/${encodeURIComponent(name)}?format=wav`));
      if (!res.ok) return false;
      const arr = await res.arrayBuffer();
      const decoded = await mixer.ctx.decodeAudioData(arr);
      if (token !== mixerLoadToken || !currentJob || currentJob.id !== jobId) return false;
      mixer.buffers[name] = decoded;
      if (!mixer.gains[name]) {
        const g = mixer.ctx.createGain();
        g.connect(mixer.ctx.destination);
        mixer.gains[name] = g;
      }
      mixer.volumes[name] = mixer.volumes[name] ?? 1.0;
      if (decoded.duration > mixer.duration) mixer.duration = decoded.duration;
      if (mixer.playing) {
        startMixerPlayback(getCurrentPlaybackTime());
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  async function setQuickPreset(preset) {
    if (!currentJob) return;
    if (preset === "original" && currentJob.stems?.original && !mixer.buffers.original) {
      toast("Loading original track…");
      await ensureStemLoaded("original");
    }
    const stems = getOrderedStems(currentJob);
    stems.forEach((s) => {
      mixer.solo[s] = false;
      mixer.muted[s] = true;
      mixer.volumes[s] = 1.0;
    });

    if (preset === "instrumental") {
      if (stems.includes("instrumental")) {
        mixer.muted.instrumental = false;
      } else {
        ["drums", "bass", "other"].forEach((s) => {
          if (stems.includes(s)) mixer.muted[s] = false;
        });
      }
    } else if (preset === "original") {
      if (stems.includes("original")) mixer.muted.original = false;
    } else if (preset === "vocals") {
      if (stems.includes("vocals")) mixer.muted.vocals = false;
    }

    document.querySelectorAll("#quickModes .chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.preset === preset);
    });
    renderStemRows();
    applyMixerGains();
  }

  document.querySelectorAll("#quickModes .chip").forEach((chip) => {
    chip.addEventListener("click", () => setQuickPreset(chip.dataset.preset));
  });

  function renderStemRows() {
    if (!currentJob) return;
    const stems = getOrderedStems(currentJob);
    const list = $("stemList");
    list.innerHTML = stems
      .map((name) => {
        const volPct = Math.round((mixer.volumes[name] ?? 1) * 100);
        const color = STEM_COLORS[name] || "#94a3b8";
        return `
          <div class="stem-row" data-stem="${escapeHtml(name)}">
            <div class="stem-name">
              <span class="stem-color" style="background:${color}"></span>
              ${escapeHtml(name)}
            </div>
            <div class="stem-btns">
              <button class="ms-btn mute ${mixer.muted[name] ? "on" : ""}" data-mute="${escapeHtml(name)}" title="Mute">M</button>
              <button class="ms-btn solo ${mixer.solo[name] ? "on" : ""}" data-solo="${escapeHtml(name)}" title="Solo">S</button>
            </div>
            <input type="range" min="0" max="150" value="${volPct}" data-vol="${escapeHtml(name)}" />
            <span class="mono small" style="text-align:right">${volPct}%</span>
          </div>
        `;
      })
      .join("");

    list.querySelectorAll("[data-mute]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const name = btn.dataset.mute;
        mixer.muted[name] = !mixer.muted[name];
        btn.classList.toggle("on", mixer.muted[name]);
        if (!mixer.muted[name] && !mixer.buffers[name]) {
          await ensureStemLoaded(name);
        }
        applyMixerGains();
      });
    });

    list.querySelectorAll("[data-solo]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const name = btn.dataset.solo;
        mixer.solo[name] = !mixer.solo[name];
        btn.classList.toggle("on", mixer.solo[name]);
        if (mixer.solo[name] && !mixer.buffers[name]) {
          await ensureStemLoaded(name);
        }
        applyMixerGains();
      });
    });

    list.querySelectorAll("[data-vol]").forEach((slider) => {
      slider.addEventListener("input", () => {
        const name = slider.dataset.vol;
        mixer.volumes[name] = Number(slider.value) / 100;
        slider.nextElementSibling.textContent = `${slider.value}%`;
        applyMixerGains();
      });
    });
  }

  function drawMixerWaveform(progress = 0) {
    const canvas = $("mixerWaveform");
    const g = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    g.fillStyle = "#080b12";
    g.fillRect(0, 0, w, h);

    const buf = mixer.buffers.instrumental || mixer.buffers.original;
    if (!buf) return;
    const data = buf.getChannelData(0);
    const step = Math.ceil(data.length / w);
    const amp = h / 2 - 6;

    const playedX = Math.floor(progress * w);
    for (let x = 0; x < w; x++) {
      let min = 1.0;
      let max = -1.0;
      const start = x * step;
      for (let i = 0; i < step; i += Math.max(1, Math.floor(step / 16))) {
        const v = data[start + i] || 0;
        if (v < min) min = v;
        if (v > max) max = v;
      }
      g.fillStyle = x <= playedX ? "#38bdf8" : "rgba(148, 163, 184, 0.35)";
      const top = h / 2 + min * amp;
      const barH = Math.max(2, (max - min) * amp);
      g.fillRect(x, top, 1, barH);
    }

    // Playhead
    g.fillStyle = "#f8fafc";
    g.fillRect(playedX, 0, 2, h);
  }

  function getEffectivePlaybackRate() {
    const base = mixer.speed || 1.0;
    const shift = Number(mixer.keyShift || 0);
    return shift === 0 ? base : base * Math.pow(2, shift / 12);
  }

  function getCurrentPlaybackTime() {
    if (!mixer.playing || !mixer.ctx) return mixer.offset;
    return Math.min(
      mixer.duration,
      mixer.offset + (mixer.ctx.currentTime - mixer.startedAt) * getEffectivePlaybackRate()
    );
  }

  // ---------- Synced LRC Lyrics (Offset + Romaji + Inline Editor) ----------
  let currentLyrics = []; // [{ time: sec, text: str }]
  let currentRawLrc = "";

  function getSavedLrcOffset(jobId) {
    if (!jobId) return 0.0;
    const cleanId = String(jobId).replace(/^cloud_/, "");
    try {
      const val = parseFloat(localStorage.getItem(`ruka_lrc_offset_${cleanId}`) || "0");
      return Number.isFinite(val) ? val : 0.0;
    } catch (_) {
      return 0.0;
    }
  }

  function syncLyricsToVocalGuide() {
    if (typeof vocalGuide !== "undefined" && vocalGuide && typeof vocalGuide.setLyricsData === "function") {
      vocalGuide.setLyricsData(
        currentLyrics,
        showRomaji ? currentRomajiLines : [],
        lyricsOffsetSec
      );
    }
  }

  function setLyricsOffset(sec, persist = false) {
    lyricsOffsetSec = Math.round(Number(sec || 0) * 10) / 10;
    if ($("lrcOffsetLabel")) {
      const sign = lyricsOffsetSec > 0 ? "+" : "";
      $("lrcOffsetLabel").textContent = `${sign}${lyricsOffsetSec.toFixed(1)}s`;
    }
    if (persist && currentJob) {
      if (currentRawLrc && !currentJob.isCloud) saveJobLyricsToServer(currentJob.id, currentRawLrc);
      const cleanId = String(currentJob.id).replace(/^cloud_/, "");
      try { localStorage.setItem(`ruka_lrc_offset_${cleanId}`, String(lyricsOffsetSec)); } catch (_) {}
    }
    if (currentLyrics.length) renderLyricsForTime(getCurrentPlaybackTime());
    syncLyricsToVocalGuide();
  }

  function renderKaraokeQueue() {
    const bar = $("karaokeQueueBar");
    const list = $("karaokeQueueList");
    const count = $("karaokeQueueCount");
    if (!bar || !list) return;
    bar.classList.toggle("hidden", karaokeQueue.length === 0);
    if (count) count.textContent = `Queue (${karaokeQueue.length})`;
    list.innerHTML = karaokeQueue
      .map(
        (item, idx) => `
          <span class="queue-chip">
            <span>${idx + 1}. ${item.type === "cloud" ? "☁ " : ""}${escapeHtml(item.title)}</span>
            <button type="button" data-rm-queue="${idx}" title="Hapus dari antrean">✕</button>
          </span>
        `
      )
      .join("");
    list.querySelectorAll("[data-rm-queue]").forEach((btn) => {
      btn.addEventListener("click", () => {
        karaokeQueue.splice(Number(btn.dataset.rmQueue), 1);
        renderKaraokeQueue();
      });
    });
  }

  function addToKaraokeQueue(item) {
    karaokeQueue.push(item);
    renderKaraokeQueue();
    toast(`Ditambahkan ke Queue: "${item.title}" (#${karaokeQueue.length})`);
  }

  if ($("btnClearQueue")) {
    $("btnClearQueue").addEventListener("click", () => {
      karaokeQueue = [];
      renderKaraokeQueue();
    });
  }

  function parseLrc(rawText) {
    const lines = String(rawText || "").split(/\r?\n/);
    const entries = [];
    const tsRe = /\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]/g;
    for (const line of lines) {
      const timestamps = [];
      let match;
      while ((match = tsRe.exec(line)) !== null) {
        const mins = Number(match[1]);
        const secs = Number(match[2]);
        const fracRaw = match[3] || "0";
        const frac = fracRaw.length === 3 ? Number(fracRaw) / 1000 : Number(fracRaw) / 100;
        timestamps.push(mins * 60 + secs + frac);
      }
      const text = line.replace(tsRe, "").trim();
      if (!timestamps.length || !text) continue;
      for (const t of timestamps) entries.push({ time: t, text });
    }
    entries.sort((a, b) => a.time - b.time);
    return entries;
  }

  function renderLyricsForTime(curSec) {
    const stage = $("lyricsStage");
    if (!stage || !currentLyrics.length) return;
    const effectiveSec = curSec + (lyricsOffsetSec || 0);
    let activeIdx = -1;
    for (let i = 0; i < currentLyrics.length; i++) {
      if (currentLyrics[i].time <= effectiveSec + 0.08) activeIdx = i;
      else break;
    }
    const curEl = $("lyricCurrent");
    const nextEl = $("lyricNext");
    const curRom = $("lyricCurrentRomaji");
    const nextRom = $("lyricNextRomaji");
    if (activeIdx < 0) {
      curEl.textContent = "♪ …";
      nextEl.textContent = currentLyrics[0]?.text || "";
      if (curRom) { curRom.textContent = ""; curRom.classList.add("hidden"); }
      if (nextRom) {
        const r0 = showRomaji ? (currentRomajiLines[0] || "") : "";
        nextRom.textContent = r0;
        nextRom.classList.toggle("hidden", !r0 || r0 === (currentLyrics[0]?.text || ""));
      }
    } else {
      curEl.textContent = currentLyrics[activeIdx].text;
      nextEl.textContent = currentLyrics[activeIdx + 1]?.text || "";
      if (curRom) {
        const rc = showRomaji ? (currentRomajiLines[activeIdx] || "") : "";
        curRom.textContent = rc;
        curRom.classList.toggle("hidden", !rc || rc === currentLyrics[activeIdx].text);
      }
      if (nextRom) {
        const rn = showRomaji ? (currentRomajiLines[activeIdx + 1] || "") : "";
        nextRom.textContent = rn;
        nextRom.classList.toggle("hidden", !rn || rn === (currentLyrics[activeIdx + 1]?.text || ""));
      }
    }
  }

  async function fetchRomajiForCurrentLyrics() {
    if (!currentLyrics.length) {
      currentRomajiLines = [];
      return;
    }
    try {
      const r = await fetch(currentJob?.privateInvite ? "/api/lyrics/romanize" : apiUrl("/api/lyrics/romanize"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lines: currentLyrics.map((l) => l.text) }),
      });
      if (r.ok) {
        const data = await r.json();
        currentRomajiLines = Array.isArray(data.lines) ? data.lines : [];
      }
    } catch (_) {}
    renderLyricsForTime(getCurrentPlaybackTime());
    syncLyricsToVocalGuide();
  }

  function updateLyricsTools() {
    const cloud = !!currentJob?.isCloud;
    const ready = !!healthState.ai?.whisper_available;
    const button = $("btnGenerateWhisperLrc");
    const help = $("lyricsHelp");
    button.classList.toggle("hidden", cloud);
    $("whisperLangSelect").classList.toggle("hidden", cloud || !ready);
    button.disabled = cloud || !ready || whisperBusy;
    let message = "";
    if (cloud && !currentLyrics.length) {
      message = "No synced lyrics included. Load an .LRC file or ask the owner for a new code with lyrics.";
    } else if (!cloud && !ready && !currentLyrics.length) {
      message = "Load an .LRC file, or open Project Ruka AI Setup from Windows Start and restart Ruka to generate lyrics.";
    }
    if (!cloud && whisperFailure && currentJob?.id === whisperFailure.jobId) message = whisperFailure.message;
    help.textContent = message;
    help.classList.toggle("hidden", !message);
  }

  let whisperBusy = false;
  let whisperFailure = null;
  function setLyrics(entries, label = "", rawText = "") {
    whisperFailure = null;
    currentLyrics = entries || [];
    currentRawLrc = rawText || "";
    updateLyricsTools();
    currentRomajiLines = [];
    const hasLyrics = currentLyrics.length > 0;
    if ($("lyricsStage")) $("lyricsStage").classList.toggle("hidden", !hasLyrics);
    if ($("btnClearLyrics")) $("btnClearLyrics").classList.toggle("hidden", !hasLyrics);
    if ($("btnDownloadLrc")) $("btnDownloadLrc").classList.toggle("hidden", !hasLyrics || !currentRawLrc);
    if ($("btnRomajiLrc")) $("btnRomajiLrc").classList.toggle("hidden", !hasLyrics);
    if ($("lrcOffsetGroup")) $("lrcOffsetGroup").classList.toggle("hidden", !hasLyrics);
    if ($("lyricsMeta")) {
      $("lyricsMeta").textContent = hasLyrics
        ? `${currentLyrics.length} lines${label ? ` · ${label}` : ""}`
        : "No .lrc loaded";
    }
    if (hasLyrics) {
      renderLyricsForTime(getCurrentPlaybackTime());
      if (showRomaji) fetchRomajiForCurrentLyrics();
    }
    syncLyricsToVocalGuide();
  }

  async function saveJobLyricsToServer(jobId, rawLrc) {
    if (!jobId || String(jobId).startsWith("cloud_")) return;
    try {
      await fetch(apiUrl(`/api/jobs/${encodeURIComponent(jobId)}/lyrics`), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lrc: rawLrc || "", offset: lyricsOffsetSec }),
      });
    } catch (_) {}
  }

  async function loadSavedLyricsForJob(jobId) {
    try {
      const raw = localStorage.getItem(`ruka_lrc_${jobId}`);
      if (raw) {
        const parsed = parseLrc(raw);
        if (parsed.length) {
          setLyrics(parsed, "saved", raw);
          return;
        }
      }
    } catch (_) {}

    // Fallback: check if server already has a generated lyrics.lrc for this job
    try {
      const r = await fetch(apiUrl(`/api/jobs/${encodeURIComponent(jobId)}/lyrics`));
      if (r.ok) {
        const data = await r.json();
        if (data.lrc && currentJob && currentJob.id === jobId) {
          const parsed = parseLrc(data.lrc);
          if (parsed.length) {
            setLyrics(parsed, "server", data.lrc);
            return;
          }
        }
      }
    } catch (_) {}
    if (currentJob?.id === jobId) setLyrics([]);
  }

  if ($("lrcFileInput")) {
    $("lrcFileInput").addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const text = await file.text();
      const parsed = parseLrc(text);
      if (!parsed.length) {
        toast("Format .lrc tidak berisi timestamp valid ([mm:ss.xx]).", "error");
        e.target.value = "";
        return;
      }
      if (currentJob) {
        try { localStorage.setItem(`ruka_lrc_${currentJob.id}`, text); } catch (_) {}
        saveJobLyricsToServer(currentJob.id, text);
      }
      setLyrics(parsed, file.name, text);
      toast(`Loaded ${parsed.length} lyric lines`, "success");
      e.target.value = "";
    });
  }

  if ($("btnClearLyrics")) {
    $("btnClearLyrics").addEventListener("click", () => {
      if (currentJob) {
        saveJobLyricsToServer(currentJob.id, "");
        try { localStorage.removeItem(`ruka_lrc_${currentJob.id}`); } catch (_) {}
      }
      setLyrics([]);
    });
  }

  if ($("btnLrcOffsetDown")) {
    $("btnLrcOffsetDown").addEventListener("click", () => setLyricsOffset(lyricsOffsetSec - 0.5, true));
  }
  if ($("btnLrcOffsetUp")) {
    $("btnLrcOffsetUp").addEventListener("click", () => setLyricsOffset(lyricsOffsetSec + 0.5, true));
  }
  if ($("btnRomajiLrc")) {
    $("btnRomajiLrc").addEventListener("click", async () => {
      showRomaji = !showRomaji;
      $("btnRomajiLrc").classList.toggle("active-toggle", showRomaji);
      if (showRomaji && !currentRomajiLines.length) {
        await fetchRomajiForCurrentLyrics();
      } else {
        renderLyricsForTime(getCurrentPlaybackTime());
        syncLyricsToVocalGuide();
      }
    });
  }
  let alignRows = [];
  let alignJobId = "";

  function switchLrcEditorTab(tab) {
    const isAlign = tab === "align";
    $("btnLrcTabAlign")?.classList.toggle("active", isAlign);
    $("btnLrcTabRaw")?.classList.toggle("active", !isAlign);
    $("lrcAlignPane")?.classList.toggle("hidden", !isAlign);
    $("lrcRawPane")?.classList.toggle("hidden", isAlign);
    if (!isAlign && $("lrcEditorTextarea")) {
      $("lrcEditorTextarea").value = currentRawLrc || "";
    }
  }

  function renderAlignTable() {
    const tbody = $("lrcAlignTableBody");
    const wrap = $("lrcAlignResultWrap");
    if (!tbody || !wrap) return;
    if (!alignRows.length) {
      wrap.classList.add("hidden");
      tbody.innerHTML = "";
      return;
    }
    wrap.classList.remove("hidden");
    tbody.innerHTML = alignRows
      .map(
        (row, idx) => `
          <tr class="${row.include ? "" : "excluded"}" data-align-idx="${idx}">
            <td><input type="checkbox" data-align-inc="${idx}" ${row.include ? "checked" : ""} /></td>
            <td><input type="text" class="lrc-align-ts" data-align-ts="${idx}" value="${escapeHtml(row.timestamp)}" /></td>
            <td class="lrc-align-old">${escapeHtml(row.old_text || "—")}</td>
            <td><input type="text" class="lrc-align-new" data-align-new="${idx}" value="${escapeHtml(row.new_text || "")}" /></td>
            <td><span class="align-badge ${escapeHtml(row.status)}">${escapeHtml(row.status)}</span></td>
          </tr>
        `
      )
      .join("");

    tbody.querySelectorAll("[data-align-inc]").forEach((chk) => {
      chk.addEventListener("change", () => {
        const idx = Number(chk.dataset.alignInc);
        alignRows[idx].include = chk.checked;
        chk.closest("tr")?.classList.toggle("excluded", !chk.checked);
      });
    });
    tbody.querySelectorAll("[data-align-ts]").forEach((inp) => {
      inp.addEventListener("input", () => {
        alignRows[Number(inp.dataset.alignTs)].timestamp = inp.value.trim();
      });
    });
    tbody.querySelectorAll("[data-align-new]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.alignNew);
        alignRows[idx].new_text = inp.value;
        if (inp.value.trim() && !alignRows[idx].include) {
          alignRows[idx].include = true;
          const tr = inp.closest("tr");
          if (tr) {
            tr.classList.remove("excluded");
            const chk = tr.querySelector("[data-align-inc]");
            if (chk) chk.checked = true;
          }
        }
      });
    });
  }

  async function runLyricsAlignPreview() {
    if (!currentRawLrc || !currentRawLrc.trim()) {
      toast("Load or generate timed Whisper .LRC lyrics first.", "error");
      return;
    }
    const plain = ($("lrcPlainInput")?.value || "").trim();
    if (!plain) {
      toast("Paste official plain lyrics first (or click Fetch Official Text).", "error");
      return;
    }
    const mode = $("lrcAlignMode")?.value || "smart";
    const btn = $("btnPreviewAlign");
    if (btn) { btn.disabled = true; btn.textContent = "Aligning…"; }
    try {
      const r = await fetch(apiUrl("/api/lyrics/align"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          timed_lrc: currentRawLrc,
          plain_lyrics: plain,
          mode,
        }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Alignment failed");
      alignRows = Array.isArray(data.rows) ? data.rows : [];
      const st = data.stats || {};
      const parts = Object.entries(st).map(([k, v]) => `${v} ${k}`);
      if ($("lrcAlignSummary")) {
        $("lrcAlignSummary").textContent = `Aligned (${data.mode}): ${parts.join(" · ")}. Review or edit any row below, then click Save.`;
      }
      renderAlignTable();
    } catch (err) {
      toast(err.message || "Alignment failed", "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "⇄ Preview Merge"; }
    }
  }

  async function fetchPlainLyricsForAlign() {
    if (!currentJob) return;
    const defaultQuery = (currentJob.title || "").replace(/[_-]+/g, " ").trim();
    const q = window.prompt("Search official plain lyrics on LRCLIB (title + artist):", defaultQuery);
    if (!q || !q.trim()) return;
    const btn = $("btnFetchPlainLyrics");
    if (btn) { btn.disabled = true; btn.textContent = "Searching…"; }
    try {
      const durParam = mixer.duration ? `&duration=${encodeURIComponent(Math.round(mixer.duration))}` : "";
      const r = await fetch(apiUrl(`/api/lyrics/search?q=${encodeURIComponent(q.trim())}${durParam}`));
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "LRCLIB search failed");
      const pick = data.best_plain || data.best;
      if (!pick || !(pick.plainLyrics || pick.syncedLyrics)) {
        toast("No lyrics found on LRCLIB for that query.", "error");
        return;
      }
      let plain = (pick.plainLyrics || "").trim();
      if (!plain && pick.syncedLyrics) {
        plain = pick.syncedLyrics.replace(/^\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]\s*/gm, "").trim();
      }
      if ($("lrcPlainInput")) $("lrcPlainInput").value = plain;
      toast(`Loaded official text: ${pick.trackName || q}`, "success");
      if (currentRawLrc && currentRawLrc.trim()) {
        await runLyricsAlignPreview();
      }
    } catch (err) {
      toast(err.message || "Failed to fetch plain lyrics", "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🔍 Fetch Official Text"; }
    }
  }

  if ($("btnLrcTabAlign")) $("btnLrcTabAlign").addEventListener("click", () => switchLrcEditorTab("align"));
  if ($("btnLrcTabRaw")) $("btnLrcTabRaw").addEventListener("click", () => switchLrcEditorTab("raw"));
  if ($("btnPreviewAlign")) $("btnPreviewAlign").addEventListener("click", runLyricsAlignPreview);
  if ($("btnFetchPlainLyrics")) $("btnFetchPlainLyrics").addEventListener("click", fetchPlainLyricsForAlign);
  if ($("btnCancelAlignEdit")) {
    $("btnCancelAlignEdit").addEventListener("click", () => {
      if ($("lrcEditorWrap")) $("lrcEditorWrap").classList.add("hidden");
    });
  }
  if ($("btnClearAlignPreview")) {
    $("btnClearAlignPreview").addEventListener("click", () => {
      alignRows = [];
      renderAlignTable();
    });
  }
  if ($("btnSaveAlignedLrc")) {
    $("btnSaveAlignedLrc").addEventListener("click", async () => {
      const headers = (currentRawLrc || "")
        .replace(/\r\n/g, "\n")
        .split("\n")
        .map((l) => l.trim())
        .filter((l) => /^\[[a-zA-Z]+:[^\]]*\]$/.test(l));
      const bodyLines = alignRows
        .filter((r) => r.include && (r.new_text || "").trim() && /^\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]$/.test((r.timestamp || "").trim()))
        .map((r) => `${r.timestamp.trim()} ${r.new_text.trim()}`);
      const merged = headers.concat(bodyLines).join("\n").trim();
      const parsed = parseLrc(merged);
      if (!parsed.length) {
        toast("No valid timed lyric lines to save.", "error");
        return;
      }
      if (currentJob) {
        try { localStorage.setItem(`ruka_lrc_${currentJob.id}`, merged); } catch (_) {}
        await saveJobLyricsToServer(currentJob.id, merged);
      }
      setLyrics(parsed, "aligned", merged);
      if ($("lrcEditorTextarea")) $("lrcEditorTextarea").value = merged;
      $("lrcEditorWrap").classList.add("hidden");
      toast(`Saved ${parsed.length} aligned lyric lines (timestamps kept)!`, "success");
    });
  }

  if ($("btnEditLrc")) {
    $("btnEditLrc").addEventListener("click", () => {
      const wrap = $("lrcEditorWrap");
      const ta = $("lrcEditorTextarea");
      if (!wrap || !ta) return;
      const opening = wrap.classList.contains("hidden");
      if (opening) {
        if ((currentJob?.id || "") !== alignJobId) {
          alignJobId = currentJob?.id || "";
          alignRows = [];
          if ($("lrcPlainInput")) $("lrcPlainInput").value = "";
          renderAlignTable();
        }
        ta.value = currentRawLrc || "";
        // Default straight to Replace Text when timed Whisper LRC is already loaded!
        switchLrcEditorTab(currentRawLrc && currentRawLrc.trim() ? "align" : "raw");
      }
      wrap.classList.toggle("hidden", !opening);
    });
  }
  if ($("btnCancelLrcEdit")) {
    $("btnCancelLrcEdit").addEventListener("click", () => {
      if ($("lrcEditorWrap")) $("lrcEditorWrap").classList.add("hidden");
    });
  }
  if ($("btnSaveLrcEdit")) {
    $("btnSaveLrcEdit").addEventListener("click", async () => {
      const ta = $("lrcEditorTextarea");
      if (!ta) return;
      const raw = ta.value.trim();
      if (!raw) {
        setLyrics([]);
        $("lrcEditorWrap").classList.add("hidden");
        return;
      }
      const parsed = parseLrc(raw);
      if (!parsed.length) {
        toast("Format .lrc harus punya timestamp seperti [00:12.00] Teks lirik.", "error");
        return;
      }
      if (currentJob) {
        try { localStorage.setItem(`ruka_lrc_${currentJob.id}`, raw); } catch (_) {}
        await saveJobLyricsToServer(currentJob.id, raw);
      }
      setLyrics(parsed, "edited", raw);
      $("lrcEditorWrap").classList.add("hidden");
      toast(`Lirik diperbarui (${parsed.length} baris)!`, "success");
    });
  }

  if ($("btnDownloadLrc")) {
    $("btnDownloadLrc").addEventListener("click", () => {
      if (!currentRawLrc) return;
      const blob = new Blob([currentRawLrc], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${currentJob?.title || "lyrics"}.lrc`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
    });
  }

  if ($("btnFetchLrclib")) {
    $("btnFetchLrclib").addEventListener("click", async () => {
      if (!currentJob) return;
      const defaultQuery = (currentJob.title || "").replace(/[_-]+/g, " ").trim();
      const q = window.prompt("Cari lirik .LRC di LRCLIB (judul + artis):", defaultQuery);
      if (!q || !q.trim()) return;

      const btn = $("btnFetchLrclib");
      btn.disabled = true;
      btn.textContent = "Searching…";
      try {
        const durParam = mixer.duration ? `&duration=${encodeURIComponent(Math.round(mixer.duration))}` : "";
        const r = await fetch(apiUrl(`/api/lyrics/search?q=${encodeURIComponent(q.trim())}${durParam}`));
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || "LRCLIB search failed");

        if (!data.best || !data.best.syncedLyrics) {
          const plainText = data.best_plain?.plainLyrics?.trim();
          if (plainText && currentRawLrc && currentRawLrc.trim()) {
            const usePlain = window.confirm(
              `No synced .LRC found on LRCLIB, but official plain lyrics were found for "${data.best_plain.trackName || q}".\n\nKeep your existing timestamps and replace the text with these official lyrics?`
            );
            if (usePlain) {
              $("lrcEditorWrap")?.classList.remove("hidden");
              switchLrcEditorTab("align");
              if ($("lrcPlainInput")) $("lrcPlainInput").value = plainText;
              await runLyricsAlignPreview();
              return;
            }
          }
          toast("No synced lyrics found. Load a timed .LRC file or paste plain lyrics in Edit.", "error");
          return;
        }
        const rawLrc = data.best.syncedLyrics;
        const parsed = parseLrc(rawLrc);
        if (!parsed.length) {
          toast("Format LRC dari LRCLIB kosong.", "error");
          return;
        }
        try { localStorage.setItem(`ruka_lrc_${currentJob.id}`, rawLrc); } catch (_) {}
        saveJobLyricsToServer(currentJob.id, rawLrc);
        setLyrics(parsed, `LRCLIB · ${data.best.artistName || data.best.trackName}`, rawLrc);
        toast(`Loaded ${parsed.length} synced lines from LRCLIB!`, "success");
      } catch (err) {
        toast(err.message || "Gagal mencari di LRCLIB", "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "🔍 Auto LRC";
      }
    });
  }

  if ($("btnGenerateWhisperLrc")) {
    $("btnGenerateWhisperLrc").addEventListener("click", async () => {
      if (!currentJob || currentJob.isCloud || !healthState.ai?.whisper_available || whisperBusy) return;
      const jobId = currentJob.id;
      whisperBusy = true;
      whisperFailure = null;
      updateLyricsTools();
      const btn = $("btnGenerateWhisperLrc");
      const lang = $("whisperLangSelect")?.value || "";
      btn.disabled = true;
      btn.textContent = "Transcribing…";
      toast("Transcribing in a separate process. First use downloads the model.");
      try {
        const r = await fetch(apiUrl(`/api/jobs/${encodeURIComponent(currentJob.id)}/lyrics/whisper`), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language: lang, model_size: healthState.ai?.whisper_model ? "auto" : "small" }),
        });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || "Whisper transcription failed");

        if (currentJob?.id !== jobId) return;
        const rawLrc = data.lrc || "";
        const parsed = parseLrc(rawLrc);
        if (!parsed.length) {
          toast("Whisper tidak mendeteksi lirik vokal pada lagu ini.", "error");
          return;
        }
        try { localStorage.setItem(`ruka_lrc_${currentJob.id}`, rawLrc); } catch (_) {}
        if (lyricsOffsetSec) await saveJobLyricsToServer(jobId, rawLrc);
        if (currentJob?.id !== jobId) return;
        setLyrics(parsed, `Whisper (${data.language || "auto"})`, rawLrc);
        toast(`Generated ${parsed.length} LRC lines via Whisper (${data.device?.toUpperCase() || "AI"})!`, "success");
      } catch (err) {
        if (currentJob?.id === jobId) {
          whisperFailure = { jobId, message: err.message || "Whisper failed. Load a timed .LRC file." };
          toast(whisperFailure.message, "error");
        }
      } finally {
        whisperBusy = false;
        updateLyricsTools();
        btn.textContent = "✨ AI Whisper";
      }
    });
  }

  function updateMixerUIFrame() {
    const cur = getCurrentPlaybackTime();
    const prog = mixer.duration > 0 ? cur / mixer.duration : 0;
    $("mixerTime").textContent = `${fmtTime(cur)} / ${fmtTime(mixer.duration)}`;
    drawMixerWaveform(prog);
    if (vocalGuide && vocalGuideVisible) {
      vocalGuide.render(cur, mixer.playing);
    }
    if (currentLyrics.length) {
      renderLyricsForTime(cur);
    }

    if (mixer.playing) {
      if (cur >= mixer.duration) {
        if (vocalGuide && typeof vocalGuide.getScoreSummary === "function") {
          const summary = vocalGuide.getScoreSummary();
          if (summary.active) {
            toast(`🏆 Skor Karaoke: ${summary.pct}% (Grade ${summary.grade})!`, "success");
          }
        }
        if (karaokeQueue.length > 0 || $("chkAutoPlayNext")?.checked) {
          playNextInQueue(true);
        } else {
          stopMixer();
        }
      } else {
        mixer.rafId = requestAnimationFrame(updateMixerUIFrame);
      }
    }
  }

  async function playNextInQueue(fromEnded = false) {
    if (karaokeQueue.length > 0) {
      const nextItem = karaokeQueue.shift();
      renderKaraokeQueue();
      if (nextItem.type === "cloud" && nextItem.track) {
        await openCloudTrackInMixer(nextItem.track);
        return;
      }
      if (nextItem.type === "local" && nextItem.job) {
        const r = await fetch(apiUrl(`/api/jobs/${nextItem.job.id}`));
        if (r.ok) {
          await openJobInMixer(await r.json(), true);
          return;
        }
      }
    }
    const queue = playbackQueue.length
      ? playbackQueue
      : getFilteredJobs().filter((j) => j.status === "completed");
    if (!queue.length || !currentJob) {
      stopMixer();
      return;
    }
    const idx = queue.findIndex((j) => j.id === currentJob.id);
    const nextIdx = idx >= 0 ? idx + 1 : 0;
    if (nextIdx >= queue.length) {
      if (fromEnded) {
        stopMixer();
        toast("Reached end of folder playlist");
        return;
      }
      // Manual Next wraps around to start
      const r = await fetch(apiUrl(`/api/jobs/${queue[0].id}`));
      if (r.ok) await openJobInMixer(await r.json(), true);
      return;
    }
    const r = await fetch(apiUrl(`/api/jobs/${queue[nextIdx].id}`));
    if (r.ok) await openJobInMixer(await r.json(), true);
  }

  function startMixerPlayback(fromOffset = mixer.offset) {
    if (!Object.keys(mixer.buffers).length) return;
    ensureMixerCtx();
    stopMixerSources();

    mixer.offset = Math.max(0, Math.min(mixer.duration, fromOffset));
    mixer.startedAt = mixer.ctx.currentTime;
    mixer.playing = true;

    Object.entries(mixer.buffers).forEach(([name, buffer]) => {
      const src = mixer.ctx.createBufferSource();
      src.buffer = buffer;
      src.playbackRate.value = mixer.speed;
      if (src.detune) src.detune.value = (mixer.keyShift || 0) * 100;
      if (!mixer.gains[name]) {
        mixer.gains[name] = mixer.ctx.createGain();
        mixer.gains[name].connect(mixer.ctx.destination);
      }
      src.connect(mixer.gains[name]);
      src.start(0, mixer.offset);
      mixer.sources[name] = src;
    });

    applyMixerGains();
    $("btnMixerPlay").textContent = "❚❚";
    updateMixerUIFrame();
  }

  async function openJobInMixer(job, autoStart = false) {
    const token = ++mixerLoadToken;
    stopMixer();
    clearMixerGains();
    currentJob = job;
    setLyrics([]);
    ensureMixerCtx();
    renderJobsList();

    $("mixerTitle").textContent = job.title;
    $("mixerSubtitle").textContent =
      job.engine === "demucs"
        ? `Demucs AI (${job.model_name}) · Loading stems…`
        : "Fast DSP STFT · Loading stems…";
    $("mixerEmpty").classList.add("hidden");
    $("mixerActive").classList.remove("hidden");

    mixer.buffers = {};
    mixer.volumes = {};
    mixer.muted = {};
    mixer.solo = {};

    const allStems = getOrderedStems(job);
    // Lazy-load heavy 'original' stem only when user selects Original preset or unmutes it
    const initialStems = allStems.filter((s) => s !== "original");
    const stemsToLoad = initialStems.length ? initialStems : allStems;

    const loadedBuffers = {};
    await Promise.all(
      stemsToLoad.map(async (name) => {
        const res = await fetch(apiUrl(`/api/jobs/${job.id}/stems/${encodeURIComponent(name)}?format=wav`));
        if (!res.ok) return;
        const arr = await res.arrayBuffer();
        const decoded = await mixer.ctx.decodeAudioData(arr);
        loadedBuffers[name] = decoded;
      })
    );

    // Abort if user switched to another track while stems were still decoding
    if (token !== mixerLoadToken) return;

    Object.entries(loadedBuffers).forEach(([name, decoded]) => {
      mixer.buffers[name] = decoded;
      const g = mixer.ctx.createGain();
      g.connect(mixer.ctx.destination);
      mixer.gains[name] = g;
      mixer.volumes[name] = 1.0;
    });

    mixer.duration = Math.max(
      0,
      ...Object.values(mixer.buffers).map((b) => b.duration || 0)
    );

    $("mixerSubtitle").textContent =
      job.engine === "demucs"
        ? `Demucs AI (${job.model_name}) · ${fmtTime(mixer.duration)}`
        : `Fast DSP STFT · ${fmtTime(mixer.duration)}`;

    setQuickPreset("instrumental");
    drawMixerWaveform(0);
    $("mixerTime").textContent = `0:00 / ${fmtTime(mixer.duration)}`;

    if (vocalGuide) {
      vocalGuide.setPlaybackRate(getEffectivePlaybackRate());
      const guideBuf = mixer.buffers.vocals || mixer.buffers.original || mixer.buffers.instrumental;
      vocalGuide.loadFromBuffer(guideBuf);
    }
    setLyricsOffset(getSavedLrcOffset(job.id));
    loadSavedLyricsForJob(job.id);

    const safeTitle = job.title || "track";
    const instWav = $("btnDownloadInstWav");
    instWav.href = stemDownloadUrl(job.id, "instrumental", "wav");
    instWav.setAttribute("download", `${safeTitle}_instrumental.wav`);

    const instMp3 = $("btnDownloadInstMp3");
    instMp3.href = stemDownloadUrl(job.id, "instrumental", "mp3");
    instMp3.setAttribute("download", `${safeTitle}_instrumental.mp3`);

    const hasVocals = Boolean(job.stems?.vocals);
    const vocWav = $("btnDownloadVocalsWav");
    vocWav.classList.toggle("hidden", !hasVocals);
    if (hasVocals) {
      vocWav.href = stemDownloadUrl(job.id, "vocals", "wav");
      vocWav.setAttribute("download", `${safeTitle}_vocals.wav`);
    }
    if (autoStart) {
      startMixerPlayback(0);
    }
  }

  $("btnMixerNext").addEventListener("click", () => playNextInQueue(false));

  $("btnMixerPlay").addEventListener("click", () => {
    if (mixer.playing) {
      mixer.offset = getCurrentPlaybackTime();
      stopMixerSources();
      updateMixerUIFrame();
    } else {
      startMixerPlayback(mixer.offset >= mixer.duration - 0.05 ? 0 : mixer.offset);
    }
  });

  $("btnMixerStop").addEventListener("click", stopMixer);

  function applyTransportPitchSpeed(newSpeed, newKeyShift) {
    if (mixer.playing) {
      mixer.offset = getCurrentPlaybackTime();
      mixer.speed = newSpeed;
      mixer.keyShift = newKeyShift;
      if (vocalGuide) vocalGuide.setPlaybackRate(getEffectivePlaybackRate());
      startMixerPlayback(mixer.offset);
    } else {
      mixer.speed = newSpeed;
      mixer.keyShift = newKeyShift;
      if (vocalGuide) vocalGuide.setPlaybackRate(getEffectivePlaybackRate());
      updateMixerUIFrame();
    }
  }

  $("mixerSpeed").addEventListener("change", (e) => {
    applyTransportPitchSpeed(Number(e.target.value), mixer.keyShift);
  });

  if ($("mixerKeyShift")) {
    $("mixerKeyShift").addEventListener("change", (e) => {
      applyTransportPitchSpeed(mixer.speed, Number(e.target.value));
    });
  }

  $("mixerWaveform").addEventListener("click", (e) => {
    if (!mixer.duration) return;
    const rect = e.target.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const targetSec = ratio * mixer.duration;
    if (mixer.playing) {
      startMixerPlayback(targetSec);
    } else {
      mixer.offset = targetSec;
      updateMixerUIFrame();
    }
  });

  // Client-Side Custom Mixdown WAV Export
  function encodeWav16(audioBuffer) {
    const numCh = audioBuffer.numberOfChannels;
    const sr = audioBuffer.sampleRate;
    const len = audioBuffer.length;
    const blockAlign = numCh * 2;
    const byteLen = 44 + len * blockAlign;
    const buffer = new ArrayBuffer(byteLen);
    const view = new DataView(buffer);

    const writeStr = (off, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, byteLen - 8, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, numCh, true);
    view.setUint32(24, sr, true);
    view.setUint32(28, sr * blockAlign, true);
    view.setUint16(32, blockAlign, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, len * blockAlign, true);

    const channels = [];
    for (let c = 0; c < numCh; c++) channels.push(audioBuffer.getChannelData(c));
    let offset = 44;
    for (let i = 0; i < len; i++) {
      for (let c = 0; c < numCh; c++) {
        const s = Math.max(-1, Math.min(1, channels[c][i]));
        view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
        offset += 2;
      }
    }
    return new Blob([buffer], { type: "audio/wav" });
  }

  $("btnExportCustomMix").addEventListener("click", async () => {
    if (!currentJob || !mixer.duration) return;
    const anySolo = Object.values(mixer.solo).some(Boolean);
    const activeStems = Object.entries(mixer.buffers).filter(([name]) =>
      anySolo ? Boolean(mixer.solo[name]) : !mixer.muted[name]
    );
    if (!activeStems.length) {
      toast("Unmute or solo at least one stem to export.", "error");
      return;
    }

    toast("Rendering custom mix…");
    const sr = activeStems[0][1].sampleRate;
    const speed = mixer.speed || 1.0;
    const keyShift = mixer.keyShift || 0;
    const effectiveRate = getEffectivePlaybackRate();
    const frames = Math.max(1, Math.ceil((mixer.duration / effectiveRate) * sr));
    const offCtx = new OfflineAudioContext(2, frames, sr);
    activeStems.forEach(([name, buf]) => {
      const src = offCtx.createBufferSource();
      src.buffer = buf;
      src.playbackRate.value = speed;
      if (src.detune) src.detune.value = keyShift * 100;
      const g = offCtx.createGain();
      g.gain.value = mixer.volumes[name] ?? 1.0;
      src.connect(g);
      g.connect(offCtx.destination);
      src.start(0);
    });

    const rendered = await offCtx.startRendering();
    // Prevent clipping when multiple stems or >100% gains are summed
    let peak = 0;
    for (let c = 0; c < rendered.numberOfChannels; c++) {
      const ch = rendered.getChannelData(c);
      for (let i = 0; i < ch.length; i++) {
        const a = Math.abs(ch[i]);
        if (a > peak) peak = a;
      }
    }
    if (peak > 0.96) {
      const scale = 0.96 / peak;
      for (let c = 0; c < rendered.numberOfChannels; c++) {
        const ch = rendered.getChannelData(c);
        for (let i = 0; i < ch.length; i++) ch[i] *= scale;
      }
    }
    const blob = encodeWav16(rendered);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${currentJob.title}_custom_mix.wav`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast("Custom mix exported!", "success");
  });

  // ---------- Tab 2: Live Browser Tab Vocal Reducer ----------
  const liveReducer = new window.LiveVocalReducer();
  liveReducer.startVisualizer($("liveCanvas"), $("liveDbMeter"));

  const LIVE_PRESETS = {
    clean_karaoke: { cancel: 90, deHiss: 9500, lowXover: 135, highXover: 6800, notch: -5, bass: 2.5, treble: -1.5, sideGain: 0.68, solo: false, bypass: false },
    karaoke_max: { cancel: 100, deHiss: 8500, lowXover: 115, highXover: 7800, notch: -6, bass: 3, treble: -2, sideGain: 0.72, solo: false, bypass: false },
    bass_safe: { cancel: 92, deHiss: 10000, lowXover: 220, highXover: 6500, notch: -7, bass: 4, treble: -1, sideGain: 0.68, solo: false, bypass: false },
    vocal_solo: { cancel: 100, deHiss: 16000, lowXover: 130, highXover: 7000, notch: 0, bass: 0, treble: 0, sideGain: 0.68, solo: true, bypass: false },
    bypass: { cancel: 90, deHiss: 16000, lowXover: 135, highXover: 6800, notch: 0, bass: 0, treble: 0, sideGain: 0.68, solo: false, bypass: true },
  };

  function syncLiveSliderLabels() {
    $("liveCancelVal").textContent = `${$("liveCancel").value}%`;
    $("liveDeHissVal").textContent = `${$("liveDeHiss").value} Hz`;
    $("liveLowXoverVal").textContent = `${$("liveLowXover").value} Hz`;
    $("liveHighXoverVal").textContent = `${$("liveHighXover").value} Hz`;
    const n = Number($("liveNotch").value);
    $("liveNotchVal").textContent = `${n > 0 ? "+" : ""}${n} dB`;
    const b = Number($("liveBass").value);
    $("liveBassVal").textContent = `${b > 0 ? "+" : ""}${b} dB`;
    const t = Number($("liveTreble").value);
    $("liveTrebleVal").textContent = `${t > 0 ? "+" : ""}${t} dB`;
    $("liveVolVal").textContent = `${$("liveVol").value}%`;
  }

  function pushLiveParams() {
    syncLiveSliderLabels();
    liveReducer.updateParams({
      cancel: Number($("liveCancel").value) / 100,
      deHissHz: Number($("liveDeHiss").value),
      lowXover: Number($("liveLowXover").value),
      highXover: Number($("liveHighXover").value),
      notchDb: Number($("liveNotch").value),
      bassDb: Number($("liveBass").value),
      trebleDb: Number($("liveTreble").value),
      volume: Number($("liveVol").value) / 100,
    });
  }

  ["liveCancel", "liveDeHiss", "liveLowXover", "liveHighXover", "liveNotch", "liveBass", "liveTreble", "liveVol"].forEach((id) => {
    $(id).addEventListener("input", pushLiveParams);
  });

  function updateBypassBtn() {
    const btn = $("btnLiveBypass");
    btn.textContent = `A/B Bypass: ${liveReducer.bypass ? "ON (Original)" : "OFF"}`;
    btn.classList.toggle("active-toggle", liveReducer.bypass);
  }

  $("btnLiveBypass").addEventListener("click", () => {
    liveReducer.setBypass(!liveReducer.bypass);
    updateBypassBtn();
  });

  document.querySelectorAll("#livePresets .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const p = LIVE_PRESETS[chip.dataset.livePreset];
      if (!p) return;
      document.querySelectorAll("#livePresets .chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");

      $("liveCancel").value = p.cancel;
      $("liveDeHiss").value = p.deHiss;
      $("liveLowXover").value = p.lowXover;
      $("liveHighXover").value = p.highXover;
      $("liveNotch").value = p.notch;
      $("liveBass").value = p.bass;
      $("liveTreble").value = p.treble;
      liveReducer.updateParams({ sideGain: p.sideGain ?? 0.68 });
      liveReducer.setVocalSolo(p.solo);
      liveReducer.setBypass(p.bypass);
      updateBypassBtn();
      pushLiveParams();
    });
  });

  $("btnStartLiveCapture").addEventListener("click", async () => {
    try {
      const info = await liveReducer.startTabCapture(() => {
        $("liveStatePill").textContent = "Idle";
        $("liveStatePill").className = "pill pill-muted";
        $("btnStartLiveCapture").classList.remove("hidden");
        $("btnStopLiveCapture").classList.add("hidden");
        liveReducer.startVisualizer($("liveCanvas"), $("liveDbMeter"));
      });
      $("liveLocalBar").classList.add("hidden");
      $("liveStatePill").textContent = "LIVE";
      $("liveStatePill").className = "pill pill-live";
      $("btnStartLiveCapture").classList.add("hidden");
      $("btnStopLiveCapture").classList.remove("hidden");
      liveReducer.startVisualizer($("liveCanvas"), $("liveDbMeter"));
      toast(`Capturing: ${info.label}`, "success");
    } catch (err) {
      toast(err.message || "Capture cancelled", "error");
    }
  });

  $("btnStopLiveCapture").addEventListener("click", () => {
    liveReducer.stop();
    $("liveStatePill").textContent = "Idle";
    $("liveStatePill").className = "pill pill-muted";
    $("btnStartLiveCapture").classList.remove("hidden");
    $("btnStopLiveCapture").classList.add("hidden");
    liveReducer.startVisualizer($("liveCanvas"), $("liveDbMeter"));
  });

  let liveLocalObjectUrl = null;
  $("liveLocalFile").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (liveLocalObjectUrl) URL.revokeObjectURL(liveLocalObjectUrl);
    const url = URL.createObjectURL(file);
    liveLocalObjectUrl = url;
    const audioEl = $("liveLocalAudio");
    audioEl.src = url;
    $("liveLocalName").textContent = file.name;
    $("liveLocalBar").classList.remove("hidden");
    liveReducer.attachLocalAudio(audioEl);
    liveReducer.startVisualizer($("liveCanvas"), $("liveDbMeter"));
    $("liveStatePill").textContent = "LOCAL PREVIEW";
    $("liveStatePill").className = "pill pill-ok";
    $("btnStartLiveCapture").classList.remove("hidden");
    $("btnStopLiveCapture").classList.add("hidden");
    audioEl.play().catch(() => {});
  });

  // ---------- Tab 3: YouTube Music Hub ----------
  let bookmarks = [];

  async function sendYoutubeTrackToAi(track, triggerBtn = null) {
    if (!track || !track.video_id) return;
    const origText = triggerBtn ? triggerBtn.textContent : "";
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "⏳…";
    }
    toast(`Mengunduh "${track.title}" dari YouTube ke AI Studio…`);

    // Switch to Studio tab & show progress bar
    const studioTabBtn = document.querySelector('.tab-btn[data-tab="studio"]');
    if (studioTabBtn) studioTabBtn.click();
    $("synthesisDirectDownload").classList.add("hidden");
    $("jobProgressWrap").classList.remove("hidden");
    $("jobProgressText").textContent = `Downloading from YouTube: ${track.title}…`;
    $("jobProgressPct").textContent = "5%";
    $("jobProgressFill").style.width = "5%";

    try {
      const payload = {
        video_id: track.video_id,
        engine: $("engineSelect") ? $("engineSelect").value : "demucs",
        mode: $("modeSelect") ? $("modeSelect").value : "2stems",
        model_name: $("modelSelect") ? $("modelSelect").value : "htdemucs",
        strength: $("dspStrength") ? Number($("dspStrength").value) : 0.88,
        low_cut_hz: $("dspLowCut") ? Number($("dspLowCut").value) : 150,
        high_cut_hz: $("dspHighCut") ? Number($("dspHighCut").value) : 6500,
        folder_id: typeof activeFolderFilter === "string" && activeFolderFilter !== "__all__" && activeFolderFilter !== "__unfiled__" ? activeFolderFilter : "",
      };
      const res = await fetch(apiUrl("/api/youtube/separate"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await readJsonSafe(res);
      if (!res.ok) throw new Error(data.detail || `Gagal memproses audio YouTube (HTTP ${res.status})`);

      toast(`Separasi AI dimulai: ${data.title}`, "success");
      pollJob(data.id);
      loadJobs();
    } catch (err) {
      toast(err.message || "Gagal mengunduh dari YouTube", "error");
      $("jobProgressWrap").classList.add("hidden");
    } finally {
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = origText;
      }
    }
  }

  function renderTrackList(container, tracks, isBookmarks = false) {
    const canDownloadYoutube = Boolean(
      healthState.youtube?.download_available && !healthState.deployment?.is_vercel
    );
    if (!tracks.length) {
      container.innerHTML = `<p class="muted small">${
        isBookmarks ? "No saved tracks yet." : "No matching songs found."
      }</p>`;
      return;
    }

    container.innerHTML = tracks
      .map(
        (t, idx) => `
          <div class="track-item">
            <img class="track-thumb" src="${escapeHtml(safeUrl(t.thumbnail || ""))}" alt="" loading="lazy" />
            <div class="track-meta">
              <div class="track-title" title="${escapeHtml(t.title)}">${escapeHtml(t.title)}</div>
              <div class="track-sub">
                ${escapeHtml(t.artist || "Unknown")}${t.duration ? ` · ${escapeHtml(t.duration)}` : ""}
              </div>
            </div>
            <div class="track-actions">
              <button class="btn btn-primary btn-sm" data-preview="${idx}">▶</button>
              <a class="btn btn-secondary btn-sm" href="${escapeHtml(safeUrl(t.yt_music_url))}" target="_blank" rel="noopener" title="Open in YouTube Music">YT Music</a>
              ${
                canDownloadYoutube
                  ? `<button class="btn btn-primary btn-sm" type="button" data-send-ai="${idx}" title="Unduh dari YouTube lalu langsung pisahkan vokal dengan AI">✨ AI</button>
                     <a class="btn btn-ghost btn-sm" href="${escapeHtml(apiUrl(`/api/youtube/download/${encodeURIComponent(t.video_id)}`))}" title="Download authorized YouTube audio as MP3" data-download-mp3>MP3 ↓</a>`
                  : ""
              }
              ${
                isBookmarks
                  ? `<button class="btn btn-ghost btn-sm" data-unsave="${escapeHtml(t.video_id)}">✕</button>`
                  : `<button class="btn btn-ghost btn-sm" data-save="${idx}" title="Save to queue">＋</button>`
              }
            </div>
          </div>
        `
      )
      .join("");

    container.querySelectorAll("[data-preview]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const track = tracks[Number(btn.dataset.preview)];
        if (track) previewTrack(track);
      });
    });

    container.querySelectorAll("[data-send-ai]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const track = tracks[Number(btn.dataset.sendAi)];
        if (track) sendYoutubeTrackToAi(track, btn);
      });
    });

    container.querySelectorAll("[data-save]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const track = tracks[Number(btn.dataset.save)];
        if (!track) return;
        const r = await fetch(apiUrl("/api/youtube/bookmarks"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(track),
        });
        if (r.ok) {
          const data = await r.json();
          bookmarks = data.bookmarks || [];
          renderBookmarks();
          toast("Saved to queue!", "success");
        }
      });
    });

    container.querySelectorAll("[data-unsave]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const vid = btn.dataset.unsave;
        const r = await fetch(apiUrl(`/api/youtube/bookmarks/${encodeURIComponent(vid)}`), { method: "DELETE" });
        if (r.ok) {
          const data = await r.json();
          bookmarks = data.bookmarks || [];
          renderBookmarks();
        }
      });
    });
  }

  function previewTrack(track) {
    $("ytPlayerWrap").innerHTML = `
      <iframe
        src="${escapeHtml(safeUrl(track.embed_url))}"
        allow="autoplay; encrypted-media; picture-in-picture"
        allowfullscreen
        title="${escapeHtml(track.title)}"
      ></iframe>
    `;
    const np = $("ytNowPlaying");
    np.classList.remove("hidden");
    const canDownload = Boolean(
      healthState.youtube?.download_available && !healthState.deployment?.is_vercel
    );
    np.innerHTML = `
      <div>
        <strong>${escapeHtml(track.title)}</strong>
        <span class="muted"> · ${escapeHtml(track.artist || "")}</span>
      </div>
      <div class="track-actions">
        ${
          canDownload
            ? `<button class="btn btn-primary btn-sm" type="button" id="btnPreviewSendAi" title="Unduh dari YouTube lalu langsung pisahkan vokal dengan AI">✨ Proses ke AI</button>
               <a class="btn btn-ghost btn-sm" href="${escapeHtml(apiUrl(`/api/youtube/download/${encodeURIComponent(track.video_id)}`))}" title="Download authorized YouTube audio as MP3" data-download-mp3>MP3 ↓</a>`
            : ""
        }
        <a href="${escapeHtml(safeUrl(track.yt_music_url))}" target="_blank" rel="noopener">Open in YouTube Music ↗</a>
      </div>
    `;
    const btnAi = $("btnPreviewSendAi");
    if (btnAi) {
      btnAi.addEventListener("click", () => sendYoutubeTrackToAi(track, btnAi));
    }
  }

  function renderBookmarks() {
    $("bookmarkCount").textContent = String(bookmarks.length);
    renderTrackList($("bookmarksList"), bookmarks, true);
  }

  async function loadBookmarks() {
    try {
      const r = await fetch(apiUrl("/api/youtube/bookmarks"));
      if (r.ok) {
        bookmarks = (await r.json()).bookmarks || [];
        renderBookmarks();
      }
    } catch (_) {}
  }

  $("btnToggleYtSettings").addEventListener("click", () => {
    $("ytSettingsBox").classList.toggle("hidden");
  });

  $("btnSaveYtKey").addEventListener("click", async () => {
    const key = $("ytApiKeyInput").value.trim();
    const r = await fetch(apiUrl("/api/youtube/settings"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: key }),
    });
    if (r.ok) {
      $("ytApiKeyInput").value = "";
      $("ytSettingsBox").classList.add("hidden");
      toast("YouTube API key saved!", "success");
      loadHealth();
    } else {
      const err = await r.json().catch(() => ({}));
      toast(err.detail || "Could not save API key", "error");
    }
  });

  $("btnClearYtKey").addEventListener("click", async () => {
    const r = await fetch(apiUrl("/api/youtube/settings"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: "" }),
    });
    if (r.ok) {
      toast("API key cleared");
      loadHealth();
    } else {
      const err = await r.json().catch(() => ({}));
      toast(err.detail || "Could not clear API key", "error");
    }
  });

  $("btnJumpToLive").addEventListener("click", () => switchTab("live"));

  $("ytSearchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("ytSearchInput").value.trim();
    if (!q) return;
    $("ytResults").innerHTML = `<div class="empty-state compact"><p>Searching YouTube Music metadata…</p></div>`;
    $("ytResultsMeta").classList.add("hidden");
    try {
      const r = await fetch(apiUrl(`/api/youtube/search?q=${encodeURIComponent(q)}&limit=15`));
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Search failed");
      $("ytResultsMeta").textContent = `${data.tracks.length} songs · source: ${data.source} (metadata only)`;
      $("ytResultsMeta").classList.remove("hidden");
      if (data.warning) toast(data.warning, "error");
      renderTrackList($("ytResults"), data.tracks || []);
    } catch (err) {
      $("ytResults").innerHTML = `<div class="empty-state compact"><p>${escapeHtml(err.message)}</p></div>`;
      toast(err.message, "error");
    }
  });

  $("ytPlaylistForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = $("ytPlaylistInput").value.trim();
    if (!url) return;
    $("ytResults").innerHTML = `<div class="empty-state compact"><p>Loading playlist metadata…</p></div>`;
    $("ytResultsMeta").classList.add("hidden");
    try {
      const r = await fetch(apiUrl(`/api/youtube/playlist?url=${encodeURIComponent(url)}`));
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Playlist load failed");
      $("ytResultsMeta").textContent = `Playlist: ${data.title} (${data.tracks.length} tracks · ${data.source})`;
      $("ytResultsMeta").classList.remove("hidden");
      if (data.warning) toast(data.warning, "error");
      renderTrackList($("ytResults"), data.tracks || []);
    } catch (err) {
      $("ytResults").innerHTML = `<div class="empty-state compact"><p>${escapeHtml(err.message)}</p></div>`;
      toast(err.message, "error");
    }
  });

  // Guard MP3 download links when ffmpeg is unavailable
  ["synthDownloadMp3", "btnDownloadInstMp3"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("click", (e) => {
      if (healthState.ai && healthState.ai.ffmpeg_available === false) {
        e.preventDefault();
        toast("MP3 export membutuhkan ffmpeg. Silakan download format WAV.", "error");
      }
    });
  });

  // ---------- Remote AI Backend URL UI ----------
  function syncBackendUI() {
    const input = $("backendUrlInput");
    const label = $("backendModeLabel");
    const btn = $("btnToggleBackend");
    if (input) input.value = backendBaseUrl;
    if (label) {
      label.textContent = backendBaseUrl
        ? `Connected: ${backendBaseUrl}`
        : "Default (server ini)";
    }
    if (btn) {
      btn.classList.toggle("active-toggle", Boolean(backendBaseUrl));
      btn.textContent = backendBaseUrl ? "🔌 Remote GPU" : "🔌 Backend";
    }
  }

  async function applyBackendUrl(newUrl) {
    backendBaseUrl = normalizeBackendUrl(newUrl);
    try {
      if (backendBaseUrl) localStorage.setItem("ruka_backend_url", backendBaseUrl);
      else localStorage.removeItem("ruka_backend_url");
    } catch (_) {}
    appliedDefaultEngine = false;
    syncBackendUI();
    const ok = await loadHealth(2);
    if (ok) {
      await Promise.all([loadPlaylists(), loadJobs(), loadBookmarks(), loadRvcModels()]);
      if ($("backendConfigBar")) $("backendConfigBar").classList.add("hidden");
      toast(
        backendBaseUrl ? `Connected to ${backendBaseUrl}` : "Reset ke server bawaan",
        "success"
      );
    } else {
      toast(
        "Gagal terhubung ke backend. Pastikan Cell 4 Colab masih berjalan; jika baru start, tunggu 5–10 detik lalu klik Connect lagi.",
        "error"
      );
    }
  }

  if ($("btnToggleBackend")) {
    $("btnToggleBackend").addEventListener("click", () => {
      syncBackendUI();
      $("backendConfigBar").classList.toggle("hidden");
    });
  }
  if ($("btnSaveBackendUrl")) {
    $("btnSaveBackendUrl").addEventListener("click", () => {
      applyBackendUrl($("backendUrlInput").value);
    });
  }
  if ($("btnClearBackendUrl")) {
    $("btnClearBackendUrl").addEventListener("click", () => {
      applyBackendUrl("");
    });
  }
  syncBackendUI();

  // ---------- Cloud Karaoke Library (Firestore + Cloudflare R2) ----------
  function getCloudPin() {
    try { return localStorage.getItem("ruka_cloud_pin") || ""; } catch (_) { return ""; }
  }

  async function openCloudTrackInMixer(track) {
    const token = ++mixerLoadToken;
    if (track.privateInvite) {
      try {
        const fresh = await RukaInvite.read(invite, _nativeFetch);
        if (token !== mixerLoadToken) return;
        track = fresh.find(item => item.id === track.id);
        if (!track) throw new Error("Unavailable");
      } catch {
        if (token === mixerLoadToken) toast("Invite unavailable. Check the connection or request a new invite.", "error");
        return;
      }
    }
    stopMixer();
    clearMixerGains();

    const syntheticJob = {
      id: `cloud_${track.id}`,
      privateInvite: track.privateInvite,
      title: track.title || "Cloud Track",
      engine: track.engine || "demucs",
      model_name: track.model_name || "Cloud",
      stems: {
        instrumental: "instrumental.mp3",
        ...(track.vocals_url ? { vocals: "vocals.mp3" } : {}),
        ...(track.original_url ? { original: "original.mp3" } : {}),
      },
      cloudStemUrls: {
        instrumental: track.instrumental_url || "",
        vocals: track.vocals_url || "",
        original: track.original_url || "",
      },
      isCloud: true,
    };
    currentJob = syntheticJob;
    vocalGuide?.clear();
    setLyrics([]);
    ensureMixerCtx();

    $("mixerTitle").textContent = `☁ ${syntheticJob.title}`;
    $("mixerSubtitle").textContent = "Cloud Library · Loading MP3 stems…";
    $("mixerEmpty").classList.add("hidden");
    $("mixerActive").classList.remove("hidden");

    mixer.buffers = {};
    mixer.volumes = {};
    mixer.muted = {};
    mixer.solo = {};

    const stemUrls = [["instrumental", track.instrumental_url]];
    if (track.vocals_url) stemUrls.push(["vocals", track.vocals_url]);

    const loadedBuffers = {};
    await Promise.all(
      stemUrls.map(async ([name, url]) => {
        if (!url) return;
        const res = await fetch(url, RukaInvite.options);
        if (!res.ok) return;
        const arr = await res.arrayBuffer();
        const decoded = await mixer.ctx.decodeAudioData(arr);
        loadedBuffers[name] = decoded;
      })
    );

    if (token !== mixerLoadToken) return;
    if (!Object.keys(loadedBuffers).length) {
      toast("Gagal memuat audio dari Cloud Storage (cek CORS/akses publik bucket).", "error");
      return;
    }

    Object.entries(loadedBuffers).forEach(([name, decoded]) => {
      mixer.buffers[name] = decoded;
      const g = mixer.ctx.createGain();
      g.connect(mixer.ctx.destination);
      mixer.gains[name] = g;
      mixer.volumes[name] = 1.0;
    });

    mixer.duration = Math.max(0, ...Object.values(mixer.buffers).map((b) => b.duration || 0));
    $("mixerSubtitle").textContent = `☁ Cloud Karaoke · ${fmtTime(mixer.duration)}${track.folder_name ? ` · 📁 ${track.folder_name}` : ""}`;

    setQuickPreset("instrumental");
    drawMixerWaveform(0);
    $("mixerTime").textContent = `0:00 / ${fmtTime(mixer.duration)}`;

    if (vocalGuide) {
      vocalGuide.setPlaybackRate(getEffectivePlaybackRate());
      if (track.privateInvite) {
        vocalGuide.loadSharedGuide(track.guide);
      } else {
        vocalGuide.loadFromBuffer(mixer.buffers.vocals || mixer.buffers.instrumental);
      }
    }

    setLyricsOffset(Number(track.lrc_offset || 0));
    if (track.lrc) {
      const parsed = parseLrc(track.lrc);
      setLyrics(parsed, "Cloud", track.lrc);
    } else {
      setLyrics([]);
    }

    const safeTitle = syntheticJob.title || "track";
    $("btnDownloadInstWav").href = track.instrumental_url;
    $("btnDownloadInstWav").setAttribute("download", `${safeTitle}_instrumental.mp3`);
    $("btnDownloadInstMp3").href = track.instrumental_url;
    $("btnDownloadInstMp3").setAttribute("download", `${safeTitle}_instrumental.mp3`);
    const vocBtn = $("btnDownloadVocalsWav");
    vocBtn.classList.toggle("hidden", !track.vocals_url);
    if (track.vocals_url) {
      vocBtn.href = track.vocals_url;
      vocBtn.setAttribute("download", `${safeTitle}_vocals.mp3`);
    }

    startMixerPlayback(0);
  }

  function syncCloudFolderFilterOptions() {
    const sel = $("cloudFolderFilter");
    if (!sel) return;
    const prev = sel.value;
    const folders = Array.from(
      new Set(cloudTracks.map((t) => (t.folder_name || "").trim()).filter(Boolean))
    ).sort();
    sel.innerHTML =
      `<option value="">Semua Folder</option>` +
      folders.map((f) => `<option value="${escapeHtml(f)}">📁 ${escapeHtml(f)}</option>`).join("");
    if (folders.includes(prev)) sel.value = prev;
  }

  function updateCloudQuotaBadge() {
    const badge = $("cloudQuotaBadge");
    if (!badge) return;
    const count = cloudTracks.length;
    if (invite) {
      badge.textContent = "Private · " + count + " tracks";
      return;
    }
    let estMb = 0;
    for (const t of cloudTracks) {
      const dur = Number(t.duration_sec || 220);
      const kbps = t.original_url ? 448 : 320;
      estMb += (dur * (kbps / 8)) / 1024;
    }
    badge.textContent = count
      ? `${count} lagu · ~${Math.round(estMb)} MB / 1 GB`
      : "0 lagu";
  }

  function renderCloudTracks() {
    const container = $("cloudTracksList");
    if (!container) return;
    cloudTrackIds = new Set(cloudTracks.map((t) => t.id));
    updateCloudQuotaBadge();
    syncCloudFolderFilterOptions();

    if (!cloudTracks.length) {
      container.innerHTML = `<p class="muted small">Belum ada lagu di Cloud Library. Proses lagu di laptop lalu klik <strong>☁ Publish</strong>.</p>`;
      return;
    }

    const q = ($("cloudSearchInput")?.value || "").trim().toLowerCase();
    const folderFilter = ($("cloudFolderFilter")?.value || "").trim();
    const filtered = cloudTracks.filter((t) => {
      if (folderFilter && (t.folder_name || "").trim() !== folderFilter) return false;
      if (q) {
        const hay = `${t.title || ""} ${t.folder_name || ""} ${t.published_by || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<p class="muted small">Tidak ada lagu Cloud yang cocok dengan pencarian/filter.</p>`;
      return;
    }

    const canDelete = !invite && healthState.cloud?.publish_configured && healthState.deployment?.can_publish_cloud;
    container.innerHTML = filtered
      .map(
        (t) => `
          <div class="job-item">
            <div class="job-info">
              <div class="job-title">☁ ${escapeHtml(t.title || "Untitled")}</div>
              <div class="job-meta">
                <span class="pill pill-ok" style="padding:2px 7px;margin-right:6px;">Cloud MP3</span>
                ${t.folder_name ? `📁 ${escapeHtml(t.folder_name)} · ` : ""}${t.duration_sec ? fmtTime(t.duration_sec) : "—"}${t.original_url ? " · 🎵 Orig" : ""}${t.lrc ? " · 📄 LRC" : ""}${t.guide ? " · Vocal guide" : ""}${t.published_by ? ` · 👤 ${escapeHtml(t.published_by)}` : ""}
              </div>
            </div>
            <div class="job-actions">
              <button class="btn btn-ghost btn-sm" data-queue-cloud="${escapeHtml(t.id)}" title="Tambahkan ke antrean Karaoke">+ Queue</button>
              <a class="btn btn-secondary btn-sm" href="${escapeHtml(safeUrl(t.instrumental_url || ""))}" target="_blank" rel="noopener" download>↓ MP3</a>
              <button class="btn btn-primary btn-sm" data-play-cloud="${escapeHtml(t.id)}">Play</button>
              ${canDelete ? `<button class="btn btn-ghost btn-sm" data-del-cloud="${escapeHtml(t.id)}">Unpublish</button>` : ""}
            </div>
          </div>
        `
      )
      .join("");

    container.querySelectorAll("[data-play-cloud]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const track = cloudTracks.find((x) => x.id === btn.dataset.playCloud);
        if (track) openCloudTrackInMixer(track);
      });
    });

    container.querySelectorAll("[data-queue-cloud]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const track = cloudTracks.find((x) => x.id === btn.dataset.queueCloud);
        if (track) addToKaraokeQueue({ type: "cloud", id: track.id, title: track.title || "Untitled", track });
      });
    });

    container.querySelectorAll("[data-del-cloud]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.delCloud;
        if (!window.confirm("Hapus lagu ini dari Cloud Library (Firestore + Storage)?")) return;
        const doDel = async () => {
          const headers = {};
          const pin = getCloudPin();
          if (pin) headers["X-Ruka-Pin"] = pin;
          return fetch(apiUrl(`/api/cloud/tracks/${encodeURIComponent(id)}`), { method: "DELETE", headers });
        };
        let r = await doDel();
        if (r.status === 401) {
          const entered = window.prompt("Masukkan PIN Cloud Library untuk Unpublish:");
          if (entered) {
            try { localStorage.setItem("ruka_cloud_pin", entered.trim()); } catch (_) {}
            r = await doDel();
          }
        }
        if (r.ok) {
          toast("Removed from Cloud Library");
          await loadCloudTracks();
          renderJobsList();
        } else {
          const err = await r.json().catch(() => ({}));
          toast(err.detail || "Gagal menghapus dari Cloud", "error");
        }
      });
    });
  }

  function clearInvite() {
    invite = "";
    cloudVersion++;
    ++mixerLoadToken;
    $("friendLink").value = "";
    $("leaveFriends").classList.add("hidden");
    karaokeQueue = karaokeQueue.filter(item => !item.track?.privateInvite);
    renderKaraokeQueue();
    if (currentJob?.privateInvite) {
      stopMixer();
      clearMixerGains();
      mixer.buffers = {};
      currentJob = null;
      vocalGuide?.clear();
      setLyrics([]);
      $("lrcEditorTextarea").value = "";
      $("mixerActive").classList.add("hidden");
      $("mixerEmpty").classList.remove("hidden");
      for (const id of ["btnDownloadInstWav", "btnDownloadInstMp3"]) $(id).removeAttribute("href");
    }
    cloudTracks = [];
    cloudTrackIds.clear();
    $("cloudTracksList").replaceChildren();
    $("cloudQuotaBadge").textContent = "";
    $("cloudSearchInput").value = "";
    syncCloudFolderFilterOptions();
  }

  $("friendLink").addEventListener("keydown", event => {
    if (event.key === "Enter") $("joinFriends").click();
  });
  $("joinFriends").addEventListener("click", async () => {
    const link = $("friendLink").value.trim();
    if (!link) return;
    clearInvite();
    invite = link;
    $("leaveFriends").classList.remove("hidden");
    $("btnCloudPin").classList.add("hidden");
    renderJobsList();
    await loadCloudTracks();
  });
  $("leaveFriends").addEventListener("click", () => {
    clearInvite();
    renderJobsList();
    loadCloudTracks();
  });

  async function loadCloudTracks() {
    const version = ++cloudVersion;
    if (invite) {
      try {
        const tracks = await RukaInvite.read(invite, _nativeFetch);
        if (version !== cloudVersion) return;
        cloudTracks = tracks;
        renderCloudTracks();
        if (!tracks.length) $("cloudTracksList").textContent = "This private library is empty.";
      } catch {
        if (version !== cloudVersion) return;
        clearInvite();
        renderJobsList();
        $("cloudTracksList").textContent = "Invite unavailable. Check your code and connection, or request a new invite.";
      }
      return;
    }
    const container = $("cloudTracksList");
    if (!container) return;
    try {
      const headers = {};
      const pin = getCloudPin();
      if (pin) headers["X-Ruka-Pin"] = pin;

      let r;
      try {
        r = await fetch(apiUrl("/api/cloud/tracks"), { headers });
      } catch (err) {
        if (backendBaseUrl) {
          r = await fetch("/api/cloud/tracks", { headers });
        } else {
          throw err;
        }
      }
      if (!r.ok && backendBaseUrl && r.status !== 401) {
        r = await fetch("/api/cloud/tracks", { headers });
      }

      if (version !== cloudVersion) return;
      if (r.status === 401) {
        if ($("btnCloudPin")) $("btnCloudPin").classList.remove("hidden");
        container.innerHTML = `<p class="muted small">Cloud Library dikunci dengan PIN. Klik <strong>🔒 Enter PIN</strong> di kanan atas.</p>`;
        return;
      }
      if (!r.ok) {
        const errBody = await r.json().catch(() => ({}));
        const detail = errBody.detail || `HTTP ${r.status}`;
        if (version !== cloudVersion) return;
        container.innerHTML = `<p class="muted small">Gagal memuat Cloud Library: ${escapeHtml(detail)}</p>`;
        return;
      }
      const data = await r.json();
      if (version !== cloudVersion) return;
      if ($("btnCloudPin")) $("btnCloudPin").classList.add("hidden");
      if (data.status && !data.status.configured) {
        container.innerHTML = `<p class="muted small">Open a private invite above. No cloud keys are needed.</p>`;
        return;
      }
      cloudTracks = data.tracks || [];
      renderCloudTracks();
      renderJobsList();
    } catch (err) {
      if (version !== cloudVersion) return;
      container.innerHTML = `<p class="muted small">Gagal menghubungi server Cloud Library: ${escapeHtml(err?.message || "Network error")}</p>`;
    }
  }

  if ($("btnRefreshCloud")) {
    $("btnRefreshCloud").addEventListener("click", loadCloudTracks);
  }
  if ($("btnCloudPin")) {
    $("btnCloudPin").addEventListener("click", async () => {
      const pin = window.prompt("Masukkan PIN Cloud Library:");
      if (!pin) return;
      try { localStorage.setItem("ruka_cloud_pin", pin.trim()); } catch (_) {}
      await loadCloudTracks();
    });
  }

  if ($("cloudSearchInput")) {
    $("cloudSearchInput").addEventListener("input", renderCloudTracks);
  }
  if ($("cloudFolderFilter")) {
    $("cloudFolderFilter").addEventListener("change", renderCloudTracks);
  }

  // ---------- RVC Anime/Game Voice Cover ----------
  let rvcModels = [];

  function renderRvcModels() {
    const sel = $("rvcModelSelect");
    const badge = $("rvcStatusBadge");
    if (!sel) return;
    const prev = sel.value;
    if (!rvcModels.length) {
      sel.innerHTML = `<option value="">Belum ada model RVC (klik ＋ Tambah Model)</option>`;
    } else {
      sel.innerHTML = rvcModels
        .map(
          (m) =>
            `<option value="${escapeHtml(m.id)}">${escapeHtml(m.name)} (${m.size_mb} MB${m.index_file ? " · +index" : ""})</option>`
        )
        .join("");
      if (prev && rvcModels.some((m) => m.id === prev)) sel.value = prev;
    }
    if (badge) {
      const avail = Boolean(healthState.rvc?.available);
      if (healthState.deployment?.is_vercel) {
        badge.textContent = "Butuh GPU Backend";
        badge.className = "pill pill-warn small";
      } else if (avail) {
        badge.textContent = `RVC Ready (${rvcModels.length} model)`;
        badge.className = "pill pill-ok small";
      } else {
        badge.textContent = "RVC belum terpasang";
        badge.className = "pill pill-warn small";
      }
    }
  }

  async function loadRvcModels() {
    try {
      const res = await fetch(apiUrl("/api/rvc/models"));
      if (!res.ok) return;
      const data = await res.json();
      rvcModels = data.models || [];
      if (healthState) {
        healthState.rvc = {
          available: Boolean(data.available),
          models_count: rvcModels.length,
        };
      }
      renderRvcModels();
    } catch (_) {
      renderRvcModels();
    }
  }

  if ($("btnToggleRvcImport")) {
    $("btnToggleRvcImport").addEventListener("click", () => {
      $("rvcImportBox").classList.toggle("hidden");
    });
  }

  if ($("rvcPitchSlider")) {
    $("rvcPitchSlider").addEventListener("input", () => {
      const v = Number($("rvcPitchSlider").value);
      $("rvcPitchVal").textContent = `${v > 0 ? `+${v}` : v} st`;
    });
  }
  document.querySelectorAll("[data-rvc-pitch]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const v = Number(btn.dataset.rvcPitch);
      if ($("rvcPitchSlider")) {
        $("rvcPitchSlider").value = String(v);
        $("rvcPitchVal").textContent = `${v > 0 ? `+${v}` : v} st`;
      }
    });
  });
  if ($("rvcIndexSlider")) {
    $("rvcIndexSlider").addEventListener("input", () => {
      $("rvcIndexVal").textContent = Number($("rvcIndexSlider").value).toFixed(2);
    });
  }

  if ($("btnImportRvcUrl")) {
    $("btnImportRvcUrl").addEventListener("click", async () => {
      const name = ($("rvcModelNameInput").value || "").trim();
      const url = ($("rvcModelUrlInput").value || "").trim();
      if (!url) return toast("Masukkan URL .zip atau .pth model RVC dulu.", "error");
      const btn = $("btnImportRvcUrl");
      btn.disabled = true;
      btn.textContent = "Mengunduh…";
      try {
        const res = await fetch(apiUrl("/api/rvc/models/import-url"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name || "Anime Voice", url }),
        });
        const data = await readJsonSafe(res);
        if (!res.ok) throw new Error(data.detail || "Gagal mengimpor model RVC");
        rvcModels = data.models || [];
        renderRvcModels();
        if (data.model?.id) $("rvcModelSelect").value = data.model.id;
        $("rvcModelNameInput").value = "";
        $("rvcModelUrlInput").value = "";
        $("rvcImportBox").classList.add("hidden");
        toast(`Model RVC siap: ${data.model?.name || "OK"}`, "success");
      } catch (err) {
        toast(err.message || "Gagal import URL model RVC", "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Import URL";
      }
    });
  }

  if ($("btnUploadRvcFile")) {
    $("btnUploadRvcFile").addEventListener("click", async () => {
      const fileInput = $("rvcModelFileInput");
      const file = fileInput?.files?.[0];
      if (!file) return toast("Pilih file .zip atau .pth dulu.", "error");
      const name = ($("rvcModelNameInput").value || "").trim();
      const fd = new FormData();
      fd.append("file", file);
      fd.append("name", name);
      const btn = $("btnUploadRvcFile");
      btn.disabled = true;
      btn.textContent = "Uploading…";
      try {
        const res = await fetch(apiUrl("/api/rvc/models/upload"), { method: "POST", body: fd });
        const data = await readJsonSafe(res);
        if (!res.ok) throw new Error(data.detail || "Gagal upload model RVC");
        rvcModels = data.models || [];
        renderRvcModels();
        if (data.model?.id) $("rvcModelSelect").value = data.model.id;
        fileInput.value = "";
        $("rvcModelNameInput").value = "";
        $("rvcImportBox").classList.add("hidden");
        toast(`Model RVC terpasang: ${data.model?.name || "OK"}`, "success");
      } catch (err) {
        toast(err.message || "Gagal upload model RVC", "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Upload .zip/.pth";
      }
    });
  }

  if ($("btnDeleteRvcModel")) {
    $("btnDeleteRvcModel").addEventListener("click", async () => {
      const modelId = $("rvcModelSelect").value;
      if (!modelId) return;
      if (!window.confirm(`Hapus model RVC "${modelId}"?`)) return;
      try {
        const res = await fetch(apiUrl(`/api/rvc/models/${encodeURIComponent(modelId)}`), {
          method: "DELETE",
        });
        const data = await readJsonSafe(res);
        if (!res.ok) throw new Error(data.detail || "Gagal menghapus model");
        rvcModels = data.models || [];
        renderRvcModels();
        toast("Model RVC dihapus.", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  if ($("btnRunRvcCover")) {
    $("btnRunRvcCover").addEventListener("click", async () => {
      if (!currentJob || !currentJob.id) {
        return toast("Buka track hasil separasi Demucs di Mixer dulu.", "error");
      }
      const modelId = $("rvcModelSelect").value;
      if (!modelId) {
        return toast("Pilih atau tambah model RVC terlebih dahulu.", "error");
      }
      const btn = $("btnRunRvcCover");
      const statusEl = $("rvcRunStatus");
      btn.disabled = true;
      btn.textContent = "⏳ Memproses RVC…";
      if (statusEl) statusEl.textContent = "Mengonversi vokal dengan GPU… (±15–40 detik)";
      try {
        const res = await fetch(apiUrl(`/api/jobs/${encodeURIComponent(currentJob.id)}/rvc`), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            model_id: modelId,
            f0_up_key: Number($("rvcPitchSlider")?.value || 0),
            f0_method: "rmvpe",
            index_rate: Number($("rvcIndexSlider")?.value || 0.75),
          }),
        });
        const data = await readJsonSafe(res);
        if (!res.ok) throw new Error(data.detail || "Konversi RVC gagal");
        toast(`AI Cover selesai! (${data.job?.rvc?.model_name || modelId})`, "success");
        if (statusEl) statusEl.textContent = `✅ Selesai (${data.job?.rvc?.model_name || modelId})`;
        await loadJobs();
        if (data.job) await openJobInMixer(data.job);
      } catch (err) {
        toast(err.message || "Gagal membuat AI Cover RVC", "error");
        if (statusEl) statusEl.textContent = `❌ ${err.message || "Error"}`;
      } finally {
        btn.disabled = false;
        btn.textContent = "✨ Generate AI Cover";
      }
    });
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // ---------- Boot ----------
  syncLiveSliderLabels();
  loadHealth().then(() => loadRvcModels());
  loadPlaylists();
  loadJobs();
  loadBookmarks();
  loadCloudTracks();
})();
