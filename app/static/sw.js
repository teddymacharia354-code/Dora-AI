// Dora service worker: lets the app open with no connection (offline mode).
// API calls are never cached; the app shell and the Firebase SDK modules are.
const CACHE = "dora-shell-v2";
const FB = "https://www.gstatic.com/firebasejs/13.4.0/";
const LOCALES = ["en", "fr", "it", "sw", "es", "de", "pt"].map((l) => `/static/locales/${l}.json`);
const SHELL = ["/", "/static/hybrid.js", "/static/i18n.js", "/static/dora-icon.png", "/static/dora-wolf.js", "/manifest.webmanifest", ...LOCALES,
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
  if (url.origin === location.origin && (url.pathname.startsWith("/api/") || url.pathname === "/health")) return; // live only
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
