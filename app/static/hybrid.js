// Dora hybrid inference (#BuildHybridAI 2026). Every model call goes through Firebase AI Logic in this browser.
//
//   ONLINE CHAT   cloud Gemini (InferenceMode.ONLY_IN_CLOUD), streamed, with function calling. Dora's tools run on
//                 Dora's server with the user's permissions; nothing is deployed without the user's approval.
//                 A fast model handles ordinary chat; a more capable model is used only for build requests and
//                 attachments, and the fast model takes over if the capable one is rate limited.
//   OFFLINE       Gemini Nano on the device (InferenceMode.ONLY_ON_DEVICE), single turn, structured JSON output.
//                 It reads the cached project snapshot plus the request and writes an answer and, for build
//                 requests, a draft. No cloud call is attempted while offline.
//   SUMMARIES     InferenceMode.PREFER_ON_DEVICE: the rolling chat summary runs on Gemini Nano when it is already
//                 installed, otherwise on cloud Gemini. The response's inferenceSource is recorded.
//   SNAPSHOTS     First snapshot once the workspace has real state, then every 5 minutes while online and signed in,
//                 and after important events (plan proposed / completed, reconnect). One snapshot per user at a
//                 stable key on the server, the latest copy cached (AES-GCM, non-extractable key) in IndexedDB.
//   RECONNECT     /health is probed with hysteresis. When it returns, offline answers are synced into their chats
//                 and Dora offers to send each queued draft to cloud Gemini in its original conversation.

import I18n from "/static/i18n.js";

const FB = "https://www.gstatic.com/firebasejs/13.4.0";
// Backend origin: "" when the FastAPI server serves the app, the HTTPS API origin on Firebase Hosting (index.html).
const API = (globalThis.DORA_API ?? document.querySelector('meta[name="dora-api"]')?.content ?? "").trim().replace(/\/+$/, "");
const DB_NAME = "dora-hybrid";
// Timeouts are LIMITS, not measurements. Measured latencies are recorded separately in H.lat (see metric()).
const T = { firstByte: 30000, idle: 45000, turn: 150000, health: 10000, offlineAnswer: 60000 };
const MIN_SNAPSHOT_GAP = 30000;
const SNAP_DEFAULT = () => ({ created_at: null, uploaded_at: null, cached_at: null, available_offline: false, error: null, location: null,
                              sync: "unknown", server: null, server_hash: null, server_error: null });
const H = {
  net: navigator.onLine ? "online" : "offline", fails: 0, lastApiOk: 0, netReason: null, cfg: null, ai: null, mods: null, rc: null, analytics: null,
  uid: null, device: { state: "unknown", progress: 0, langs: {} }, listeners: new Set(), timer: null, ready: null, aiError: null,
  appCheck: "loading", models: new Map(), lastSnapTry: 0, snapBusy: null, reconnecting: null,
  // App Check facts only. Never a token, never a key value.
  ac: { provider: "none", debugTokenSet: false, declared: "unknown", token: "not_checked", tokenError: null, observed: "none", initError: null },
  snap: SNAP_DEFAULT(), diag: [], lat: [], init: {},
};

