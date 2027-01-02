const SHELL_CACHE = "ruka-shell-v8";
const AUDIO_CACHE = "ruka-cloud-audio-v1";
const MAX_CACHED_AUDIO = 24;

const SHELL_ASSETS = [
  "/",
  "/static/styles.css",
  "/static/app.js",
  "/static/invite.js",
  "/static/vocal-guide.js",
  "/static/live-reducer.js",
  "/static/manifest.json",
  "/static/icon.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== SHELL_CACHE && k !== AUDIO_CACHE)
          .map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});

async function trimAudioCache() {
  const cache = await caches.open(AUDIO_CACHE);
  const keys = await cache.keys();
  if (keys.length > MAX_CACHED_AUDIO) {
    const excess = keys.length - MAX_CACHED_AUDIO;
    for (let i = 0; i < excess; i++) {
      await cache.delete(keys[i]);
    }
  }
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (url.pathname.startsWith("/storage/v1/object/sign/")) return;

  // Cache-first for Cloud Storage MP3 stems (Supabase Storage / R2) to save monthly egress
  const isCloudMp3 =
    url.pathname.endsWith(".mp3") &&
    (url.hostname.endsWith(".supabase.co") || url.hostname.endsWith(".r2.dev"));

  if (isCloudMp3) {
    event.respondWith(
      caches.open(AUDIO_CACHE).then(async (cache) => {
        const hit = await cache.match(req);
        if (hit) return hit;
        const net = await fetch(req);
        if (net && net.ok) {
          cache.put(req, net.clone()).then(trimAudioCache).catch(() => {});
        }
        return net;
      })
    );
    return;
  }

  // Network-first for same-origin static assets so updates deploy cleanly
  if (url.origin === self.location.origin && (url.pathname === "/" || url.pathname.startsWith("/static/"))) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(SHELL_CACHE).then((c) => c.put(req, copy)).catch(() => {});
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
  }
});
