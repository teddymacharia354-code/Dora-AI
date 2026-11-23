// Dora service worker: lets the app open with no connection (offline mode).
// API calls are never cached; the app shell and the Firebase SDK modules are.
const CACHE = "dora-shell-v1";
const FB = "https://www.gstatic.com/firebasejs/13.4.0/";
const SHELL = ["/", "/static/hybrid.js", "/static/dora-icon.png", "/manifest.webmanifest",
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
  // Network first (fresh code when online), cache fallback (works offline).
  e.respondWith(fetch(req).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
    return res;
  }).catch(() => caches.match(req).then((r) => r || (req.mode === "navigate" ? caches.match("/") : Response.error()))));
});
