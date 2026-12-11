// Dora service worker: lets the app open with no connection (offline mode).
// API calls are never cached; the app shell and the Firebase SDK modules are.
// The Firebase Hosting build (scripts/build_hosting.py) appends a release id, so every deploy installs a new worker
// that drops the previous shell cache; the shell is also network-first, so online users never keep stale JS/CSS.
const CACHE = "dora-shell-v4";
const FB = "https://www.gstatic.com/firebasejs/13.4.0/";
const LOCALES = ["en", "fr", "it", "sw", "es", "de", "pt"].map((l) => `/static/locales/${l}.json`);
const SHELL = ["/", "/static/hybrid.js", "/static/i18n.js", "/static/dora-icon.png", "/static/product-theme.css", "/static/brand/dora-mascot.png",
  "/static/brand/dora-wordmark.png", "/static/brand/dora-lockup-compact.webp", "/manifest.webmanifest", ...LOCALES,
  FB + "firebase-app.js", FB + "firebase-ai.js", FB + "firebase-app-check.js", FB + "firebase-remote-config.js",
  FB + "firebase-analytics.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => Promise.all(SHELL.map((u) => c.add(u).catch(() => null)))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET") return;
  // Live only, never cached: API calls (same origin or the separate API origin on Firebase Hosting), health checks,
  // OAuth round trips and Firebase reserved URLs. Only the public app shell below is cached.
  if (url.origin === location.origin && (url.pathname.startsWith("/api/") || url.pathname === "/health" || url.pathname.startsWith("/__/"))) return;
  const sameShell = url.origin === location.origin && (url.pathname === "/" || url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest");
  const firebase = url.href.startsWith(FB);
  if (!sameShell && !firebase) return;
  // Network first (fresh code when online), cache fallback (works offline). On a slow, flaky network the cached
  // copy is used after 4 seconds so the app still opens; the network response still refreshes the cache.
  e.respondWith((async () => {
    const net = fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {}); }
      return res;
    });
    const slow = new Promise((r) => setTimeout(r, 4000, "slow"));
    try {
      const first = await Promise.race([net, slow]);
      if (first !== "slow") return first;
      return (await caches.match(req)) || (await net);
    } catch {
      return (await caches.match(req)) || (req.mode === "navigate" ? caches.match("/") : Response.error());
    }
  })());
});
