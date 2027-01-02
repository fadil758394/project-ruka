(() => {
  "use strict";

  const STORAGE_KEY = "ruka_notifications_enabled";
  const DEFAULT_TITLE = document.title;
  let titleResetTimer = null;

  function isEnabled() {
    try {
      const v = localStorage.getItem(STORAGE_KEY);
      return v === null ? true : v === "true";
    } catch (_) {
      return true;
    }
  }

  function setEnabled(enabled) {
    try {
      localStorage.setItem(STORAGE_KEY, enabled ? "true" : "false");
    } catch (_) {}
    updateToggleButton();
  }

  function updateToggleButton() {
    const btn = document.getElementById("btnToggleNotify");
    if (!btn) return;
    const on = isEnabled();
    btn.textContent = on ? "🔔 Notify" : "🔕 Muted";
    btn.title = on
      ? "Notifications ON (chime + browser/desktop alert when jobs finish). Click to mute."
      : "Notifications muted. Click to enable.";
  }

  function requestPermission() {
    if (!isEnabled()) return;
    try {
      if (typeof Notification !== "undefined" && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
    } catch (_) {}
  }

  function playChime(ok = true) {
    if (!isEnabled()) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const now = ctx.currentTime;
      const notes = ok ? [523.25, 659.25, 783.99] : [392.0, 311.13];
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.11);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.08, now + idx * 0.11 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.32);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.11);
        osc.stop(now + idx * 0.11 + 0.34);
      });
      setTimeout(() => ctx.close().catch(() => {}), 900);
    } catch (_) {}
  }

  function flashTabTitle(text) {
    document.title = text;
    clearTimeout(titleResetTimer);
    if (!document.hidden) {
      titleResetTimer = setTimeout(() => {
        document.title = DEFAULT_TITLE;
      }, 6000);
    }
  }

  window.addEventListener("focus", () => {
    clearTimeout(titleResetTimer);
    document.title = DEFAULT_TITLE;
  });

  function send(title, body, ok = true) {
    if (!isEnabled()) return;
    playChime(ok);
    flashTabTitle(`${ok ? "✓" : "!"} ${title}`);
    try {
      if (typeof Notification !== "undefined" && Notification.permission === "granted") {
        const n = new Notification(title, {
          body: String(body || ""),
          icon: "/static/icon.svg",
          tag: `ruka-${ok ? "ok" : "err"}-${Date.now()}`,
        });
        setTimeout(() => {
          try { n.close(); } catch (_) {}
        }, 7000);
      }
    } catch (_) {}
  }

  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("btnToggleNotify");
    if (btn) {
      btn.addEventListener("click", () => {
        const next = !isEnabled();
        setEnabled(next);
        if (next) {
          requestPermission();
          playChime(true);
        }
      });
      updateToggleButton();
    }
  });

  window.RukaNotify = {
    isEnabled,
    setEnabled,
    requestPermission,
    playChime,
    send,
  };
})();
