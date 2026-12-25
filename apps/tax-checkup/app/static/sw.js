/* Service Worker for Tax Checkup PWA — resilient to offline mode and sleeping host (Wake Hub). */
const SHELL_CACHE = "tax-checkup-shell-v1";
const DATA_CACHE = "tax-checkup-data-v1";

const SHELL_ASSETS = [
  "/",
  "/manifest.json",
  "/static/icon.svg",
  "/static/styles.css?v=1",
  "/static/markdown.js?v=1",
  "/static/charts.js?v=1",
  "/static/app.js?v=1",
];

const CACHEABLE_API_PATHS = new Set([
  "/api/me",
  "/api/overview",
]);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  const keep = new Set([SHELL_CACHE, DATA_CACHE]);
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => !keep.has(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  const msg = event.data || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(
      caches.keys().then((keys) =>
        Promise.all(
          keys
            .filter((k) => k === DATA_CACHE || k.startsWith("tax-checkup-data-"))
            .map((k) => caches.delete(k)),
        ),
      ),
    );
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
  if (path === "/healthz" || path === "/api/export" || path === "/api/reminders.ics") return;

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
        // Offline or host asleep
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

  if (CACHEABLE_API_PATHS.has(path)) {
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
        // Offline or host asleep
      }
      const cached = await cache.match(req);
      if (cached) {
        const headers = new Headers(cached.headers);
        headers.set("X-Tax-Offline-Cache", "1");
        return new Response(cached.body, {
          status: cached.status,
          statusText: cached.statusText,
          headers,
        });
      }
      return new Response(
        JSON.stringify({ detail: "Server asleep or offline.", offline: true }),
        { status: 503, headers: { "Content-Type": "application/json", "X-Tax-Offline-Cache": "miss" } },
      );
    })());
  }
});
