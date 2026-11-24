// Dora hybrid AI (#BuildHybridAI 2026)
//
//   ONLINE  -> cloud Gemini through Firebase AI Logic (InferenceMode.ONLY_IN_CLOUD) runs Dora's agent with function
//              calling. Tools execute on Dora's server with the user's permissions; nothing deploys without approval.
//              Every few minutes Dora takes a read-only snapshot of the user's clouds and stores it ENCRYPTED on this
//              device (AES-GCM, non-extractable key). Only the latest snapshot and the one before it are kept.
//   OFFLINE -> Gemini Nano on the device (InferenceMode.ONLY_ON_DEVICE) answers from that snapshot and turns build
//              requests into drafts. Nothing leaves the device.
//   BACK ONLINE -> Dora takes a fresh snapshot, shows what changed while you were away and offers to continue each
//              draft. A continued draft is planned again against the CURRENT cloud and still needs your approval.

const FB = "https://www.gstatic.com/firebasejs/13.4.0";
const DB_NAME = "dora-hybrid";
const H = {
  online: navigator.onLine, cfg: null, ai: null, mods: null, rc: null, analytics: null, uid: null,
  device: { state: "unknown", progress: 0 }, listeners: new Set(), timer: null, lastSnapAt: 0, ready: null,
};
const OFFLINE_SCHEMA = {
  type: "object",
  properties: {
    intent: { type: "string", enum: ["question", "build_request", "other"] },
    answer: { type: "string" },
    draft_title: { type: "string" },
  },
  required: ["intent", "answer"],
};

