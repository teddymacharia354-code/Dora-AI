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
const DB_NAME = "dora-hybrid";
const T = { firstByte: 30000, idle: 45000, turn: 150000, health: 4000, offlineAnswer: 60000 };
const MIN_SNAPSHOT_GAP = 30000;
const H = {
  net: navigator.onLine ? "online" : "offline", fails: 0, cfg: null, ai: null, mods: null, rc: null, analytics: null,
  uid: null, device: { state: "unknown", progress: 0 }, listeners: new Set(), timer: null, ready: null, aiError: null,
  appCheck: "loading", models: new Map(), lastSnapTry: 0, snapBusy: null,
  snap: { created_at: null, uploaded_at: null, cached_at: null, available_offline: false, error: null, location: null },
  diag: [],
};

/* ---------------- diagnostics ---------------- */
function log(kind, data = {}) {
  H.diag.push({ at: new Date().toISOString(), kind, ...data });
  if (H.diag.length > 80) H.diag.shift();
}
export function diagnostics() {
  return {
    net: H.net, device: { ...H.device }, appCheck: H.appCheck, aiReady: !!H.ai, aiError: H.aiError,
    models: H.cfg ? { fast: modelName("fast"), deep: modelName("deep") } : null, snapshot: { ...H.snap },
    sdk: FB.split("/").pop(), chrome: (navigator.userAgent.match(/Chrome\/(\d+)/) || [])[1] || null,
    promptApi: typeof LanguageModel !== "undefined", language: I18n.lang(), languageChoice: I18n.chosen(),
    events: H.diag.slice().reverse(),
  };
}

/* ---------------- status ---------------- */
const emit = () => H.listeners.forEach((f) => { try { f(status()); } catch (e) { console.warn(e); } });
function status() {
  return { net: H.net, online: H.net === "online", device: { ...H.device }, snapshot: { ...H.snap },
           snapshotAt: H.snap.created_at, ready: !!H.ai, appCheck: H.appCheck };
}
export function onStatus(f) { H.listeners.add(f); f(status()); return () => H.listeners.delete(f); }
export function isOnline() { return H.net === "online"; }

/* ---------------- structured errors ---------------- */
export class DoraError extends Error {
  constructor(code, detail = "", extra = {}) { super(code); this.code = code; this.detail = String(detail || ""); Object.assign(this, extra); }
}
const CODES = new Set(["offline", "network", "timeout", "quota_exhausted", "rate_limited", "overloaded", "app_check",
  "api_not_enabled", "model_not_found", "safety_blocked", "auth_expired", "server_error", "tool_limit", "ai_unavailable", "unknown"]);
