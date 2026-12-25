/* Service Worker for Travel Planner offline /plan Pocket Itinerary.
 * Resilient to BOTH offline/airplane mode AND sleeping host VM (Cloudflare 302 -> Wake Hub / 530).
 */
const SHELL_CACHE = "travel-plan-shell-v13";
const DATA_CACHE = "travel-plan-data-v1";
const UPLOAD_CACHE = "travel-plan-uploads-v1";

const SHELL_ASSETS = [
  "/plan",
  "/manifest.json",
  "/static/icon.svg",
  "/static/dates.js?v=13",
  "/static/travel_utils.js?v=13",
  "/static/plan.css?v=13",
  "/static/plan.js?v=13",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  const keep = new Set([SHELL_CACHE, DATA_CACHE, UPLOAD_CACHE]);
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
      Promise.all([caches.delete(DATA_CACHE), caches.delete(UPLOAD_CACHE)]),
    );
  }
  if (msg.type === "CACHE_TRIP_PLAN" && msg.tripId) {
    event.waitUntil(precacheTrip(msg.tripId, Array.isArray(msg.uploadUrls) ? msg.uploadUrls : []));
  }
});

async function precacheTrip(tripId, uploadUrls) {
  const dataCache = await caches.open(DATA_CACHE);
  const shellCache = await caches.open(SHELL_CACHE);
  const uploadCache = await caches.open(UPLOAD_CACHE);

  const planApi = `/api/trips/${encodeURIComponent(tripId)}/plan`;
  const targets = [
    [shellCache, `/plan/${encodeURIComponent(tripId)}`],
    [shellCache, "/plan"],
    [dataCache, "/api/plan/index"],
    [dataCache, planApi],
  ];
  for (const [cache, url] of targets) {
    try {
      const resp = await fetchWithTimeout(new Request(url, { credentials: "same-origin" }), 6000);
      if (resp && resp.status === 200) {
        await cache.put(url, resp.clone());
      }
    } catch {
      // Ignore individual refresh errors
    }
  }
  for (const url of uploadUrls) {
    if (typeof url !== "string" || !url.startsWith("/api/trips/")) continue;
    try {
      const resp = await fetchWithTimeout(new Request(url, { credentials: "same-origin" }), 8000);
      if (resp && resp.status === 200) {
        await uploadCache.put(url, resp.clone());
      }
    } catch {
      // Ignore upload cache failure
    }
  }
}

async function fetchWithTimeout(request, timeoutMs = 2500) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(request, {
      redirect: "manual",
      signal: controller.signal,
    });
    return resp;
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

  // 1. Offline /plan shell & static assets
  if (
    path === "/plan" ||
    path.startsWith("/plan/") ||
    path === "/manifest.json" ||
    path === "/static/plan.css" ||
    path === "/static/plan.js" ||
    path === "/static/dates.js" ||
    path === "/static/travel_utils.js" ||
    path === "/static/icon.svg"
  ) {
    event.respondWith((async () => {
      const cache = await caches.open(SHELL_CACHE);
      try {
        const resp = await fetchWithTimeout(req, 2500);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(req, resp.clone());
          return resp;
        }
      } catch {
        // Offline or timed out
      }
      const cached = await cache.match(req) || (path.startsWith("/plan") ? await cache.match("/plan") : null);
      if (cached) return cached;
      // If never cached yet and the origin server is asleep, fall back to a regular redirect so user can wake it
      return fetch(req);
    })());
    return;
  }

  // 2. Offline /plan API payloads (/api/plan/index and /api/trips/<id>/plan)
  if (path === "/api/plan/index" || /^\/api\/trips\/[^/]+\/plan$/.test(path)) {
    event.respondWith((async () => {
      const cache = await caches.open(DATA_CACHE);
      try {
        const resp = await fetchWithTimeout(req, 2500);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          cache.put(req, resp.clone());
          return resp;
        }
        if (resp && (resp.status === 401 || resp.status === 403 || resp.status === 404)) {
          return resp;
        }
      } catch {
        // Offline or timed out
      }
      const cached = await cache.match(req);
      if (cached) {
        const headers = new Headers(cached.headers);
        headers.set("X-Travel-Offline-Cache", "1");
        return new Response(cached.body, {
          status: cached.status,
          statusText: cached.statusText,
          headers,
        });
      }
      return new Response(
        JSON.stringify({ error: "Offline and no cached copy saved on this device yet.", offline: true }),
        { status: 503, headers: { "Content-Type": "application/json", "X-Travel-Offline-Cache": "miss" } },
      );
    })());
    return;
  }

  // 3. Cached confirmation PDFs/screenshots (/api/trips/<id>/uploads/<file>)
  if (/^\/api\/trips\/[^/]+\/uploads\/[^/]+$/.test(path)) {
    event.respondWith((async () => {
      const cache = await caches.open(UPLOAD_CACHE);
      const cached = await cache.match(req);
      try {
        const resp = await fetchWithTimeout(req, 3500);
        if (!isOriginUnavailable(resp) && resp.status === 200) {
          if (cached) {
            cache.put(req, resp.clone());
          }
          return resp;
        }
      } catch {
        // Offline or asleep
      }
      if (cached) return cached;
      return fetch(req);
    })());
  }
});