/* ---------------- diagnostics ---------------- */
function log(kind, data = {}) {
  H.diag.push({ at: new Date().toISOString(), ...data, kind }); // data can never overwrite the event name
  if (H.diag.length > 80) H.diag.shift();
}
// Measured latencies (milliseconds, performance.now() based). kind: cloud | nano | summary | ui | selftest
export function metric(kind, data) {
  H.lat.push({ at: new Date().toISOString(), kind, ...data });
  if (H.lat.length > 100) H.lat.shift();
}
function stats(vals) {
  const v = vals.filter((x) => typeof x === "number" && isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const q = (p) => v[Math.min(v.length - 1, Math.ceil(p * v.length) - 1)];
  return { n: v.length, last: vals.filter((x) => typeof x === "number").slice(-1)[0], median: q(0.5), p95: q(0.95) };
}
export function latency() {
  const by = (kind, field) => stats(H.lat.filter((x) => x.kind === kind).map((x) => x[field]));
  return {
    init: { ...H.init },
    cloud: { start_api_ms: by("cloud", "start_api_ms"), first_chunk_ms: by("cloud", "first_chunk_ms"), first_text_ms: by("cloud", "first_text_ms"),
             model_ms: by("cloud", "model_ms"), tool_ms: by("cloud", "tool_ms"), finish_api_ms: by("cloud", "finish_api_ms"), total_ms: by("cloud", "total_ms") },
    nano: { availability_ms: by("nano", "availability_ms"), first_chunk_ms: by("nano", "first_chunk_ms"), total_ms: by("nano", "total_ms") },
    summary: { on_device_ms: stats(H.lat.filter((x) => x.kind === "summary" && x.source === "on_device").map((x) => x.ms)),
               in_cloud_ms: stats(H.lat.filter((x) => x.kind === "summary" && x.source === "in_cloud").map((x) => x.ms)) },
    ui: { first_visible_ms: by("ui", "first_visible_ms"), done_ms: by("ui", "done_ms") },
    samples: H.lat.slice(-30).reverse(),
    limits: { ...T }, // configured timeouts, NOT measurements
  };
}
export function appCheckState() {
  const a = H.ac;
  let state, reason;
  if (a.observed === "rejected") { state = "misconfigured"; reason = "the AI service rejected a request for App Check"; }
  else if (a.initError) { state = "misconfigured"; reason = "App Check failed to initialise"; }
  else if (a.provider !== "none" && a.token === "error") { state = "misconfigured"; reason = "the provider could not obtain a token"; }
  else if (a.provider === "none" && a.declared === "enforced") { state = "misconfigured"; reason = "enforcement is declared on but no provider is configured"; }
  else if (a.provider === "none" && a.declared === "unenforced") { state = "disabled"; reason = "enforcement is intentionally off (declared by the server)"; }
  else if (a.provider !== "none" && a.token === "ok") { state = a.declared === "enforced" ? "enforced" : "active"; reason = a.declared === "enforced" ? "tokens attached and enforcement declared on" : "tokens attached; enforcement is set in the Firebase console"; }
  else if (a.provider === "none") { state = "not_configured"; reason = "no provider configured; enforcement state not declared"; }
  else { state = "unverified"; reason = "token not checked yet"; }
  return { state, reason, provider: a.provider, debug_token_set: a.debugTokenSet, declared_enforcement: a.declared,
           token: a.token, token_error: a.tokenError, observed: a.observed };
}
export function diagnostics() {
  return {
    net: H.net, device: { ...H.device, langs: { ...H.device.langs } }, appCheck: appCheckState(), aiReady: !!H.ai, aiError: H.aiError,
    models: H.cfg ? { fast: modelName("fast"), deep: modelName("deep"), allowed: H.cfg.models_allowed || null } : null, snapshot: { ...H.snap },
    sdk: FB.split("/").pop(), chrome: (navigator.userAgent.match(/Chrome\/(\d+)/) || [])[1] || null,
    promptApi: typeof LanguageModel !== "undefined", language: I18n.lang(), languageChoice: I18n.chosen(), nanoLanguages: NANO_LANGS.slice(),
    latency: latency(), events: H.diag.slice().reverse(),
  };
}

/* ---------------- status ---------------- */
const emit = () => H.listeners.forEach((f) => { try { f(status()); } catch (e) { console.warn(e); } });
function status() {
  // netReason: why Dora is not online: "browser_offline" (the device has no network) or "server_unreachable"
  // (the internet works but Dora's API did not answer the health probe). The UI words them differently.
  return { net: H.net, online: H.net === "online", netReason: H.net === "online" ? null : H.netReason, device: { ...H.device }, snapshot: { ...H.snap },
           snapshotAt: H.snap.created_at, ready: !!H.ai, appCheck: appCheckState().state };
}
export function onStatus(f) { H.listeners.add(f); f(status()); return () => H.listeners.delete(f); }
export function isOnline() { return H.net === "online"; }

/* ---------------- structured errors ---------------- */
export class DoraError extends Error {
  constructor(code, detail = "", extra = {}) { super(code); this.code = code; this.detail = String(detail || ""); Object.assign(this, extra); }
}
const CODES = new Set(["offline", "network", "timeout", "cancelled", "quota_exhausted", "rate_limited", "overloaded", "app_check",
  "api_not_enabled", "model_not_found", "safety_blocked", "auth_expired", "server_error", "tool_limit", "ai_unavailable",
  "device_model_unavailable", "device_language_unsupported", "device_error", "device_unverified", "unknown"]);
// Errors from Gemini Nano (Chrome Prompt API via Firebase AI Logic). They must not be mistaken for cloud errors:
// "unavailable" here means the on-device model is missing, not that a cloud service is overloaded.
export function classifyDevice(e) {
  if (e instanceof DoraError && CODES.has(e.code)) return e.code;
  const name = e?.name || "", msg = String(e?.message || e || "").toLowerCase();
  if (name === "NotSupportedError" || /language|not supported/.test(msg)) return "device_language_unsupported";
  if (e?.code === "api-not-enabled" || name === "NotAllowedError" || /unavailable|not available|downloadable|downloading/.test(msg)) return "device_model_unavailable";
  if (name === "AbortError" || name === "TimeoutError" || /timed out|timeout/.test(msg)) return "timeout";
  return "device_error";
}
export function classify(e) {
  if (e instanceof DoraError && CODES.has(e.code)) return e.code;
  if (e?.name === "AbortError" && /cancel/i.test(String(e?.message || ""))) return "cancelled";
  if (!navigator.onLine || H.net === "offline") return "offline";
  const status = e?.status || e?.customErrorData?.status || 0;
  const msg = String(e?.message || e || "").toLowerCase();
  if (e?.name === "AbortError" || e?.name === "TimeoutError" || /timeout has expired|timed out|deadline/.test(msg)) return "timeout";
  if (/app.?check/.test(msg)) return "app_check";
  if (e?.code === "api-not-enabled" || /service_disabled|has not been used|api .*not.*enabled/.test(msg)) return "api_not_enabled";
  if (e?.dora && status === 401) return "auth_expired";
  if (e?.code === "tool_limit") return "tool_limit";
  if (status === 429 || /resource.?exhausted|\b429\b/.test(msg)) return /quota|billing|exceeded your current|limit: 0|per day/.test(msg) ? "quota_exhausted" : "rate_limited";
  if (status === 404 || /model.*not found|not found.*model|is not supported for|no-model/.test(msg)) return "model_not_found";
  if (status === 503 || /overloaded|\b503\b|unavailable/.test(msg)) return "overloaded";
  if (/safety|blocked|prohibited_content|recitation/.test(msg)) return "safety_blocked";
  if (status >= 500) return "server_error"; // the server answered, so this is not a connectivity problem
  if (/failed to fetch|networkerror|network error|load failed|fetch-error/.test(msg) || e instanceof TypeError) return "network";
  if (/\[5\d\d\b|internal error|\binternal\b/.test(msg)) return "server_error";
  return "unknown";
}
const RETRYABLE = new Set(["network", "overloaded", "server_error"]);
const FALLBACK = new Set(["quota_exhausted", "rate_limited", "overloaded", "model_not_found", "server_error"]);
const cancelled = (extra = {}) => new DoraError("cancelled", "stopped by the user", { cancelled: true, ...extra });

/* Dora server calls. Errors carry status + structured code so they can be translated. */
async function api(path, { method = "GET", body, signal } = {}) {
  const tok = localStorage.t || "";
  let r;
  try {
    r = await fetch(API + "/api" + path, { method, signal, headers: { "Content-Type": "application/json", ...(tok ? { Authorization: "Bearer " + tok } : {}) },
                                      body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) {
    if (e?.name === "AbortError" && signal?.aborted) throw cancelled();
    throw new DoraError(e?.name === "AbortError" ? "timeout" : navigator.onLine ? "network" : "offline", e?.message);
  }
  // Any answer from the API proves it is reachable; the health loop uses this so one slow probe cannot flip Dora offline.
  if (r.status < 500) H.lastApiOk = Date.now();
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const det = d.detail;
    // 401 is always "auth_expired" (the chat shows a Sign in button), whatever code the server attached.
    const code = r.status === 401 ? "auth_expired" : (det && typeof det === "object" && det.code) || (r.status >= 500 ? "server_error" : "unknown");
    // The message is only shown under "Details"; it is the server's safe message or the status, never a raw body.
    throw Object.assign(new DoraError(code, typeof det === "string" ? det : det?.message || `HTTP ${r.status}`), { status: r.status, dora: true });
  }
  return d;
}

/* ---------------- IndexedDB + WebCrypto ---------------- */
function idb() {
  return new Promise((res, rej) => {
    const r = indexedDB.open(DB_NAME, 1);
    r.onupgradeneeded = () => { r.result.createObjectStore("kv"); };
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}
async function kv(mode, fn) {
  const db = await idb();
  return new Promise((res, rej) => {
    const tx = db.transaction("kv", mode), st = tx.objectStore("kv");
    const out = fn(st);
    tx.oncomplete = () => res(out && "result" in out ? out.result : undefined);
    tx.onerror = () => rej(tx.error);
  });
}
const kvGet = (k) => kv("readonly", (s) => s.get(k));
const kvSet = (k, v) => kv("readwrite", (s) => s.put(v, k));
const kvDel = (k) => kv("readwrite", (s) => s.delete(k));
const kvKeys = () => kv("readonly", (s) => s.getAllKeys());
const key = (name) => `u${H.uid || 0}:${name}`;

// One key per user, created once. The promise is shared so concurrent first calls cannot each generate a key
// and overwrite one another (which would leave earlier ciphertext undecryptable). The add() only succeeds if no
// key exists yet, so a second tab racing us also ends up with the same stored key.
const keyCache = new Map();
function cryptoKey() {
  const name = key("aes");
  if (!keyCache.has(name)) {
    const p = (async () => {
      const existing = await kvGet(name);
      if (existing) return existing;
      const k = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
      try { await kv("readwrite", (s) => s.add(k, name)); return k; } // structured-cloned, not exportable by scripts
      catch { return kvGet(name); } // another tab stored one first
    })();
    p.catch(() => keyCache.delete(name));
    keyCache.set(name, p);
  }
  return keyCache.get(name);
}
async function seal(obj) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await cryptoKey(), new TextEncoder().encode(JSON.stringify(obj)));
  return { iv, data };
}
async function unseal(rec) {
  if (!rec) return null;
  try {
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: rec.iv }, await cryptoKey(), rec.data);
    return JSON.parse(new TextDecoder().decode(plain));
  } catch { return null; }
}
const getSealed = async (k) => unseal(await kvGet(key(k)));
// Serialise read-modify-write updates per key in this tab, so two concurrent add() calls cannot drop one another.
const locks = new Map();
function withLock(name, fn) {
  const prev = locks.get(name) || Promise.resolve();
  const next = prev.catch(() => {}).then(fn);
  const tail = next.catch(() => {});
  locks.set(name, tail);
  tail.then(() => { if (locks.get(name) === tail) locks.delete(name); });
  return next;
}
const setSealed = async (k, v) => kvSet(key(k), await seal(v));

/* ---------------- snapshots ---------------- */
function snapSummary(snap) {
  const accts = (snap && snap.accounts) || [];
  return { accounts: accts.length, resources: accts.reduce((n, a) => n + ((a.resources || []).length), 0),
           projects: ((snap && snap.projects) || []).length, plans: ((snap && snap.plans) || []).length,
           chats: ((snap && snap.chats) || []).length, incomplete: !!(snap && snap.incomplete) };
}
async function saveMeta() { await kvSet(key("snapmeta"), { ...H.snap }); emit(); }

export const Snapshots = {
  latest: () => getSealed("snap:current"),
  previous: () => getSealed("snap:previous"),
  state: () => ({ ...H.snap }),
  // Ask the server to build and store a snapshot, then cache it here. Safe to call often: throttled, and the
  // server skips the upload when nothing changed.
  async take(reason = "interval", { force = false } = {}) {
    if (!isOnline() || !localStorage.t) return null;
    if (H.snapBusy) return H.snapBusy;
    if (!force && Date.now() - H.lastSnapTry < MIN_SNAPSHOT_GAP) return null;
    H.lastSnapTry = Date.now();
    const uid = H.uid;
    H.snapBusy = (async () => {
      const t0 = performance.now();
      try {
        const r = await api("/hybrid/snapshot", { method: "POST", body: { reason } });
        if (H.uid !== uid) return null; // signed out or switched user while the request was in flight
        if (!r.meaningful) { log("snapshot.skipped", { reason, why: "no project state yet" }); return r; }
        const cur = await kvGet(key("snap:current"));
        const curSnap = cur ? await unseal(cur).catch(() => null) : null;
        const changed = !curSnap || curSnap.content_hash !== r.snapshot.content_hash;
        // A snapshot built while a cloud read failed and that the server refused to store is never allowed to
        // replace a good cached copy on this device.
        const keepLocal = r.snapshot.incomplete && curSnap;
        if (changed && !keepLocal) {
          // cache first, then rotate: the previous copy is kept for the reconnect diff and can be restored
          const sealed = await seal(r.snapshot);
          if (cur) await kvSet(key("snap:previous"), cur);
          await kvSet(key("snap:current"), sealed);
        }
        if (!keepLocal) {
          H.snap.created_at = r.snapshot.taken_at;
          H.snap.cached_at = new Date().toISOString();
          H.snap.available_offline = true;
        }
        if (r.stored_at && !r.store_error) {
          H.snap.uploaded_at = r.stored_at; H.snap.location = r.location;
          H.snap.server_hash = r.snapshot.content_hash; H.snap.sync = keepLocal ? "differs" : "in_sync";
        } else if (r.store_error) H.snap.sync = "upload_failed";
        H.snap.error = r.store_error || null;
        await saveMeta();
        log("snapshot", { reason, changed: r.changed, cached: changed && !keepLocal, uploaded: !!r.stored_at && !r.store_error,
                          error: r.store_error, ms: Math.round(performance.now() - t0) });
        return r;
      } catch (e) {
        H.snap.error = e.code || classify(e); await saveMeta();
        log("snapshot.failed", { reason, code: H.snap.error });
        return null;
      } finally { H.snapBusy = null; }
    })();
    return H.snapBusy;
  },
  // What this device holds: the current offline copy and the previous one (metadata only, decrypted locally).
  async local() {
    const meta = async (name) => {
      const s = await getSealed(name).catch(() => null);
      return s ? { taken_at: s.taken_at, content_hash: s.content_hash, summary: snapSummary(s) } : null;
    };
    return { current: await meta("snap:current"), previous: await meta("snap:previous"), cached_at: H.snap.cached_at };
  },
  // What the server really holds for this user (GET /api/hybrid/snapshots, with a read-back check).
  async server() {
    const r = await api("/hybrid/snapshots");
    return (r && r.items && r.items[0]) || null;
  },
  // Compare this device's copy with the server copy by content hash. Never assumes a local copy is synced.
  async verify() {
    if (!isOnline() || !localStorage.t) return H.snap;
    const uid = H.uid;
    let srv;
    try { srv = await this.server(); } catch (e) { H.snap.sync = "unknown"; H.snap.server_error = e.code || classify(e); emit(); return H.snap; }
    if (H.uid !== uid) return H.snap;
    const loc = (await this.local()).current;
    H.snap.server = srv; // exactly what the server reported (metadata and read-back result, no snapshot content)
    H.snap.server_error = srv && srv.error || null;
    if (!srv) H.snap.sync = loc ? "server_missing" : "none";
    else if (!srv.readable) H.snap.sync = "server_unreadable";
    else if (!loc) H.snap.sync = "local_missing";
    else if (loc.content_hash === srv.content_hash) H.snap.sync = "in_sync";
    else H.snap.sync = new Date(loc.taken_at) < new Date(srv.taken_at) ? "server_newer" : "local_newer";
    if (srv && srv.readable) { H.snap.uploaded_at = srv.stored_at; H.snap.location = srv.location; H.snap.server_hash = srv.content_hash; }
    await saveMeta();
    return H.snap;
  },
  // Download the server copy into this device. The copy it replaces is kept as the previous copy, never discarded.
  async restore({ force = false } = {}) {
    if (!force && await kvGet(key("snap:current"))) return false;
    const uid = H.uid;
    try {
      const r = await api("/hybrid/snapshot/latest");
      if (H.uid !== uid || !r?.snapshot) return false;
      const cur = await kvGet(key("snap:current"));
      const curSnap = cur ? await unseal(cur).catch(() => null) : null;
      if (!curSnap || curSnap.content_hash !== r.snapshot.content_hash) {
        if (cur) await kvSet(key("snap:previous"), cur);
        await kvSet(key("snap:current"), await seal(r.snapshot));
      }
      Object.assign(H.snap, { created_at: r.snapshot.taken_at, uploaded_at: r.stored_at, location: r.location,
                              cached_at: new Date().toISOString(), available_offline: true, error: null,
                              server_hash: r.snapshot.content_hash, sync: "in_sync", server_error: null });
      await saveMeta(); log("snapshot.restored", { forced: force, location: r.location });
      return true;
    } catch (e) {
      const code = e.code || classify(e);
      H.snap.server_error = code; if (force) H.snap.error = code; await saveMeta();
      log("snapshot.restore_failed", { code });
      if (force) throw e;
      return false;
    }
  },
  // Make this device's previous copy the current offline copy again (the two are swapped, nothing is lost).
  async usePrevious() {
    const cur = await kvGet(key("snap:current")), prev = await kvGet(key("snap:previous"));
    if (!prev) return false;
    await kvSet(key("snap:current"), prev);
    if (cur) await kvSet(key("snap:previous"), cur);
    const s = await unseal(prev);
    Object.assign(H.snap, { created_at: s.taken_at, cached_at: new Date().toISOString(), available_offline: true,
                            sync: H.snap.server_hash === s.content_hash ? "in_sync" : "differs" });
    await saveMeta(); log("snapshot.use_previous", {});
    return true;
  },
  async clear() { await kvDel(key("snap:current")); await kvDel(key("snap:previous")); await kvDel(key("snapmeta")); },
};

export function diffSnapshots(oldS, newS) {
  const idx = (s) => {
    const m = new Map();
    (s?.accounts || []).forEach((a) => (a.resources || []).forEach((r) => m.set(`${a.account_id}|${r.kind}|${r.id || r.name}`, { ...r, account: a.name })));
    return m;
  };
  const a = idx(oldS), b = idx(newS), added = [], removed = [], changed = [];
  b.forEach((r, k) => { if (!a.has(k)) added.push(r); else if ((a.get(k).status || "") !== (r.status || "")) changed.push({ ...r, was: a.get(k).status }); });
  a.forEach((r, k) => { if (!b.has(k)) removed.push(r); });
  return { added, removed, changed, any: !!(added.length + removed.length + changed.length) };
}

// Turn the snapshot into compact text for Gemini Nano, most relevant rows first, within a character budget.
export function snapshotText(snap, question = "", conversationId = null, budget = 14000) {
  if (!snap) return "NO SNAPSHOT AVAILABLE.";
  const words = question.toLowerCase().split(/[^\p{L}\p{N}-]+/u).filter((w) => w.length > 2);
  const score = (s) => words.reduce((n, w) => n + (s.toLowerCase().includes(w) ? 1 : 0), 0);
  const out = [`Snapshot taken ${snap.taken_at}.`];
  const chat = (snap.chats || []).find((c) => c.id === conversationId);
  if (chat) {
    out.push(`THIS CHAT: "${chat.title}" (account ${chat.account || "none"}, region ${chat.region || "not set"})`);
    if (chat.summary) out.push(`Summary: ${chat.summary}`);
    chat.recent.forEach((m) => out.push(`${m.role}: ${m.content}`));
  }
  const accts = (snap.accounts || []).map((a) => `${a.name} (${a.provider}${a.region ? " " + a.region : ""}): ${a.resources.length} resources` +
    (a.errors.length ? `; could not read ${a.errors.join(", ")}` : ""));
  out.push("ACCOUNTS: " + (accts.join("; ") || "none connected"));
  const projects = (snap.projects || []).map((p) => `${p.name} on ${p.account} ${p.region} | ${p.deployed ? p.resources + " resources deployed" : "not deployed"}` +
    ` | last plan ${p.last_status || "-"}` + Object.entries(p.outputs || {}).map(([k, v]) => ` | ${k}=${v}`).join(""));
  if (projects.length) out.push("PROJECTS:\n" + projects.map((l) => "- " + l).join("\n"));
  const plans = (snap.plans || []).slice(0, 8).map((p) => `#${p.id} ${p.title} | ${p.status} | ${p.provider} ${p.region}`);
  if (plans.length) out.push("RECENT PLANS:\n" + plans.map((l) => "- " + l).join("\n"));
  const prefs = (snap.preferences || []).slice(0, 10).map((m) => `${m.key}: ${m.value}`);
  if (prefs.length) out.push("PREFERENCES: " + prefs.join("; "));
  const rows = [];
  (snap.accounts || []).forEach((a) => (a.resources || []).forEach((r) => {
    const line = `${a.name} | ${r.kind} | ${r.name}` + (r.id ? ` | id ${r.id}` : "") + (r.location ? ` | ${r.location}` : "") +
      (r.status ? ` | ${r.status}` : "") + (r.size ? ` | ${r.size}` : "") + (r.public_ip ? ` | public ip ${r.public_ip}` : "") +
      (r.ports ? ` | ports ${r.ports}` : "") + (r.warning ? ` | WARNING ${r.warning}` : "") + (r.dora ? " | built by Dora" : "");
    rows.push({ line, s: score(line) });
  }));
  rows.sort((x, y) => y.s - x.s);
  let text = out.join("\n") + "\nRESOURCES:";
  let shown = 0;
  for (const r of rows) { if (text.length + r.line.length > budget) break; text += "\n- " + r.line; shown++; }
  if (rows.length > shown) text += `\n(${rows.length - shown} more resources not shown)`;
  return text;
}
export function snapshotMatches(snap, question, max = 12) {
  const words = question.toLowerCase().split(/[^\p{L}\p{N}-]+/u).filter((w) => w.length > 2);
  const rows = [];
  (snap?.accounts || []).forEach((a) => (a.resources || []).forEach((r) => {
    const line = `${r.kind} ${r.name}${r.status ? " (" + r.status + ")" : ""} - ${a.name}`;
    const s = words.reduce((n, w) => n + (line.toLowerCase().includes(w) ? 1 : 0), 0);
    if (s) rows.push({ line, s });
  }));
  return rows.sort((x, y) => y.s - x.s).slice(0, max).map((r) => r.line);
}

/* ---------------- drafts, offline turns, chat cache (all encrypted at rest) ---------------- */
export const Drafts = {
  async list() { return (await getSealed("drafts")) || []; },
  async save(list) { await setSealed("drafts", list); emit(); },
  update(fn) { return withLock(key("drafts"), async () => { const l = await this.list(); const out = await fn(l); await this.save(l); return out; }); },
  add(d) {
    const x = { id: crypto.randomUUID(), created: new Date().toISOString(), ...d };
    return this.update((l) => { l.push(x); return x; });
  },
  remove(id) { return this.update((l) => { const i = l.findIndex((d) => d.id === id); if (i >= 0) l.splice(i, 1); }); },
};
const convKey = (cid) => `offline:${cid || "new"}`;
export const OfflineTurns = {
  async list(cid) { return (await getSealed(convKey(cid))) || []; },
  add(cid, turn) { return withLock(key(convKey(cid)), async () => { const l = await this.list(cid); l.push(turn); await setSealed(convKey(cid), l.slice(-50)); }); },
  async keys() { return ((await kvKeys()) || []).filter((k) => String(k).startsWith(key("offline:"))).map((k) => String(k).slice(key("offline:").length)); },
  clear(cid) { return withLock(key(convKey(cid)), () => kvDel(key(convKey(cid)))); },
  // Remove only the turns that were synced; turns added while the sync request was in flight are kept.
  drop(cid, ids) { return withLock(key(convKey(cid)), async () => {
    const left = (await this.list(cid)).filter((t) => !ids.includes(t.id));
    if (left.length) await setSealed(convKey(cid), left); else await kvDel(key(convKey(cid)));
  }); },
};
// The last chats and their recent messages, so Dora can open with your work after a browser restart while offline.
export const ChatCache = {
  async putList(d) { await setSealed("chats", d); },
  async list() { return (await getSealed("chats")) || null; },
  putChat(d) {
    return withLock(key("chatbodies"), async () => {
      const all = (await getSealed("chatbodies")) || {};
      all[d.id] = { ...d, messages: (d.messages || []).slice(-30), cached_at: new Date().toISOString() };
      const ids = Object.keys(all).sort((a, b) => (all[b].cached_at > all[a].cached_at ? 1 : -1)).slice(0, 15);
      await setSealed("chatbodies", Object.fromEntries(ids.map((i) => [i, all[i]])));
    });
  },
  async chat(id) { return ((await getSealed("chatbodies")) || {})[id] || null; },
};

/* ---------------- Firebase AI Logic ---------------- */
async function loadFirebase() {
  const t0 = performance.now();
  const mark = (k, since) => { H.init[k] = Math.round(performance.now() - since); };
  try {
    const r = await fetch(API + "/api/hybrid/config", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    H.cfg = await r.json();
    localStorage.dora_hybrid_cfg = JSON.stringify(H.cfg);
  } catch {
    H.cfg = JSON.parse(localStorage.dora_hybrid_cfg || "null");
  }
  mark("config_ms", t0);
  if (!H.cfg) throw new DoraError("ai_unavailable", "no cached configuration");
  const t1 = performance.now();
  const [appMod, aiMod, acMod] = await Promise.all([
    import(`${FB}/firebase-app.js`), import(`${FB}/firebase-ai.js`), import(`${FB}/firebase-app-check.js`)]);
  mark("sdk_import_ms", t1);
  const app = appMod.initializeApp(H.cfg.firebase);
  const k = H.cfg.appcheck || {};
  H.ac.declared = ["enforced", "unenforced"].includes(k.enforcement) ? k.enforcement : "unknown";
  // A debug token may be supplied only from a developer's localhost browser storage. The server never returns one,
  // and diagnostics only report whether one is set, never its value.
  const localHost = ["localhost", "127.0.0.1"].includes(location.hostname);
  const localDebugToken = localHost ? localStorage.getItem("dora_appcheck_debug_token") : null;
  let appCheck = null;
  if (k.enterprise_key || k.v3_key) {
    const t2 = performance.now();
    if (localDebugToken) { self.FIREBASE_APPCHECK_DEBUG_TOKEN = localDebugToken; H.ac.debugTokenSet = true; }
    try {
      const provider = k.enterprise_key ? new acMod.ReCaptchaEnterpriseProvider(k.enterprise_key) : new acMod.ReCaptchaV3Provider(k.v3_key);
      appCheck = acMod.initializeAppCheck(app, { provider, isTokenAutoRefreshEnabled: true });
      H.ac.provider = k.enterprise_key ? "recaptcha-enterprise" : "recaptcha-v3";
    } catch (e) { H.ac.initError = String(e.code || e.name || "init-failed"); log("appcheck.failed", { code: H.ac.initError }); }
    mark("appcheck_init_ms", t2);
  }
  const t3 = performance.now();
  H.ai = aiMod.getAI(app, { backend: new aiMod.GoogleAIBackend() });
  H.mods = aiMod;
  mark("get_ai_ms", t3);
  mark("total_ms", t0);
  H.appCheck = appCheckState().state;
  log("ai.ready", { ms: H.init.total_ms, appCheck: H.appCheck });
  emit();
  // One token request to verify the provider works. Only "ok" or the error code is kept; the token is discarded.
  if (appCheck && isOnline()) {
    const t4 = performance.now();
    acMod.getToken(appCheck, false).then(
      (r) => { H.ac.token = r && r.token ? "ok" : "error"; if (!r?.token) H.ac.tokenError = "empty-token"; },
      (e) => { H.ac.token = "error"; H.ac.tokenError = String(e?.code || e?.name || "token-failed").slice(0, 80); },
    ).finally(() => { mark("appcheck_token_ms", t4); H.appCheck = appCheckState().state; log("appcheck.token", { result: H.ac.token, code: H.ac.tokenError }); emit(); });
  }
  // Non-critical services load in the background and never delay the first reply.
  (async () => {
    try {
      const rcMod = await import(`${FB}/firebase-remote-config.js`);
      H.rc = rcMod.getRemoteConfig(app);
      H.rc.settings.minimumFetchIntervalMillis = 3600000;
      H.rc.defaultConfig = { cloud_model: H.cfg.cloud_model, cloud_model_deep: H.cfg.cloud_model_deep, snapshot_minutes: H.cfg.snapshot_minutes };
      H.rcGet = (n) => rcMod.getValue(H.rc, n);
      if (isOnline()) rcMod.fetchAndActivate(H.rc).catch(() => {});
    } catch (e) { log("remoteconfig.failed", {}); }
    try {
      const an = await import(`${FB}/firebase-analytics.js`);
      if (await an.isSupported()) { H.analytics = an.getAnalytics(app); H.logEvent = an.logEvent; }
    } catch { /* optional */ }
  })();
}
// Cloud model IDs come from the server (validated there against the Firebase AI Logic model list) and may be
// overridden by Remote Config. A Remote Config value that is not on the server's allowlist is ignored.
const rejectedRC = new Set();
function modelName(kind) {
  const def = kind === "deep" ? H.cfg.cloud_model_deep || H.cfg.cloud_model : H.cfg.cloud_model;
  const rc = H.rcGet && H.rcGet(kind === "deep" ? "cloud_model_deep" : "cloud_model").asString();
  if (!rc || rc === def) return def;
  const allowed = H.cfg.models_allowed || [];
  if (allowed.includes(rc)) return rc;
  if (!rejectedRC.has(rc)) { rejectedRC.add(rc); log("model.rejected", { model_kind: kind, value: rc.slice(0, 60), using: def }); }
  return def;
}
const snapshotMinutes = () => Number((H.rcGet && H.rcGet("snapshot_minutes").asNumber()) || H.cfg?.snapshot_minutes || 5);
const track = (name, p) => { try { H.analytics && H.logEvent(H.analytics, name, p); } catch {} };

// One GenerativeModel per (mode, model) for the whole session; system prompt and tools travel with each request.
function cloudModel(name) {
  const id = "cloud:" + name;
  if (!H.models.has(id)) {
    const { getGenerativeModel, InferenceMode } = H.mods;
    H.models.set(id, getGenerativeModel(H.ai, { mode: InferenceMode.ONLY_IN_CLOUD, inCloudParams: { model: name } }, { timeout: T.firstByte }));
  }
  return H.models.get(id);
}
const OFFLINE_SCHEMA = {
  type: "object",
  properties: {
    intent: { type: "string", enum: ["question", "build_request", "other"] },
    answer: { type: "string" },
    draft: { type: "object", properties: { title: { type: "string" }, summary: { type: "string" }, steps: { type: "array", items: { type: "string" } } },
             required: ["title", "summary", "steps"] },
  },
  required: ["intent", "answer"],
};
// Languages the Chrome Prompt API officially accepts for expectedInputs / expectedOutputs
// (https://developer.chrome.com/docs/ai/prompt-api, "Add expected input and output"). Anything else is NOT mapped
// to English: Dora tells the user offline help is unavailable in that language and offers cloud Gemini instead.
export const NANO_LANGS = ["en", "es", "ja", "de", "fr"];
const NANO_SYSTEM_LANG = "en"; // Dora's instructions to the model are written in English
const baseLang = (l) => String(l || "").toLowerCase().split(/[-_]/)[0];
export function nanoLang(l) { const b = baseLang(l); return NANO_LANGS.includes(b) ? b : null; }
// The exact options used for availability(), create() and the Firebase AI Logic onDeviceParams. The Prompt API docs
// require availability() to be called with the same options as create().
export function nanoOptions(lang) {
  const l = nanoLang(lang);
  if (!l) return null;
  return { expectedInputs: [{ type: "text", languages: [...new Set([NANO_SYSTEM_LANG, l])] }],
           expectedOutputs: [{ type: "text", languages: [l] }] };
}
function deviceModel(lang, constraint = OFFLINE_SCHEMA) {
  const l = nanoLang(lang);
  if (!l) throw new DoraError("device_language_unsupported", lang);
  const id = "device:" + l + (constraint ? ":json" : "");
  if (!H.models.has(id)) {
    const { getGenerativeModel, InferenceMode } = H.mods;
    H.models.set(id, getGenerativeModel(H.ai, {
      mode: InferenceMode.ONLY_ON_DEVICE,
      onDeviceParams: { createOptions: nanoOptions(l), ...(constraint ? { promptOptions: { responseConstraint: constraint } } : {}) },
    }));
  }
  return H.models.get(id);
}
// Summaries: Gemini Nano when it is installed for this language, otherwise the fast cloud model. Languages Nano does
// not support go straight to the cloud model, so the device is never asked for a language it cannot write.
function summaryModel(lang) {
  const l = nanoLang(lang);
  if (!l) return cloudModel(modelName("fast"));
  const id = "hybrid:" + l + ":" + modelName("fast");
  if (!H.models.has(id)) {
    const { getGenerativeModel, InferenceMode } = H.mods;
    H.models.set(id, getGenerativeModel(H.ai, { mode: InferenceMode.PREFER_ON_DEVICE, onDeviceParams: { createOptions: nanoOptions(l) },
                                                inCloudParams: { model: modelName("fast") } }, { timeout: T.firstByte }));
  }
  return H.models.get(id);
}

/* On-device model availability (Chrome Prompt API, used through Firebase AI Logic), per language. */
async function deviceAvailability(lang = NANO_SYSTEM_LANG) {
  const opts = nanoOptions(lang);
  if (!opts) return "language_unsupported";
  try {
    if (typeof LanguageModel === "undefined") return "unsupported";
    return await LanguageModel.availability(opts);
  } catch (e) { return e?.name === "NotSupportedError" ? "language_unsupported" : "unsupported"; }
}
async function refreshDevice(lang = NANO_SYSTEM_LANG) {
  const t0 = performance.now();
  const s = await deviceAvailability(lang);
  const st = s === "unavailable" ? "unsupported" : s;
  H.device.langs[baseLang(lang)] = st;
  if (baseLang(lang) === NANO_SYSTEM_LANG || H.device.state === "unknown") H.device.state = st === "language_unsupported" ? H.device.state : st;
  H.device.lastCheckMs = Math.round(performance.now() - t0);
  emit(); return st;
}
export async function deviceLanguages() {
  const out = {};
  for (const l of NANO_LANGS) out[l] = await refreshDevice(l);
  return out;
}

// Must be called from a user gesture. Downloads Gemini Nano for the given language (default: the UI language).
// A language the Prompt API does not support returns "language_unsupported": nothing is downloaded and Nano is never
// reported as enabled for that language (no silent switch to English).
export async function enableOfflineAI(lang = I18n.lang()) {
  await H.ready;
  const l = nanoLang(lang);
  if (!l) {
    H.device.langs[baseLang(lang)] = "language_unsupported";
    log("device.language_unsupported", { lang: baseLang(lang), supported: NANO_LANGS.join(",") });
    emit();
    return "language_unsupported";
  }
  const pre = await refreshDevice(l);
  if (pre === "unsupported" || pre === "language_unsupported") return pre;
  const m = H.mods.getGenerativeModel(H.ai, { mode: H.mods.InferenceMode.PREFER_ON_DEVICE, onDeviceParams: { createOptions: nanoOptions(l) } });
  H.device.state = "downloading"; emit();
  const t0 = performance.now();
  try { await m.initializeDeviceModel((p) => { H.device.progress = p; emit(); }); }
  finally { await refreshDevice(NANO_SYSTEM_LANG); if (l !== NANO_SYSTEM_LANG) await refreshDevice(l); }
  H.init.nano_download_ms = Math.round(performance.now() - t0);
  log("device.enabled", { state: H.device.state, lang: l });
  track("offline_ai_enabled", { state: H.device.state });
  return H.device.state;
}

/* ---------------- cloud turn ---------------- */
function toContents(history) {
  const out = [];
  for (const m of history || []) {
    const role = m.role === "assistant" ? "model" : "user";
    if (!out.length && role === "model") continue; // Gemini histories start with the user
    const last = out[out.length - 1];
    if (last && last.role === role) last.parts[0].text += "\n\n" + m.content;
    else out.push({ role, parts: [{ text: m.content || "" }] });
  }
  return out;
}
const textOf = (resp) => { try { return resp.text() || ""; } catch { return ""; } };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// Unicode-aware word boundaries (JS \b is ASCII-only, so "crée" or "löschen" at the end of a word never matched).
const BUILD_RE = /(?<![\p{L}\p{N}])(create|build|deploy|launch|set ?up|spin up|provision|host|delete|remove|destroy|terminate|scale|resize|migrate|crée|créer|déployer|supprimer|crea|creare|distribuire|eliminare|unda|tengeneza|weka|futa|crear|desplegar|eliminar|erstelle|erstellen|bereitstellen|löschen|criar|implantar|excluir)(?![\p{L}\p{N}])/iu;
// Questions ABOUT earlier work ("What did you just create?", "what did we deploy last week?", "Qu'as-tu créé ?")
// contain a build verb but are recall questions: they are answered from the operation records in the prompt, so they
// go to the fast model. Sending them to the deep model was a large part of the "slow memory" turns.
const RECALL_RE = /^\s*(what|which|did|have|has|was|were|when|where|why|how|show|list|tell me|remind|qu['’]|quel|quels|quelle|avez|as-tu|est-ce|cosa|che cosa|quale|hai|abbiamo|nini|je|ulifanya|qué|que|cuál|cuáles|has|hemos|was|welche|welcher|hast|habt|haben|wann|o que|qual|quais|você|voce)(?![\p{L}\p{N}])[^]*\?\s*$/iu;
export const isRecallQuestion = (t) => RECALL_RE.test(String(t || ""));
export const isBuildRequest = (t) => BUILD_RE.test(String(t || "")) && !isRecallQuestion(t);

// Streams one model step. The SDK timeout covers the time to first byte; an idle timer covers stalled streams.
// Reports when the first chunk arrived (any chunk, including function calls) and when the first text arrived.
async function streamStep(model, req, { onText, signal, t0 }) {
  const ctl = new AbortController();
  const stop = () => ctl.abort(new DOMException("Timeout has expired.", "AbortError"));
  const outer = () => ctl.abort(signal.reason);
  if (signal) { if (signal.aborted) outer(); else signal.addEventListener("abort", outer, { once: true }); }
  let idle = setTimeout(stop, T.firstByte + T.idle), text = "", firstChunk = null, firstText = null;
  const ts = performance.now();
  try {
    const res = await model.generateContentStream(req, { signal: ctl.signal });
    for await (const chunk of res.stream) {
      if (firstChunk === null) firstChunk = performance.now() - t0;
      clearTimeout(idle); idle = setTimeout(stop, T.idle);
      const t = textOf(chunk);
      if (t) { if (firstText === null) firstText = performance.now() - t0; text += t; onText && onText(text); }
    }
    const resp = await res.response;
    return { resp, text: text || textOf(resp), firstChunk, firstText, ms: performance.now() - ts };
  } catch (e) {
    e.streamed = text;
    // If Firebase's stream parser fails, retry this model step non-streaming. Tools are only
    // executed after the response is parsed, so this cannot repeat an infrastructure action.
    if (/parse-failed|failed to parse stream/i.test(String(e?.code || "")+" "+String(e?.message || "")) && !signal?.aborted) {
      try {
        const fallback = await model.generateContent(req, { signal: ctl.signal });
        const resp = fallback.response, fallbackText = textOf(resp);
        if (fallbackText || (resp.functionCalls && resp.functionCalls()?.length)) {
          log("cloud.stream_fallback", { streamed_chars: text.length, fallback_text: fallbackText.length });
          return { resp, text: fallbackText || text, firstChunk, firstText, ms: performance.now() - ts, fallback: true };
        }
      } catch (fallbackError) { log("cloud.stream_fallback_failed", { code: classify(fallbackError) }); }
    }
    throw e;
  }
  finally { clearTimeout(idle); signal && signal.removeEventListener("abort", outer); }
}

async function cloudTurn(start, { onStep, onDelta, signal, deep, t0 = performance.now() }) {
  const tier = deep ? "deep" : "fast", other = deep ? "fast" : "deep";
  let name = modelName(tier), switched = false;
  const contents = toContents(start.history);
  contents.push({ role: "user", parts: [{ text: start.turn }] });
  const planIds = [], segs = [];
  const tools = [];
  let calls = 0, source = "in_cloud", stopped = true, firstChunk = null, firstText = null, modelMs = 0, toolMs = 0, steps = 0;
  const deadline = Date.now() + T.turn;
  const partial = (cur = "") => [...segs, cur].filter(Boolean).join("\n\n");
  for (let step = 0; step < 12; step++) {
    if (signal?.aborted) throw cancelled({ partial: partial(), planIds });
    if (Date.now() > deadline) throw new DoraError("timeout", "turn budget exceeded", { partial: partial(), planIds });
    let out, attempt = 0;
    for (;;) {
      try {
        out = await streamStep(cloudModel(name), { contents, systemInstruction: start.system, tools: [{ functionDeclarations: H.cfg.tools }] }, {
          signal, t0, onText: (t) => { onDelta && onDelta(partial(t)); },
        });
        break;
      } catch (e) {
        if (signal?.aborted) throw cancelled({ partial: partial(e.streamed), planIds });
        const code = classify(e);
        log("cloud.error", { model: name, code, status: e?.customErrorData?.status || null, step });
        // A step that already streamed text or ran tools is never silently re-sent with a different model.
        // Bounded recovery: one retry on the same model for transient faults, then at most one switch to the other
        // configured (and validated) model, first step only, nothing streamed yet; then a structured error.
        if (RETRYABLE.has(code) && attempt === 0 && !e.streamed) { attempt++; await sleep(1200); continue; }
        const alt = modelName(other);
        if (FALLBACK.has(code) && !switched && step === 0 && !segs.length && !e.streamed && alt && alt !== name) {
          switched = true; attempt = 0; log("cloud.fallback", { from: name, to: alt, code }); name = alt; continue;
        }
        throw new DoraError(code, e?.message || String(e), { status: e?.customErrorData?.status, model: name, partial: partial(e.streamed), planIds });
      }
    }
    const { resp, text } = out;
    steps++; modelMs += out.ms;
    if (firstChunk === null && out.firstChunk !== null) firstChunk = out.firstChunk;
    if (firstText === null && out.firstText !== null) firstText = out.firstText;
    source = resp.inferenceSource || source;
    if (text) segs.push(text);
    const fcs = resp.functionCalls() || [];
    if (!fcs.length) { stopped = false; break; }
    contents.push(resp.candidates[0].content); // keep the model turn intact (thought signatures included)
    const parts = [];
    for (const fc of fcs) {
      let result;
      if (++calls > (start.max_tool_calls || 24)) result = { error: "tool call limit reached for this turn" };
      else {
        onStep && onStep(fc.name);
        const tt = performance.now();
        try {
          const d = await api("/hybrid/tool", { method: "POST", signal, body: { conversation_id: start.conversation_id, turn_id: start.turn_id, name: fc.name, args: fc.args || {} } });
          planIds.push(...(d.plan_ids || [])); result = d.result;
          tools.push({ name: fc.name, ms: Math.round(performance.now() - tt), server_ms: d.server_ms ?? null });
        } catch (e) {
          if (e.code === "cancelled" || signal?.aborted) throw cancelled({ partial: partial(), planIds });
          if (e.code === "tool_limit" || e.code === "auth_expired") throw Object.assign(e, { partial: partial(), planIds });
          result = { error: e.detail || e.code };
          tools.push({ name: fc.name, ms: Math.round(performance.now() - tt), error: e.code || classify(e) });
        } finally { toolMs += performance.now() - tt; }
      }
      if (JSON.stringify(result ?? null).length > 12000) result = { truncated: JSON.stringify(result).slice(0, 12000) };
      parts.push({ functionResponse: { name: fc.name, response: { result } } });
    }
    contents.push({ role: "user", parts });
  }
  if (stopped) throw new DoraError("tool_limit", "12 model steps", { partial: partial(), planIds });
  const r = { first_chunk_ms: firstChunk === null ? null : Math.round(firstChunk), first_text_ms: firstText === null ? null : Math.round(firstText),
              model_ms: Math.round(modelMs), tool_ms: Math.round(toolMs), steps, tool_calls: calls };
  // which tools ran and how long each took (browser round trip vs. server time), and whether the deep model was used
  log("turn.cloud", { model: name, deep: !!deep, source, ...r, tools, plans: planIds.length });
  return { reply: segs.join("\n\n"), planIds, source, model: name, timing: r };
}

/* ---------------- offline turn (Gemini Nano on this device) ---------------- */
const LANG_NAMES = { en: "English", es: "Spanish", ja: "Japanese", de: "German", fr: "French" };
function nanoPrompt({ text, ctx, history, lang, when }) {
  return `You are Dora, an assistant that helps people build and run their cloud projects.
The device is OFFLINE. You cannot reach the cloud and you cannot run tools.
You only know the PROJECT SNAPSHOT below, saved ${when}. It may be out of date.
Rules:
- Answer only from the snapshot and the earlier offline messages. Never invent resources, numbers or outcomes.
- If the snapshot does not contain the answer, say so plainly.
- Never claim you created, changed, deployed or deleted anything.
- If the user asks to create, change, deploy, scale or delete anything, set intent "build_request" and fill "draft":
  a short title (max 8 words), a one-sentence summary, and 2 to 6 concrete steps Dora should take when back online.
  In "answer", briefly say the request is saved as a draft for when the connection returns.
- Otherwise set intent "question" (or "other") and answer briefly.
- Write "answer" and the draft in ${LANG_NAMES[lang] || lang} (language code "${lang}"), the language the user wrote in.

PROJECT SNAPSHOT
${ctx}
${history ? `\nEARLIER OFFLINE MESSAGES IN THIS CHAT\n${history}\n` : ""}
USER REQUEST
${text}`;
}

// The SDK does not pass an AbortSignal to the on-device prompt, so the time limit is enforced with a race.
function withTimeout(p, ms, signal) {
  return new Promise((res, rej) => {
    const to = setTimeout(() => rej(new DoraError("timeout", `on-device answer took longer than ${ms} ms`)), ms);
    const ab = () => rej(cancelled());
    if (signal) { if (signal.aborted) ab(); else signal.addEventListener("abort", ab, { once: true }); }
    p.then(res, rej).finally(() => { clearTimeout(to); signal && signal.removeEventListener("abort", ab); });
  });
}
const stripFences = (t) => String(t || "").trim().replace(/^```(?:json)?\s*/i, "").replace(/```\s*$/, "");

async function nanoGenerate(lang, prompt, { signal, onDelta } = {}) {
  const t0 = performance.now();
  let first = null, text = "";
  const run = (async () => {
    const res = await deviceModel(lang).generateContentStream(prompt);
    for await (const chunk of res.stream) {
      if (first === null) first = performance.now() - t0;
      const t = textOf(chunk); if (t) { text += t; onDelta && onDelta(text); }
    }
    const resp = await res.response;
    // The SDK sets inferenceSource on every response. A missing value is not evidence of on-device inference.
    return { source: resp.inferenceSource || "unknown", text: text || textOf(resp) };
  })();
  run.catch(() => {});
  const r = await withTimeout(run, T.offlineAnswer, signal);
  return { ...r, first_chunk_ms: first === null ? null : Math.round(first), total_ms: Math.round(performance.now() - t0) };
}

// uiLang: language of Dora's own notices. contentLang: language the user actually wrote in (may differ, e.g. Japanese
// typed into an English UI). Nano is only used when it officially supports contentLang.
async function offlineTurn({ text, conversationId, lang, contentLang, signal }) {
  const t0 = performance.now();
  const uiLang = lang;
  const wrote = baseLang(contentLang || lang);
  const snap = await Snapshots.latest();
  const when = snap ? new Date(snap.taken_at).toLocaleString(uiLang, { dateStyle: "medium", timeStyle: "short" }) : "-";
  const prior = (await OfflineTurns.list(conversationId)).slice(-3).map((x) => `user: ${x.user_text}\ndora: ${x.reply}`).join("\n");
  let out = null, source = "none", failure = null, avail = null, availMs = null;
  const nl = nanoLang(wrote);
  if (!nl) failure = "device_language_unsupported";
  else if (!H.ai) failure = "ai_unavailable";
  else {
    const ta = performance.now();
    avail = await refreshDevice(nl);
    availMs = Math.round(performance.now() - ta);
    if (avail !== "available") failure = avail === "language_unsupported" ? "device_language_unsupported" : "device_model_unavailable";
  }
  if (!failure) {
    const ctx = snapshotText(snap, text, conversationId, 14000 - Math.min(prior.length, 4000));
    try {
      const g = await nanoGenerate(nl, nanoPrompt({ text, ctx, history: prior.slice(-4000), lang: nl, when }), { signal });
      // Only a response the SDK labels on_device is used. Anything else (in_cloud, missing) is discarded unread:
      // it is never shown as a Nano answer and the turn is not reported as offline inference.
      if (g.source !== "on_device") throw new DoraError("device_unverified", `inferenceSource=${String(g.source).slice(0, 20)}`);
      source = "on_device";
      metric("nano", { lang: nl, availability_ms: availMs, first_chunk_ms: g.first_chunk_ms, total_ms: g.total_ms, ok: true });
      out = JSON.parse(stripFences(g.text));
      if (!out || typeof out.answer !== "string" || !out.answer.trim()) throw new DoraError("device_error", "unparseable on-device answer");
    } catch (e) {
      if (e?.code === "cancelled") throw e;
      failure = classifyDevice(e);
      metric("nano", { lang: nl, availability_ms: availMs, total_ms: Math.round(performance.now() - t0), ok: false, code: failure });
      log("device.error", { code: failure, message: String(e.message || e).slice(0, 200) }); out = null; source = "none";
    }
  }
  let reply, draft = null;
  if (out) {
    reply = `${I18n.t("offline.reply_head", { when }, uiLang)}\n\n${out.answer}`;
    if (out.intent === "build_request") {
      const d = out.draft || {};
      draft = await Drafts.add({ title: String(d.title || text).slice(0, 80), summary: String(d.summary || ""), steps: (Array.isArray(d.steps) ? d.steps : []).slice(0, 6).map(String),
                                 request: text, conversation_id: conversationId || null, snapshot_at: snap?.taken_at || null, lang: wrote, source });
    }
  } else {
    // No usable local model: say so honestly, keep the request for cloud Gemini, and show only facts copied from the snapshot.
    draft = await Drafts.add({ title: text.slice(0, 80), summary: "", steps: [], request: text, conversation_id: conversationId || null,
                               snapshot_at: snap?.taken_at || null, lang: wrote, source: "none" });
    const rows = snap ? snapshotMatches(snap, text) : [];
    const head = failure === "device_language_unsupported"
      ? I18n.t("offline.lang_unsupported", { language: langLabel(wrote, uiLang) }, uiLang)
      : I18n.t(snap ? "offline.no_model" : "offline.no_snapshot", {}, uiLang);
    reply = head + (rows.length ? `\n\n${I18n.t("offline.reply_head", { when }, uiLang)}\n` + rows.map((r) => "- " + r).join("\n") : "");
  }
  // The UI renders the saved-draft card itself, so the note is not repeated in the reply text.
  const turn = { id: crypto.randomUUID(), user_text: text, reply, at: new Date().toISOString(), source: source === "on_device" ? "on_device" : "snapshot",
                 draft_id: draft?.id || null };
  await OfflineTurns.add(conversationId, turn);
  askNotifyPermission();
  log("turn.offline", { source, intent: out?.intent || null, failure, lang: wrote, ms: Math.round(performance.now() - t0), snapshot: !!snap });
  track("offline_turn", { source, intent: out?.intent || "none" });
  return { offline: true, reply, plan_ids: [], source, draft, failure, snapshot_at: snap?.taken_at || null, conversation_id: conversationId };
}
function langLabel(code, uiLang) {
  try { return new Intl.DisplayNames([uiLang], { type: "language" }).of(code) || code; } catch { return code; }
}

/* ---------------- rolling summary (hybrid routing) ---------------- */
async function summarize(job, conversationId, lang) {
  if (!job || !H.ai || !isOnline()) return;
  const lines = job.messages.map((m) => `${m.role}: ${m.content}`).join("\n").slice(-12000);
  const prompt = `Update this running summary of a conversation between a user and Dora, a cloud engineering assistant.
Keep facts: goals, chosen accounts and regions, resources, plan numbers and outcomes, preferences and open questions.
Use at most 180 words, in the language of the conversation${nanoLang(lang) ? ` (${LANG_NAMES[nanoLang(lang)]})` : ""}. Output only the summary.

PREVIOUS SUMMARY
${job.previous || "(none)"}

NEW MESSAGES
${lines}`;
  const t0 = performance.now();
  try {
    const resp = (await summaryModel(lang).generateContent(prompt)).response;
    const text = textOf(resp).trim();
    const src = resp.inferenceSource === "on_device" ? "on_device" : "in_cloud";
    metric("summary", { source: src, lang: baseLang(lang), ms: Math.round(performance.now() - t0) });
    if (!text) return;
    await api("/hybrid/summary", { method: "POST", body: { conversation_id: conversationId, through: job.through, summary: text.slice(0, 4000), inference_source: src } });
    log("summary", { source: src, ms: Math.round(performance.now() - t0) });
  } catch (e) { log("summary.failed", { code: e.code || classify(e) }); }
}
const idle = (f) => (window.requestIdleCallback ? requestIdleCallback(f, { timeout: 5000 }) : setTimeout(f, 1500));

/* ---------------- public: one chat turn ---------------- */
// lang: the UI / reply language. contentLang: the language detected in the text itself (defaults to lang).
export async function turn({ text, conversationId, attachmentIds = [], onStep, onDelta, signal, lang, contentLang, retryTurnId = null }) {
  lang = lang || I18n.lang();
  contentLang = contentLang || lang;
  const t0 = performance.now();
  if (H.net === "reconnecting") await tick();
  if (!isOnline()) return offlineTurn({ text, conversationId, lang, contentLang, signal });
  try { await H.ready; } catch (e) { throw new DoraError("ai_unavailable", e?.detail || e?.message); }
  if (signal?.aborted) throw cancelled();
  const start = await api("/hybrid/turn/start", { method: "POST", signal, body: { message: text, conversation_id: conversationId, attachment_ids: attachmentIds, locale: lang, content_lang: baseLang(contentLang), retry_turn_id: retryTurnId } });
  const startMs = Math.round(performance.now() - t0);
  const deep = isBuildRequest(text) || attachmentIds.length > 0;
  let r;
  try { r = await cloudTurn(start, { onStep, onDelta, signal, deep, t0 }); }
  catch (e) {
    if (!navigator.onLine) {
      setNet("offline");
      // The server cannot be reached now. Queue the interrupted exchange locally so a reload
      // cannot erase it; reconnect sync will persist it to the conversation later.
      await OfflineTurns.add(start.conversation_id, { id: crypto.randomUUID(), user_text: start.user_text,
        reply: e.partial || "Connection was lost before Dora could finish. Your request is saved on this device.",
        at: new Date().toISOString(), source: "snapshot", draft_id: null });
      throw new DoraError("offline", e.message, { conversationId: start.conversation_id, partial: e.partial });
    }
    if (e?.code === "app_check") { H.ac.observed = "rejected"; H.appCheck = appCheckState().state; emit(); }
    metric("cloud", { ok: false, code: e?.code || classify(e), start_api_ms: startMs, total_ms: Math.round(performance.now() - t0) });
    let retryId = null;
    try { const saved = await api("/hybrid/turn/fail", { method: "POST", body: { conversation_id: start.conversation_id, turn_id: start.turn_id, user_text: start.user_text, partial: e.partial || "", attachment_ids: attachmentIds, retry_turn_id: retryTurnId } }); retryId = saved.retry_turn_id || start.turn_id; }
    catch (saveError) { log("turn.failure_save_failed", { code: saveError.code || classify(saveError) }); }
    throw Object.assign(e instanceof DoraError ? e : new DoraError(classify(e), e?.message), { conversationId: start.conversation_id, retryTurnId: retryId });
  }
  // A successful cloud call without an App Check provider proves enforcement is off for this API.
  if (H.ac.observed !== "rejected") { H.ac.observed = H.ac.provider === "none" ? "accepted_without_token" : "accepted_with_token"; H.appCheck = appCheckState().state; }
  track("cloud_turn", { plans: r.planIds.length, model: r.model });
  const tf = performance.now();
  let fin;
  try {
    fin = await api("/hybrid/turn/finish", { method: "POST", body: {
      conversation_id: start.conversation_id, turn_id: start.turn_id, user_text: start.user_text, reply: r.reply || "…", plan_ids: r.planIds,
      attachment_ids: attachmentIds, inference_source: r.source === "on_device" ? "on_device" : "in_cloud", notice: start.notice, retry_turn_id: retryTurnId } });
  } catch (e) {
    // The answer was generated but the finish request failed. Persist the interrupted exchange too.
    let retryId = null;
    try {
      const saved = await api("/hybrid/turn/fail", { method: "POST", body: { conversation_id: start.conversation_id, turn_id: start.turn_id, user_text: start.user_text, partial: r.reply || "", attachment_ids: attachmentIds, retry_turn_id: retryTurnId } });
      retryId = saved.retry_turn_id || start.turn_id;
      if (saved.already_completed) {
        const timing = { ...r.timing, start_api_ms: startMs, finish_api_ms: Math.round(performance.now() - tf), total_ms: Math.round(performance.now() - t0) };
        metric("cloud", { ok: true, recovered_finish: true, model: r.model, ...timing });
        return { conversation_id: start.conversation_id, reply: saved.reply, plan_ids: saved.plan_ids || [],
                 title: saved.title, context: saved.context, summarize: null, source: r.source, model: r.model, timing };
      }
    } catch (saveError) { log("turn.failure_save_failed", { code: saveError.code || classify(saveError) }); }
    throw Object.assign(e, { partial: r.reply, conversationId: start.conversation_id, planIds: r.planIds, retryTurnId: retryId });
  }
  const timing = { ...r.timing, start_api_ms: startMs, finish_api_ms: Math.round(performance.now() - tf), total_ms: Math.round(performance.now() - t0) };
  metric("cloud", { ok: true, model: r.model, ...timing });
  if (fin.summarize) idle(() => summarize(fin.summarize, fin.conversation_id, contentLang));
  return { ...fin, source: r.source, model: r.model, timing };
}

// Save a request as a draft without asking any model (used from error cards: quota, overload, offline).
export async function saveDraft({ text, conversationId, lang }) {
  const snap = await Snapshots.latest().catch(() => null);
  return Drafts.add({ title: text.slice(0, 80), summary: "", steps: [], request: text, conversation_id: conversationId || null,
                      snapshot_at: snap?.taken_at || null, lang: lang || I18n.lang(), source: "none" });
}

// Important events refresh the snapshot right away (still deduplicated by the content hash on the server).
export function event(name) {
  log("event", { name });
  // The snapshot build inspects every connected account live. Run it a little later, when the browser is idle, so it
  // does not compete with the plan card's polling and the worker at exactly the moment a plan is shown or applied.
  if (["plan_proposed", "plan_completed", "account_connected"].includes(name)) setTimeout(() => idle(() => Snapshots.take(name, { force: true })), 8000);
}

// Diagnostics page: run one tiny request through a given routing mode and report where it actually ran.
export async function selfTest(kind, { lang = I18n.lang() } = {}) {
  try { await H.ready; } catch (e) { return { ok: false, kind, code: "ai_unavailable" }; }
  const t0 = performance.now();
  try {
    let model, prompt = "Reply with the single word OK.";
    if (kind === "cloud" || kind === "cloud_stream") {
      if (!isOnline()) return { ok: false, kind, code: "offline" };
      model = cloudModel(modelName("fast"));
      if (kind === "cloud_stream") {
        const res = await model.generateContentStream(prompt);
        let chunks = 0, streamed = "";
        for await (const chunk of res.stream) { chunks++; streamed += textOf(chunk); }
        const final = await res.response;
        const r = { ok: true, kind, inferenceSource: final.inferenceSource || null, chunks, streamed_chars: streamed.length, text: (streamed || textOf(final)).slice(0, 40), ms: Math.round(performance.now() - t0) };
        metric("selftest", r); log("selftest", r); return r;
      }
    } else if (kind === "device") {
      const l = nanoLang(lang);
      if (!l) return { ok: false, kind, lang: baseLang(lang), code: "device_language_unsupported", state: "language_unsupported" };
      const st = await refreshDevice(l);
      if (st !== "available") return { ok: false, kind, lang: l, code: st === "language_unsupported" ? "device_language_unsupported" : "device_model_unavailable", state: st };
      const g = await nanoGenerate(l, prompt);
      if (g.source !== "on_device") { const r = { ok: false, kind, lang: l, code: "device_unverified", inferenceSource: g.source, ms: g.total_ms }; log("selftest", r); return r; }
      const r = { ok: true, kind, lang: l, inferenceSource: g.source, text: g.text.slice(0, 40), first_chunk_ms: g.first_chunk_ms, ms: g.total_ms };
      metric("selftest", r); log("selftest", r); return r;
    } else {
      if (!isOnline()) return { ok: false, kind, code: "offline" };
      model = summaryModel(lang);
    }
    const resp = (await model.generateContent(prompt)).response;
    const r = { ok: true, kind, inferenceSource: resp.inferenceSource || null, text: textOf(resp).slice(0, 40), ms: Math.round(performance.now() - t0) };
    if (kind === "cloud" && H.ac.observed !== "rejected") { H.ac.observed = H.ac.provider === "none" ? "accepted_without_token" : "accepted_with_token"; H.appCheck = appCheckState().state; }
    metric("selftest", r); log("selftest", r);
    return r;
  } catch (e) {
    const code = kind === "device" ? classifyDevice(e) : classify(e);
    if (code === "app_check") { H.ac.observed = "rejected"; H.appCheck = appCheckState().state; }
    const r = { ok: false, kind, code, message: String(e.message || e).slice(0, 300), ms: Math.round(performance.now() - t0) };
    log("selftest", r);
    return r;
  }
}

/* ---------------- connectivity, snapshot loop, reconnect ---------------- */
// Returns { ok, reason, ms }. reason: "browser_offline" | "timeout" | "network" | "http_<status>".
// The reason is logged (Settings > Diagnostics) instead of being swallowed, so a "Reconnecting" can be explained.
async function probe() {
  if (!navigator.onLine) return { ok: false, reason: "browser_offline", ms: 0 };
  const t0 = performance.now(); const c = new AbortController(); const t = setTimeout(() => c.abort(), T.health);
  try {
    const r = await fetch(API + "/health", { cache: "no-store", signal: c.signal });
    return { ok: r.ok, reason: r.ok ? null : "http_" + r.status, ms: Math.round(performance.now() - t0) };
  } catch (e) {
    return { ok: false, reason: e?.name === "AbortError" ? "timeout" : "network", ms: Math.round(performance.now() - t0) };
  } finally { clearTimeout(t); }
}
function setNet(v) {
  if (v === H.net) return;
  const was = H.net; H.net = v; emit();
  log("net", { from: was, to: v });
  track(v === "online" ? "back_online" : v === "offline" ? "went_offline" : "reconnecting");
  if (v === "online" && was !== "online") onReconnect(was);
}
// Hysteresis: going offline routes chats to the on-device assistant, so a false "offline" is costly.
// - the browser's own offline signal is trusted immediately;
// - an API response in the last 30 s counts as reachable (a slow probe behind a busy server is not an outage);
// - the 1st failed probe is silent and re-probes after 3 s, the 2nd shows "Reconnecting", the 3rd goes offline;
// - failures are not counted while the tab is hidden (browsers throttle timers there); it re-probes when visible.
const OFFLINE_AFTER = 3;
async function tick() {
  const p = await probe();
  const recentApi = Date.now() - H.lastApiOk < 30000;
  if (p.ok) { H.fails = 0; H.netReason = null; setNet("online"); }
  else if (p.reason === "browser_offline") { H.fails = OFFLINE_AFTER; H.netReason = "browser_offline"; setNet("offline"); }
  else if (recentApi || document.hidden) { log("health.miss", { reason: p.reason, ms: p.ms, ignored: recentApi ? "recent_api_ok" : "hidden" }); }
  else {
    H.fails++; H.netReason = "server_unreachable";
    log("health.fail", { reason: p.reason, ms: p.ms, fails: H.fails });
    if (H.fails >= OFFLINE_AFTER) setNet("offline");
    else if (H.fails >= 2 || H.net !== "online") setNet(H.net === "offline" ? "offline" : "reconnecting");
  }
  const next = H.net === "online" ? (H.fails ? 3000 : 15000) : 5000;
  clearTimeout(H.timer); H.timer = setTimeout(tick, next);
  if (isOnline() && localStorage.t && H.started && !H.snapSync) {
    const last = H.snap.created_at ? new Date(H.snap.created_at).getTime() : 0;
    if (!last) Snapshots.take("first");
    else if (Date.now() - last > snapshotMinutes() * 60000) Snapshots.take("interval");
  }
}
async function syncOffline() {
  const out = [];
  for (const k of await OfflineTurns.keys()) {
    const cid = k === "new" ? null : k;
    const turns = await OfflineTurns.list(cid);
    if (!turns.length) { await OfflineTurns.clear(cid); continue; }
    try {
      const r = await api("/hybrid/offline/sync", { method: "POST", body: { conversation_id: cid === null ? null : +cid, turns } });
      await OfflineTurns.drop(cid, turns.map((t) => t.id));
      // drafts written in a brand-new offline chat now belong to the chat the server just created
      if (k === "new") await Drafts.update((ds) => { ds.forEach((d) => { if (!d.conversation_id) d.conversation_id = r.conversation_id; }); });
      out.push({ from: k, conversation_id: r.conversation_id, saved: r.saved });
    } catch (e) { log("sync.failed", { conversation: k, code: e.code || classify(e) }); }
  }
  if (out.length) log("sync", { chats: out.length, turns: out.reduce((a, x) => a + x.saved, 0) });
  return out;
}
// Single flight: the browser "online" event, the health probe and boot can all trigger this at once.
function onReconnect(was) {
  if (!H.reconnecting) H.reconnecting = doReconnect(was).catch((e) => log("reconnect.failed", { code: e?.code || classify(e) })).finally(() => { H.reconnecting = null; });
  return H.reconnecting;
}
async function doReconnect(was) {
  if (!localStorage.t || !H.uid) return;
  const uid = H.uid;
  const before = await Snapshots.latest().catch(() => null);
  const synced = await syncOffline();
  const r = await Snapshots.take("reconnect", { force: true });
  if (H.uid !== uid) return; // signed out or switched user meanwhile
  const diff = before && r?.snapshot ? diffSnapshots(before, r.snapshot) : null;
  const drafts = await Drafts.list();
  if (synced.length) window.dispatchEvent(new CustomEvent("dora:synced", { detail: { synced } }));
  if (!drafts.length && !(diff && diff.any)) return;
  if (document.hidden && "Notification" in window && Notification.permission === "granted") {
    new Notification(I18n.t("reconnect.title"), { body: drafts.length ? I18n.t("reconnect.drafts", { n: drafts.length }) : I18n.t("reconnect.changed"), icon: "/static/dora-icon.png" });
  }
  window.dispatchEvent(new CustomEvent("dora:reconnect", { detail: { drafts, diff, was } }));
}
export async function pendingReconnect() { if (isOnline()) return onReconnect("boot"); }
function askNotifyPermission() {
  try { if ("Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch {}
}

async function syncSnapshotsAtStart(uid) {
  try {
    const st = await Snapshots.verify();
    if (H.uid !== uid) return;
    if (st.sync === "local_missing" || st.sync === "server_newer") await Snapshots.restore({ force: true }).catch(() => {});
    else if (st.sync === "server_missing" || st.sync === "local_newer" || st.sync === "none") await Snapshots.take(st.sync === "none" ? "first" : "startup", { force: true });
  } catch (e) { log("snapshot.sync_failed", { code: e?.code || classify(e) }); }
  // Drafts and offline turns from an earlier session are offered for sync even if the snapshot check failed.
  if (H.uid === uid && ((await Drafts.list()).length || (await OfflineTurns.keys()).length)) onReconnect("boot");
}

let visibilityHooked = false;
export async function start(user) {
  const uid = (user && user.id) || null;
  if (H.uid === uid && H.started) return;
  // A different user (or the first start): never carry the previous user's snapshot state over.
  H.uid = uid; H.started = true; H.snap = SNAP_DEFAULT(); H.lastSnapTry = 0;
  Object.assign(H.snap, (await kvGet(key("snapmeta")).catch(() => null)) || {});
  H.snap.available_offline = !!(await kvGet(key("snap:current")).catch(() => null));
  emit();
  refreshDevice();
  // Startup never waits for snapshots: the chat is usable at once. In the background the local copy is compared
  // with the server copy by content hash and reconciled (the server copy is only ever downloaded, never overwritten
  // from this device; a new server snapshot is always built from live data on the server).
  if (isOnline()) H.snapSync = syncSnapshotsAtStart(uid).finally(() => { H.snapSync = null; });
  tick();
  if (!visibilityHooked) { visibilityHooked = true; document.addEventListener("visibilitychange", () => { if (!document.hidden && H.started) tick(); }); }
}
export async function signOut() {
  await Snapshots.clear();
  for (const k of [...await OfflineTurns.keys()]) await OfflineTurns.clear(k === "new" ? null : k);
  for (const k of ["drafts", "chats", "chatbodies", "aes"]) await kvDel(key(k));
  keyCache.delete(key("aes")); // the in-memory key must go with the stored one
  clearTimeout(H.timer); H.timer = null;
  H.started = false; H.uid = null; H.snap = SNAP_DEFAULT(); H.lastSnapTry = 0;
  emit();
}

window.addEventListener("online", () => { if (H.net === "offline") setNet("reconnecting"); tick(); });
window.addEventListener("offline", () => { H.fails = OFFLINE_AFTER; H.netReason = "browser_offline"; setNet("offline"); });
H.ready = loadFirebase().catch((e) => { H.aiError = e.code || String(e.message || e); log("ai.failed", { error: H.aiError }); emit(); throw e; });
H.ready.catch(() => {});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch((e) => console.warn("sw", e));

window.DoraHybrid = { turn, start, onStatus, isOnline, enableOfflineAI, Snapshots, Drafts, OfflineTurns, ChatCache, diffSnapshots,
                      signOut, saveDraft, event, classify, classifyDevice, diagnostics, latency, metric, appCheckState, selfTest,
                      pendingReconnect, deviceLanguages, nanoLang, nanoOptions, NANO_LANGS, isBuildRequest, isRecallQuestion, DoraError };
window.dispatchEvent(new Event("dora:hybrid-ready"));