export function classify(e) {
  if (e instanceof DoraError && CODES.has(e.code)) return e.code;
  if (!navigator.onLine || H.net === "offline") return "offline";
  const status = e?.status || e?.customErrorData?.status || 0;
  const msg = String(e?.message || e || "").toLowerCase();
  if (e?.name === "AbortError" || e?.name === "TimeoutError" || /timeout has expired|timed out|deadline/.test(msg)) return "timeout";
  if (/app.?check/.test(msg)) return "app_check";
  if (e?.code === "api-not-enabled" || /service_disabled|has not been used|api .*not.*enabled/.test(msg)) return "api_not_enabled";
  if (e?.dora && status === 401) return "auth_expired";
  if (e?.code === "tool_limit") return "tool_limit";
  if (status === 429 || /resource.?exhausted|\b429\b/.test(msg)) return /quota|billing|exceeded your current|limit: 0|per day/.test(msg) ? "quota_exhausted" : "rate_limited";
  if (status === 503 || /overloaded|\b503\b|unavailable/.test(msg)) return "overloaded";
  if (status === 404 || /model.*not found|not found.*model|is not supported for|no-model/.test(msg)) return "model_not_found";
  if (/safety|blocked|prohibited_content|recitation/.test(msg)) return "safety_blocked";
  if (status >= 500) return "server_error"; // the server answered, so this is not a connectivity problem
  if (/failed to fetch|networkerror|network error|load failed|fetch-error/.test(msg) || e instanceof TypeError) return "network";
  if (/\[5\d\d\b|internal error|\binternal\b/.test(msg)) return "server_error";
  return "unknown";
}
const RETRYABLE = new Set(["network", "overloaded", "server_error", "timeout"]);
const FALLBACK = new Set(["quota_exhausted", "rate_limited", "overloaded", "model_not_found", "server_error"]);

/* Dora server calls. Errors carry status + structured code so they can be translated. */
async function api(path, { method = "GET", body, signal } = {}) {
  const tok = localStorage.t || "";
  let r;
  try {
    r = await fetch("/api" + path, { method, signal, headers: { "Content-Type": "application/json", ...(tok ? { Authorization: "Bearer " + tok } : {}) },
                                      body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) { throw new DoraError(e?.name === "AbortError" ? "timeout" : navigator.onLine ? "network" : "offline", e?.message); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const det = d.detail;
    const code = (det && typeof det === "object" && det.code) || (r.status === 401 ? "auth_expired" : r.status >= 500 ? "server_error" : "unknown");
    throw Object.assign(new DoraError(code, typeof det === "string" ? det : det?.message || JSON.stringify(det || d)), { status: r.status, dora: true });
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
const setSealed = async (k, v) => kvSet(key(k), await seal(v));

/* ---------------- snapshots ---------------- */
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
    H.snapBusy = (async () => {
      const t0 = performance.now();
      try {
        const r = await api("/hybrid/snapshot", { method: "POST", body: { reason } });
        if (!r.meaningful) { log("snapshot.skipped", { reason, why: "no project state yet" }); return r; }
        const cur = await kvGet(key("snap:current"));
        const changed = !cur || (await unseal(cur))?.content_hash !== r.snapshot.content_hash;
        if (changed) {
          // cache first, then rotate: the previous copy is kept only for the reconnect diff
          const sealed = await seal(r.snapshot);
          if (cur) await kvSet(key("snap:previous"), cur);
          await kvSet(key("snap:current"), sealed);
        }
        H.snap.created_at = r.snapshot.taken_at;
        H.snap.cached_at = new Date().toISOString();
        H.snap.available_offline = true;
        if (r.stored_at) { H.snap.uploaded_at = r.stored_at; H.snap.location = r.location; }
        H.snap.error = r.store_error || null;
        await saveMeta();
        log("snapshot", { reason, changed: r.changed, cached: changed, uploaded: !!r.stored_at && !r.store_error,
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
  // New device or cleared storage: recover the last snapshot the server stored.
  async restore() {
    if (await kvGet(key("snap:current"))) return false;
    try {
      const r = await api("/hybrid/snapshot/latest");
      await kvSet(key("snap:current"), await seal(r.snapshot));
      Object.assign(H.snap, { created_at: r.snapshot.taken_at, uploaded_at: r.stored_at, location: r.location,
                              cached_at: new Date().toISOString(), available_offline: true, error: null });
      await saveMeta(); log("snapshot.restored", {});
      return true;
    } catch { return false; }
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
  async add(d) {
    const l = await this.list();
    const x = { id: crypto.randomUUID(), created: new Date().toISOString(), ...d };
    l.push(x); await this.save(l); return x;
  },
  async remove(id) { await this.save((await this.list()).filter((d) => d.id !== id)); },
};
const convKey = (cid) => `offline:${cid || "new"}`;
export const OfflineTurns = {
  async list(cid) { return (await getSealed(convKey(cid))) || []; },
  async add(cid, turn) { const l = await this.list(cid); l.push(turn); await setSealed(convKey(cid), l.slice(-50)); },
  async keys() { return ((await kvKeys()) || []).filter((k) => String(k).startsWith(key("offline:"))).map((k) => String(k).slice(key("offline:").length)); },
  async clear(cid) { await kvDel(key(convKey(cid))); },
};
// The last chats and their recent messages, so Dora can open with your work after a browser restart while offline.
export const ChatCache = {
  async putList(d) { await setSealed("chats", d); },
  async list() { return (await getSealed("chats")) || null; },
  async putChat(d) {
    const all = (await getSealed("chatbodies")) || {};
    all[d.id] = { ...d, messages: (d.messages || []).slice(-30), cached_at: new Date().toISOString() };
    const ids = Object.keys(all).sort((a, b) => (all[b].cached_at > all[a].cached_at ? 1 : -1)).slice(0, 15);
    await setSealed("chatbodies", Object.fromEntries(ids.map((i) => [i, all[i]])));
  },
  async chat(id) { return ((await getSealed("chatbodies")) || {})[id] || null; },
};

/* ---------------- Firebase AI Logic ---------------- */
async function loadFirebase() {
  const t0 = performance.now();
  try {
    const r = await fetch("/api/hybrid/config", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    H.cfg = await r.json();
    localStorage.dora_hybrid_cfg = JSON.stringify(H.cfg);
  } catch {
    H.cfg = JSON.parse(localStorage.dora_hybrid_cfg || "null");
  }
  if (!H.cfg) throw new DoraError("ai_unavailable", "no cached configuration");
  const [appMod, aiMod, acMod] = await Promise.all([
    import(`${FB}/firebase-app.js`), import(`${FB}/firebase-ai.js`), import(`${FB}/firebase-app-check.js`)]);
  const app = appMod.initializeApp(H.cfg.firebase);
  const k = H.cfg.appcheck || {};
  // A debug token may be supplied only from a developer's localhost browser storage. The server never returns one.
  const localHost = ["localhost", "127.0.0.1"].includes(location.hostname);
  const localDebugToken = localHost ? localStorage.getItem("dora_appcheck_debug_token") : null;
  if (k.enterprise_key || k.v3_key) {
    if (localDebugToken) self.FIREBASE_APPCHECK_DEBUG_TOKEN = localDebugToken;
    try {
      const provider = k.enterprise_key ? new acMod.ReCaptchaEnterpriseProvider(k.enterprise_key) : new acMod.ReCaptchaV3Provider(k.v3_key);
      acMod.initializeAppCheck(app, { provider, isTokenAutoRefreshEnabled: true });
      H.appCheck = localDebugToken ? "debug" : k.enterprise_key ? "enterprise" : "recaptcha-v3";
    } catch (e) { H.appCheck = "error"; log("appcheck.failed", { message: String(e.message || e) }); }
  } else H.appCheck = "off";
  H.ai = aiMod.getAI(app, { backend: new aiMod.GoogleAIBackend() });
  H.mods = aiMod;
  log("ai.ready", { ms: Math.round(performance.now() - t0), appCheck: H.appCheck });
  emit();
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
function modelName(kind) {
  const rc = H.rcGet && H.rcGet(kind === "deep" ? "cloud_model_deep" : "cloud_model").asString();
  return rc || (kind === "deep" ? H.cfg.cloud_model_deep || H.cfg.cloud_model : H.cfg.cloud_model);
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
const NANO_LANGS = ["en", "es", "ja"];
const nanoLang = (l) => (NANO_LANGS.includes(l) ? l : "en");
function deviceModel(lang) {
  const id = "device:" + nanoLang(lang);
  if (!H.models.has(id)) {
    const { getGenerativeModel, InferenceMode } = H.mods;
    H.models.set(id, getGenerativeModel(H.ai, {
      mode: InferenceMode.ONLY_ON_DEVICE,
      onDeviceParams: {
        createOptions: { expectedInputs: [{ type: "text", languages: ["en"] }], expectedOutputs: [{ type: "text", languages: [nanoLang(lang)] }] },
        promptOptions: { responseConstraint: OFFLINE_SCHEMA },
      },
    }));
  }
  return H.models.get(id);
}
function hybridModel() {
  if (!H.models.has("hybrid")) {
    const { getGenerativeModel, InferenceMode } = H.mods;
    H.models.set("hybrid", getGenerativeModel(H.ai, { mode: InferenceMode.PREFER_ON_DEVICE, inCloudParams: { model: modelName("fast") } }, { timeout: T.firstByte }));
  }
  return H.models.get("hybrid");
}

/* On-device model availability (Chrome Prompt API, used through Firebase AI Logic). */
async function deviceAvailability() {
  try {
    if (typeof LanguageModel === "undefined") return "unsupported";
    return await LanguageModel.availability({ expectedInputs: [{ type: "text", languages: ["en"] }], expectedOutputs: [{ type: "text", languages: ["en"] }] });
  } catch { return "unsupported"; }
}
async function refreshDevice() {
  const s = await deviceAvailability();
  H.device.state = s === "unavailable" ? "unsupported" : s; emit(); return H.device.state;
}

// Must be called from a user gesture. Downloads Gemini Nano in the background.
export async function enableOfflineAI() {
  await H.ready;
  if ((await refreshDevice()) === "unsupported") return "unsupported";
  const m = H.mods.getGenerativeModel(H.ai, { mode: H.mods.InferenceMode.PREFER_ON_DEVICE });
  H.device.state = "downloading"; emit();
  try { await m.initializeDeviceModel((p) => { H.device.progress = p; emit(); }); }
  finally { await refreshDevice(); }
  log("device.enabled", { state: H.device.state });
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
const BUILD_RE = /\b(create|build|deploy|launch|set ?up|spin up|provision|host|delete|remove|destroy|terminate|scale|resize|migrate|crée|créer|déployer|supprimer|crea|creare|distribuire|eliminare|unda|tengeneza|weka|futa|crear|desplegar|eliminar|erstelle|erstellen|bereitstellen|löschen|criar|implantar|excluir)\b/i;

// Streams one model step. The SDK timeout covers the time to first byte; an idle timer covers stalled streams.
async function streamStep(model, req, { onText, signal }) {
  const ctl = new AbortController();
  const stop = () => ctl.abort(new DOMException("Timeout has expired.", "AbortError"));
  const outer = () => ctl.abort(signal.reason);
  if (signal) { if (signal.aborted) outer(); else signal.addEventListener("abort", outer, { once: true }); }
  let idle = setTimeout(stop, T.firstByte + T.idle), text = "";
  try {
    const res = await model.generateContentStream(req, { signal: ctl.signal });
    for await (const chunk of res.stream) {
      clearTimeout(idle); idle = setTimeout(stop, T.idle);
      const t = textOf(chunk);
      if (t) { text += t; onText && onText(text); }
    }
    const resp = await res.response;
    return { resp, text: text || textOf(resp) };
  } finally { clearTimeout(idle); signal && signal.removeEventListener("abort", outer); }
}

async function cloudTurn(start, { onStep, onDelta, signal, deep }) {
  const tier = deep ? "deep" : "fast";
  let name = modelName(tier), switched = false;
  const contents = toContents(start.history);
  contents.push({ role: "user", parts: [{ text: start.turn }] });
  const planIds = [], segs = [];
  let calls = 0, source = "in_cloud", stopped = true, firstByte = null;
  const t0 = performance.now();
  const deadline = Date.now() + T.turn;
  for (let step = 0; step < 12; step++) {
    if (Date.now() > deadline) throw new DoraError("timeout", "turn budget exceeded");
    let out, attempt = 0;
    for (;;) {
      try {
        out = await streamStep(cloudModel(name), { contents, systemInstruction: start.system, tools: [{ functionDeclarations: H.cfg.tools }] }, {
          signal,
          onText: (t) => { if (firstByte === null) firstByte = Math.round(performance.now() - t0); onDelta && onDelta([...segs, t].join("\n\n")); },
        });
        break;
      } catch (e) {
        if (signal?.aborted) throw new DoraError("timeout", "cancelled", { cancelled: true });
        const code = classify(e);
        log("cloud.error", { model: name, code, status: e?.customErrorData?.status || null, step });
        // A step that already streamed text or ran tools is never silently re-sent with a different model.
        // Bounded recovery: one retry on the same model for transient faults, then at most one switch to the other
        // configured model (first step only, nothing streamed yet), then a structured error. Never an endless loop.
        if (RETRYABLE.has(code) && attempt === 0 && code !== "timeout") { attempt++; await sleep(1200); continue; }
        if (FALLBACK.has(code) && !switched && step === 0 && !segs.length && modelName(tier === "deep" ? "fast" : "deep") !== name) {
          switched = true; attempt = 0; name = modelName(tier === "deep" ? "fast" : "deep"); log("cloud.fallback", { to: name, code }); continue;
        }
        throw new DoraError(code, e?.message || String(e), { status: e?.customErrorData?.status });
      }
    }
    const { resp, text } = out;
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
        try {
          const d = await api("/hybrid/tool", { method: "POST", signal, body: { conversation_id: start.conversation_id, turn_id: start.turn_id, name: fc.name, args: fc.args || {} } });
          planIds.push(...(d.plan_ids || [])); result = d.result;
        } catch (e) {
          if (e.code === "tool_limit") throw e;
          if (e.code === "auth_expired") throw e;
          result = { error: e.detail || e.code };
        }
      }
      if (JSON.stringify(result ?? null).length > 12000) result = { truncated: JSON.stringify(result).slice(0, 12000) };
      parts.push({ functionResponse: { name: fc.name, response: { result } } });
    }
    contents.push({ role: "user", parts });
  }
  if (stopped) throw new DoraError("tool_limit", "12 model steps", { partial: segs.join("\n\n"), planIds });
  const ms = Math.round(performance.now() - t0);
  log("turn.cloud", { model: name, source, steps: calls, first_text_ms: firstByte, total_ms: ms, plans: planIds.length });
  return { reply: segs.join("\n\n"), planIds, source, model: name, ms };
}

/* ---------------- offline turn (Gemini Nano on this device) ---------------- */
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
- Write "answer" and the draft in the language with code "${lang}".

PROJECT SNAPSHOT
${ctx}
${history ? `\nEARLIER OFFLINE MESSAGES IN THIS CHAT\n${history}\n` : ""}
USER REQUEST
${text}`;
}

async function offlineTurn({ text, conversationId, lang }) {
  const t0 = performance.now();
  const snap = await Snapshots.latest();
  const when = snap ? new Date(snap.taken_at).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" }) : "-";
  const prior = (await OfflineTurns.list(conversationId)).slice(-3).map((x) => `user: ${x.user_text}\ndora: ${x.reply}`).join("\n");
  let out = null, source = "none", failure = null;
  if (H.ai && (await refreshDevice()) === "available") {
    const ctx = snapshotText(snap, text, conversationId, 14000 - Math.min(prior.length, 4000));
    const ctl = new AbortController(); const to = setTimeout(() => ctl.abort(), T.offlineAnswer);
    try {
      const resp = (await deviceModel(lang).generateContent(nanoPrompt({ text, ctx, history: prior.slice(-4000), lang, when }), { signal: ctl.signal })).response;
      source = resp.inferenceSource || "on_device";
      out = JSON.parse(textOf(resp));
      if (typeof out.answer !== "string") throw new Error("parse-failed");
    } catch (e) { failure = classify(e); log("device.error", { code: failure, message: String(e.message || e).slice(0, 200) }); out = null; source = "none"; }
    finally { clearTimeout(to); }
  }
  let reply, draft = null;
  if (out) {
    reply = `${I18n.t("offline.reply_head", { when }, lang)}\n\n${out.answer}`;
    if (out.intent === "build_request") {
      const d = out.draft || {};
      draft = await Drafts.add({ title: (d.title || text).slice(0, 80), summary: d.summary || "", steps: (d.steps || []).slice(0, 6),
                                 request: text, conversation_id: conversationId || null, snapshot_at: snap?.taken_at || null, lang, source });
    }
  } else {
    // No local model: say so honestly, keep the request, and show only facts copied from the snapshot.
    draft = await Drafts.add({ title: text.slice(0, 80), summary: "", steps: [], request: text, conversation_id: conversationId || null,
                               snapshot_at: snap?.taken_at || null, lang, source: "none" });
    const rows = snap ? snapshotMatches(snap, text) : [];
    reply = I18n.t(snap ? "offline.no_model" : "offline.no_snapshot", {}, lang) +
      (rows.length ? `\n\n${I18n.t("offline.reply_head", { when }, lang)}\n` + rows.map((r) => "- " + r).join("\n") : "");
  }
  // The UI renders the saved-draft card itself, so the note is not repeated in the reply text.
  const turn = { id: crypto.randomUUID(), user_text: text, reply, at: new Date().toISOString(), source: source === "on_device" ? "on_device" : "snapshot",
                 draft_id: draft?.id || null };
  await OfflineTurns.add(conversationId, turn);
  askNotifyPermission();
  log("turn.offline", { source, intent: out?.intent || null, failure, ms: Math.round(performance.now() - t0), snapshot: !!snap });
  track("offline_turn", { source, intent: out?.intent || "none" });
  return { offline: true, reply, plan_ids: [], source, draft, snapshot_at: snap?.taken_at || null, conversation_id: conversationId };
}

/* ---------------- rolling summary (hybrid routing) ---------------- */
async function summarize(job, conversationId) {
  if (!job || !H.ai || !isOnline()) return;
  const lines = job.messages.map((m) => `${m.role}: ${m.content}`).join("\n").slice(-12000);
  const prompt = `Update this running summary of a conversation between a user and Dora, a cloud engineering assistant.
Keep facts: goals, chosen accounts and regions, resources, plan numbers and outcomes, preferences and open questions.
Use at most 180 words, in the language of the conversation. Output only the summary.

PREVIOUS SUMMARY
${job.previous || "(none)"}

NEW MESSAGES
${lines}`;
  const t0 = performance.now();
  try {
    const resp = (await hybridModel().generateContent(prompt)).response;
    const text = textOf(resp).trim();
    if (!text) return;
    const src = resp.inferenceSource === "on_device" ? "on_device" : "in_cloud";
    await api("/hybrid/summary", { method: "POST", body: { conversation_id: conversationId, through: job.through, summary: text.slice(0, 4000), inference_source: src } });
    log("summary", { source: src, ms: Math.round(performance.now() - t0) });
  } catch (e) { log("summary.failed", { code: e.code || classify(e) }); }
}
const idle = (f) => (window.requestIdleCallback ? requestIdleCallback(f, { timeout: 5000 }) : setTimeout(f, 1500));

/* ---------------- public: one chat turn ---------------- */
export async function turn({ text, conversationId, attachmentIds = [], onStep, onDelta, signal, lang }) {
  lang = lang || I18n.lang();
  if (H.net === "reconnecting") await tick();
  if (!isOnline()) return offlineTurn({ text, conversationId, lang });
  try { await H.ready; } catch (e) { throw new DoraError("ai_unavailable", e?.detail || e?.message); }
  const start = await api("/hybrid/turn/start", { method: "POST", signal, body: { message: text, conversation_id: conversationId, attachment_ids: attachmentIds, locale: lang } });
  const deep = BUILD_RE.test(text) || attachmentIds.length > 0;
  let r;
  try { r = await cloudTurn(start, { onStep, onDelta, signal, deep }); }
  catch (e) {
    if (!navigator.onLine) { setNet("offline"); throw new DoraError("offline", e.message, { conversationId: start.conversation_id }); }
    throw Object.assign(e instanceof DoraError ? e : new DoraError(classify(e), e?.message), { conversationId: start.conversation_id });
  }
  track("cloud_turn", { plans: r.planIds.length, model: r.model });
  const fin = await api("/hybrid/turn/finish", { method: "POST", body: {
    conversation_id: start.conversation_id, turn_id: start.turn_id, user_text: start.user_text, reply: r.reply || "…", plan_ids: r.planIds,
    attachment_ids: attachmentIds, inference_source: r.source === "on_device" ? "on_device" : "in_cloud", notice: start.notice } });
  if (fin.summarize) idle(() => summarize(fin.summarize, fin.conversation_id));
  return { ...fin, source: r.source, model: r.model };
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
  if (["plan_proposed", "plan_completed", "account_connected"].includes(name)) Snapshots.take(name, { force: true });
}

// Diagnostics page: run one tiny request through a given routing mode and report where it actually ran.
export async function selfTest(kind) {
  await H.ready;
  const t0 = performance.now();
  try {
    let model;
    if (kind === "cloud") model = cloudModel(modelName("fast"));
    else if (kind === "device") {
      if ((await refreshDevice()) !== "available") return { ok: false, code: "device_model_unavailable", state: H.device.state };
      model = H.mods.getGenerativeModel(H.ai, { mode: H.mods.InferenceMode.ONLY_ON_DEVICE });
    } else model = hybridModel();
    const resp = (await model.generateContent("Reply with the single word OK.")).response;
    const r = { ok: true, kind, inferenceSource: resp.inferenceSource || null, text: textOf(resp).slice(0, 40), ms: Math.round(performance.now() - t0) };
    log("selftest", r);
    return r;
  } catch (e) {
    const r = { ok: false, kind, code: classify(e), message: String(e.message || e).slice(0, 300), ms: Math.round(performance.now() - t0) };
    log("selftest", r);
    return r;
  }
}

/* ---------------- connectivity, snapshot loop, reconnect ---------------- */
async function probe() {
  if (!navigator.onLine) return false;
  try {
    const c = new AbortController(); const t = setTimeout(() => c.abort(), T.health);
    const r = await fetch("/health", { cache: "no-store", signal: c.signal }); clearTimeout(t);
    return r.ok;
  } catch { return false; }
}
function setNet(v) {
  if (v === H.net) return;
  const was = H.net; H.net = v; emit();
  log("net", { from: was, to: v });
  track(v === "online" ? "back_online" : v === "offline" ? "went_offline" : "reconnecting");
  if (v === "online" && was !== "online") onReconnect(was);
}
async function tick() {
  const ok = await probe();
  if (ok) { H.fails = 0; setNet("online"); }
  else if (!navigator.onLine) { H.fails = 2; setNet("offline"); }
  else { H.fails++; setNet(H.fails >= 2 ? "offline" : H.net === "offline" ? "offline" : "reconnecting"); }
  clearTimeout(H.timer); H.timer = setTimeout(tick, H.net === "online" ? 15000 : 5000);
  if (isOnline() && localStorage.t) {
    const last = H.snap.created_at ? new Date(H.snap.created_at).getTime() : 0;
    if (!last) Snapshots.take("first");
    else if (Date.now() - last > snapshotMinutes() * 60000) Snapshots.take("interval");
  }
}
async function syncOffline() {
  const out = [];
  for (const k of await OfflineTurns.keys()) {
    const turns = await OfflineTurns.list(k === "new" ? null : k);
    if (!turns.length) { await OfflineTurns.clear(k === "new" ? null : k); continue; }
    try {
      const r = await api("/hybrid/offline/sync", { method: "POST", body: { conversation_id: k === "new" ? null : +k, turns } });
      await OfflineTurns.clear(k === "new" ? null : k);
      // drafts written in a brand-new offline chat now belong to the chat the server just created
      if (k === "new") {
        const ds = await Drafts.list();
        ds.forEach((d) => { if (!d.conversation_id) d.conversation_id = r.conversation_id; });
        await Drafts.save(ds);
      }
      out.push({ from: k, conversation_id: r.conversation_id, saved: r.saved });
    } catch (e) { log("sync.failed", { conversation: k, code: e.code || classify(e) }); }
  }
  if (out.length) log("sync", { chats: out.length, turns: out.reduce((a, x) => a + x.saved, 0) });
  return out;
}
async function onReconnect(was) {
  const before = await Snapshots.latest().catch(() => null);
  const synced = await syncOffline();
  const r = await Snapshots.take("reconnect", { force: true });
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

export async function start(user) {
  if (H.uid === (user && user.id) && H.started) return;
  H.uid = user && user.id; H.started = true;
  Object.assign(H.snap, (await kvGet(key("snapmeta")).catch(() => null)) || {});
  H.snap.available_offline = !!(await kvGet(key("snap:current")).catch(() => null));
  emit();
  refreshDevice();
  tick();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  if (isOnline()) {
    Snapshots.restore();
    if ((await Drafts.list()).length || (await OfflineTurns.keys()).length) onReconnect("boot");
  }
}
export async function signOut() {
  await Snapshots.clear();
  for (const k of ["drafts", "chats", "chatbodies", "aes"]) await kvDel(key(k));
  for (const k of await OfflineTurns.keys()) await OfflineTurns.clear(k === "new" ? null : k);
}

window.addEventListener("online", () => { if (H.net === "offline") setNet("reconnecting"); tick(); });
window.addEventListener("offline", () => { H.fails = 2; setNet("offline"); });
H.ready = loadFirebase().catch((e) => { H.aiError = e.code || String(e.message || e); log("ai.failed", { error: H.aiError }); emit(); throw e; });
H.ready.catch(() => {});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch((e) => console.warn("sw", e));

window.DoraHybrid = { turn, start, onStatus, isOnline, enableOfflineAI, Snapshots, Drafts, OfflineTurns, ChatCache, diffSnapshots,
                      signOut, saveDraft, event, classify, diagnostics, selfTest, pendingReconnect, DoraError };
window.dispatchEvent(new Event("dora:hybrid-ready"));