/* ---------------- small helpers ---------------- */
const emit = () => H.listeners.forEach((f) => { try { f(status()); } catch (e) { console.warn(e); } });
const fmtTime = (iso) => iso ? new Date(iso).toLocaleString([], { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" }) : "never";
function status() {
  return { online: H.online, device: { ...H.device }, snapshotAt: H.lastSnapIso || null, ready: !!H.ai, appCheck: H.appCheck || "off" };
}
async function authed(path, opts = {}) {
  // Same contract as index.html's api(): JSON in/out with the Dora bearer token.
  return window.api(path, opts);
}

/* ---------------- IndexedDB + WebCrypto (encrypted snapshot and drafts) ---------------- */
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
const key = (name) => `u${H.uid || 0}:${name}`;

async function cryptoKey() {
  let k = await kvGet(key("aes"));
  if (!k) {
    k = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    await kvSet(key("aes"), k); // structured-cloned CryptoKey, cannot be exported by scripts
  }
  return k;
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

/* ---------------- snapshots ---------------- */
export const Snapshots = {
  async latest() { return unseal(await kvGet(key("snap:current"))); },
  async previous() { return unseal(await kvGet(key("snap:previous"))); },
  async take() {
    const snap = await authed("/hybrid/snapshot");
    const cur = await kvGet(key("snap:current"));
    if (cur) await kvSet(key("snap:previous"), cur); // the older previous copy is overwritten (deleted)
    await kvSet(key("snap:current"), await seal(snap));
    H.lastSnapAt = Date.now(); H.lastSnapIso = snap.taken_at; emit();
    return snap;
  },
  async clear() { await kvDel(key("snap:current")); await kvDel(key("snap:previous")); },
};

export function diffSnapshots(oldS, newS) {
  const idx = (s) => {
    const m = new Map();
    (s?.accounts || []).forEach((a) => a.resources.forEach((r) => m.set(`${a.account_id}|${r.kind}|${r.id || r.name}`, { ...r, account: a.name })));
    return m;
  };
  const a = idx(oldS), b = idx(newS), added = [], removed = [], changed = [];
  b.forEach((r, k) => { if (!a.has(k)) added.push(r); else if ((a.get(k).status || "") !== (r.status || "")) changed.push({ ...r, was: a.get(k).status }); });
  a.forEach((r, k) => { if (!b.has(k)) removed.push(r); });
  return { added, removed, changed, any: !!(added.length + removed.length + changed.length) };
}

// Pick the rows most relevant to the question so the prompt fits Gemini Nano's context window.
export function snapshotText(snap, question = "", maxRows = 120) {
  if (!snap) return "NO SNAPSHOT: Dora has never been online with a connected cloud account on this device.";
  const words = question.toLowerCase().split(/[^a-z0-9-]+/).filter((w) => w.length > 2);
  const rows = [];
  snap.accounts.forEach((a) => a.resources.forEach((r) => {
    const line = `${a.name} (${a.provider}${a.region ? " " + a.region : ""}) | ${r.kind} | ${r.name}` +
      (r.id ? ` | id ${r.id}` : "") + (r.location ? ` | ${r.location}` : "") + (r.status ? ` | ${r.status}` : "") +
      (r.size ? ` | ${r.size}` : "") + (r.public_ip ? ` | public ip ${r.public_ip}` : "") +
      (r.ports ? ` | ports ${r.ports}` : "") + (r.warning ? ` | WARNING ${r.warning}` : "") + (r.dora ? " | built by Dora" : "");
    const l = line.toLowerCase();
    rows.push({ line, score: words.reduce((s, w) => s + (l.includes(w) ? 1 : 0), 0) });
  }));
  rows.sort((x, y) => y.score - x.score);
  const counts = snap.accounts.map((a) => `${a.name} (${a.provider}): ${a.resources.length} resources${a.errors.length ? `, could not read: ${a.errors.join(", ")}` : ""}`);
  return `Snapshot taken ${snap.taken_at}\nTotals: ${counts.join("; ") || "no connected accounts"}\n` +
    rows.slice(0, maxRows).map((r) => "- " + r.line).join("\n") + (rows.length > maxRows ? `\n(${rows.length - maxRows} more not shown)` : "");
}

/* ---------------- drafts (saved offline, continued online) ---------------- */
export const Drafts = {
  async list() { return (await unseal(await kvGet(key("drafts")))) || []; },
  async save(list) { await kvSet(key("drafts"), await seal(list)); emit(); },
  async add(d) { const l = await this.list(); const x = { id: crypto.randomUUID(), created: new Date().toISOString(), ...d }; l.push(x); await this.save(l); return x; },
  async remove(id) { await this.save((await this.list()).filter((d) => d.id !== id)); },
};

/* ---------------- Firebase AI Logic ---------------- */
async function loadFirebase() {
  try {
    const r = await fetch("/api/hybrid/config", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    H.cfg = await r.json();
    localStorage.dora_hybrid_cfg = JSON.stringify(H.cfg);
  } catch {
    H.cfg = JSON.parse(localStorage.dora_hybrid_cfg || "null");
  }
  if (!H.cfg) throw new Error("Open Dora online once so it can set up offline mode.");
  const [appMod, aiMod, acMod] = await Promise.all([
    import(`${FB}/firebase-app.js`), import(`${FB}/firebase-ai.js`), import(`${FB}/firebase-app-check.js`)]);
  const app = appMod.initializeApp(H.cfg.firebase);
  const k = H.cfg.appcheck || {};
  // A debug token may be supplied only by a developer's localhost browser storage.
  // The server never stores or returns this value, and hosted Dora ignores it.
  const localHost = ["localhost", "127.0.0.1"].includes(location.hostname);
  const localDebugToken = localHost ? localStorage.getItem("dora_appcheck_debug_token") : null;
  // Firebase's web debug-token override still needs a real App Check provider/site key.
  // Never substitute a placeholder key: without a provider, use the Unenforced demo mode.
  if (k.enterprise_key || k.v3_key) {
    if (localDebugToken) self.FIREBASE_APPCHECK_DEBUG_TOKEN = localDebugToken;
    try {
      const provider = k.enterprise_key ? new acMod.ReCaptchaEnterpriseProvider(k.enterprise_key)
        : new acMod.ReCaptchaV3Provider(k.v3_key);
      acMod.initializeAppCheck(app, { provider, isTokenAutoRefreshEnabled: true });
      H.appCheck = k.enterprise_key ? "enterprise" : localDebugToken ? "debug" : "recaptcha-v3";
    } catch (e) { console.warn("App Check", e); }
  } else H.appCheck = "off";
  // Remote Config: change the cloud model or snapshot interval without redeploying.
  try {
    const rcMod = await import(`${FB}/firebase-remote-config.js`);
    H.rc = rcMod.getRemoteConfig(app);
    H.rc.settings.minimumFetchIntervalMillis = 3600000;
    H.rc.defaultConfig = { cloud_model: H.cfg.cloud_model, snapshot_minutes: H.cfg.snapshot_minutes };
    H.rcGet = (n) => rcMod.getValue(H.rc, n);
    if (H.online) rcMod.fetchAndActivate(H.rc).catch(() => {});
  } catch (e) { console.warn("Remote Config", e); }
  try {
    const an = await import(`${FB}/firebase-analytics.js`);
    if (await an.isSupported()) { H.analytics = an.getAnalytics(app); H.logEvent = an.logEvent; }
  } catch { /* analytics is optional */ }
  H.ai = aiMod.getAI(app, { backend: new aiMod.GoogleAIBackend() });
  H.mods = aiMod;
}
const cloudModelName = () => (H.rcGet && H.rcGet("cloud_model").asString()) || H.cfg.cloud_model;
const snapshotMinutes = () => Number((H.rcGet && H.rcGet("snapshot_minutes").asNumber()) || H.cfg.snapshot_minutes || 5);
const track = (name, p) => { try { H.analytics && H.logEvent(H.analytics, name, p); } catch {} };

/* On-device model availability (Chrome Prompt API behind Firebase AI Logic). */
async function deviceAvailability() {
  try {
    if (typeof LanguageModel === "undefined") return "unsupported";
    return await LanguageModel.availability({ expectedInputs: [{ type: "text", languages: ["en"] }], expectedOutputs: [{ type: "text", languages: ["en"] }] });
  } catch { return "unsupported"; }
}
async function refreshDevice() { H.device.state = await deviceAvailability(); emit(); return H.device.state; }

// Must be called from a user gesture (button click). Downloads Gemini Nano in the background.
export async function enableOfflineAI() {
  await H.ready;
  if ((await refreshDevice()) === "unsupported") return "unsupported";
  const m = H.mods.getGenerativeModel(H.ai, { mode: H.mods.InferenceMode.PREFER_ON_DEVICE });
  H.device.state = "downloading"; emit();
  try {
    await m.initializeDeviceModel((p) => { H.device.progress = p; emit(); });
  } finally { await refreshDevice(); }
  track("offline_ai_enabled", { state: H.device.state });
  return H.device.state;
}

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

async function cloudTurn(start, onStep) {
  const { getGenerativeModel, InferenceMode } = H.mods;
  const model = getGenerativeModel(H.ai, {
    mode: InferenceMode.ONLY_IN_CLOUD,
    inCloudParams: { model: cloudModelName(), systemInstruction: start.system, tools: [{ functionDeclarations: H.cfg.tools }] },
  });
  const contents = toContents(start.history);
  contents.push({ role: "user", parts: [{ text: start.turn }] });
  const planIds = []; let reply = "", calls = 0, source = "in_cloud", stopped = true;
  for (let step = 0; step < 12; step++) {
    const resp = (await model.generateContent({ contents })).response;
    source = resp.inferenceSource || source;
    const txt = textOf(resp); if (txt) reply = txt;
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
          const d = await authed("/hybrid/tool", { method: "POST", body: { conversation_id: start.conversation_id, turn_id: start.turn_id, name: fc.name, args: fc.args || {} } });
          planIds.push(...(d.plan_ids || [])); result = d.result;
        } catch (e) { result = { error: String(e.message || e) }; }
      }
      let json = JSON.stringify(result ?? null);
      if (json.length > 12000) result = { truncated: json.slice(0, 12000) };
      parts.push({ functionResponse: { name: fc.name, response: { result } } });
    }
    contents.push({ role: "user", parts });
  }
  if (stopped) reply = (reply ? reply + "\n\n" : "") + "(I stopped after 12 steps. Ask me to continue.)";
  return { reply: reply || "(no response)", planIds, source };
}

const BUILD_RE = /\b(create|build|deploy|launch|make|set ?up|spin up|provision|host|add|delete|remove|destroy|stop|terminate|scale|resize|change|update)\b/i;

async function offlineTurn(text) {
  const snap = await Snapshots.latest();
  const ctx = snapshotText(snap, text);
  const when = snap ? fmtTime(snap.taken_at) : null;
  let out = null, source = "on_device";
  if (H.ai && (await refreshDevice()) === "available") {
    const { getGenerativeModel, InferenceMode } = H.mods;
    const m = getGenerativeModel(H.ai, {
      mode: InferenceMode.ONLY_ON_DEVICE,
      onDeviceParams: { promptOptions: { responseConstraint: OFFLINE_SCHEMA } },
    });
    const prompt = `You are Dora, an AI cloud engineer. The user's device is OFFLINE, so you cannot reach the cloud.
You only know the read-only cloud SNAPSHOT below, taken at ${snap ? snap.taken_at : "never"}. It may be out of date.
Rules: answer only from the snapshot, never invent resources, never claim you created, changed or deleted anything.
If the user asks to create, change, scale or delete anything, set intent "build_request", give a short draft_title
(max 6 words) and in "answer" say it was saved as a draft to continue when back online.
Otherwise set intent "question" (or "other") and answer briefly in plain language.

SNAPSHOT
${ctx}

USER
${text}`;
    try {
      const resp = (await m.generateContent(prompt)).response;
      source = resp.inferenceSource || "on_device";
      out = JSON.parse(textOf(resp));
    } catch (e) { console.warn("Gemini Nano", e); out = null; }
  }
  if (!out) { // no on-device model: still useful, deterministic answer from the snapshot
    source = "none";
    out = BUILD_RE.test(text)
      ? { intent: "build_request", answer: "I saved this as a draft. When you're back online I'll ask whether to continue it.", draft_title: text.slice(0, 48) }
      : { intent: "question", answer: snap ? "Here is what your cloud looked like:\n" + ctx.split("\n").slice(1, 26).join("\n") : "I don't have a snapshot yet. Connect a cloud account while online first." };
  }
  let draft = null;
  if (out.intent === "build_request") {
    draft = await Drafts.add({ title: (out.draft_title || text).slice(0, 80), request: text, snapshot_at: snap?.taken_at || null });
    askNotifyPermission();
  }
  const head = `**You're offline.** ${snap ? `From your last snapshot (${when}):` : ""}`;
  track("offline_turn", { source, intent: out.intent });
  return { offline: true, reply: `${head}\n\n${out.answer}`, plan_ids: [], source, draft, snapshot_at: snap?.taken_at };
}

/* ---------------- public: one chat turn ---------------- */
export async function turn({ text, conversationId, attachmentIds = [], onStep }) {
  try { await H.ready; } catch (e) { if (!H.online) return offlineTurn(text); throw e; }
  if (!H.online) return offlineTurn(text);
  const start = await authed("/hybrid/turn/start", { method: "POST", body: { message: text, conversation_id: conversationId, attachment_ids: attachmentIds } });
  let r;
  try { r = await cloudTurn(start, onStep); }
  catch (e) {
    if (!navigator.onLine) { setOnline(false); return offlineTurn(text); }
    const m = String(e.message || e);
    if (/App Check/i.test(m)) throw new Error("Cloud AI is blocked by Firebase App Check. In Firebase console → App Check → APIs, set Firebase AI Logic to Unenforced, or add a debug token (APPCHECK_DEBUG_TOKEN).");
    throw new Error("AI error: " + m);
  }
  track("cloud_turn", { plans: r.planIds.length });
  const fin = await authed("/hybrid/turn/finish", { method: "POST", body: {
    conversation_id: start.conversation_id, turn_id: start.turn_id, user_text: start.user_text, reply: r.reply, plan_ids: r.planIds,
    attachment_ids: attachmentIds, inference_source: r.source === "on_device" ? "on_device" : "in_cloud", notice: start.notice } });
  return { ...fin, source: r.source };
}

/* ---------------- connectivity, snapshot loop, reconnect ---------------- */
async function probe() {
  if (!navigator.onLine) return false;
  try {
    const c = new AbortController(); const t = setTimeout(() => c.abort(), 4000);
    const r = await fetch("/health", { cache: "no-store", signal: c.signal }); clearTimeout(t);
    return r.ok;
  } catch { return false; }
}
function setOnline(v) {
  if (v === H.online) return;
  const wasOffline = !H.online; H.online = v; emit();
  track(v ? "back_online" : "went_offline");
  if (v && wasOffline) onReconnect();
}
async function tick() {
  setOnline(await probe());
  if (H.online && localStorage.t && Date.now() - H.lastSnapAt > snapshotMinutes() * 60000) {
    try { await Snapshots.take(); } catch (e) { console.warn("snapshot", e); }
  }
}
async function onReconnect() {
  let diff = null;
  try { const before = await Snapshots.latest(); const now = await Snapshots.take(); diff = before ? diffSnapshots(before, now) : null; } catch {}
  const drafts = await Drafts.list();
  if (!drafts.length && !(diff && diff.any)) return;
  if (document.hidden && "Notification" in window && Notification.permission === "granted") {
    new Notification("Dora: you're back online", { body: drafts.length ? `Continue "${drafts[0].title}"?` : "Your cloud changed while you were offline.", icon: "/static/dora-icon.png" });
  }
  window.dispatchEvent(new CustomEvent("dora:reconnect", { detail: { drafts, diff } }));
}
function askNotifyPermission() {
  try { if ("Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch {}
}

export function onStatus(f) { H.listeners.add(f); f(status()); return () => H.listeners.delete(f); }
export function isOnline() { return H.online; }

export async function start(user) {
  H.uid = user && user.id;
  const cur = await Snapshots.latest().catch(() => null);
  H.lastSnapIso = cur?.taken_at || null;
  H.lastSnapAt = cur ? new Date(cur.taken_at).getTime() : 0;
  refreshDevice();
  clearInterval(H.timer); H.timer = setInterval(tick, 15000); tick();
  document.addEventListener("visibilitychange", () => !document.hidden && tick());
  if ((await Drafts.list()).length && H.online) onReconnect();
  emit();
}
export async function signOut() { await Snapshots.clear(); await kvDel(key("drafts")); await kvDel(key("aes")); }

window.addEventListener("online", tick);
window.addEventListener("offline", () => setOnline(false));
H.ready = loadFirebase().catch((e) => { console.warn("Firebase AI Logic failed to load", e); throw e; });
H.ready.catch(() => {});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch((e) => console.warn("sw", e));

window.DoraHybrid = { turn, start, onStatus, isOnline, enableOfflineAI, Snapshots, Drafts, diffSnapshots, signOut };
window.dispatchEvent(new Event("dora:hybrid-ready"));
