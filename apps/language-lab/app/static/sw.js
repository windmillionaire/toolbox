/* Service Worker for Language Lab mobile-first PWA.
 * Resilient to offline use AND sleeping Wake Portal hosts (Cloudflare 530 or 302 -> Wake Hub).
 */
const SHELL_CACHE = "language-lab-shell-v4";
const DATA_CACHE = "language-lab-data-v1";
const AUDIO_CACHE = "language-lab-audio-v1";

const SHELL_ASSETS = [
  "/",
  "/manifest.json",
  "/static/icon.svg",
  "/static/styles.css?v=4",
  "/static/markdown.js?v=4",
  "/static/offline_queue.js?v=4",
  "/static/app.js?v=4",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  const keep = new Set([SHELL_CACHE, DATA_CACHE, AUDIO_CACHE]);
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => !keep.has(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  const msg = event.data || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(Promise.all([caches.delete(DATA_CACHE), caches.delete(AUDIO_CACHE)]));
  }
});

async function fetchWithTimeout(request, timeoutMs = 2800) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(request, { redirect: "manual", signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function isOriginUnavailable(resp) {
  if (!resp) return true;
  if (resp.type === "opaqueredirect") return true;
  if (resp.status === 530 || resp.status >= 500 || resp.status === 0) return true;
  return false;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  const path = url.pathname;
  if (path === "/healthz") return;

  // 1. App shell & static assets
  if (path === "/" || path === "/manifest.json" || path.startsWith("/static/")) {
    event.respondWith((async () => {
      const cache = await caches.open(SHELL_CACHE);
      try {
        const resp = await fetchWithTimeout(req, 2800);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(req, resp.clone());
          return resp;
        }
      } catch {
        // Offline or asleep
      }
      const cached =
        (await cache.match(req)) ||
        (await cache.match(req, { ignoreSearch: true })) ||
        (path === "/" ? await cache.match("/") : null);
      if (cached) return cached;
      return fetch(req);
    })());
    return;
  }

  // 2. Cached native TTS audio (cache-first for instant offline playback)
  if (path.startsWith("/api/tts/card/")) {
    event.respondWith((async () => {
      const cache = await caches.open(AUDIO_CACHE);
      const cached = await cache.match(req);
      if (cached) return cached;
      try {
        const resp = await fetch(req);
        if (resp && resp.status === 200) {
          cache.put(req, resp.clone());
        }
        return resp;
      } catch {
        return new Response(JSON.stringify({ error: "Audio unavailable offline." }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        });
      }
    })());
    return;
  }

  // 3. Read-only study data cache for offline/asleep mobile review
  if (
    path === "/api/review/queue" ||
    path === "/api/cards" ||
    path === "/api/speak/drills" ||
    path === "/api/videos" ||
    path === "/api/profiles"
  ) {
    event.respondWith((async () => {
      const cache = await caches.open(DATA_CACHE);
      try {
        const resp = await fetchWithTimeout(req, 3200);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(req, resp.clone());
          return resp;
        }
        if (resp && (resp.status === 401 || resp.status === 403)) {
          return resp;
        }
      } catch {
        // Offline or asleep
      }
      const cached = await cache.match(req);
      if (cached) {
        const headers = new Headers(cached.headers);
        headers.set("X-Language-Offline-Cache", "1");
        return new Response(cached.body, {
          status: cached.status,
          statusText: cached.statusText,
          headers,
        });
      }
      return new Response(
        JSON.stringify({ error: "Server asleep or offline; review grades will queue locally.", offline: true }),
        { status: 503, headers: { "Content-Type": "application/json", "X-Language-Offline-Cache": "miss" } },
      );
    })());
  }
});
