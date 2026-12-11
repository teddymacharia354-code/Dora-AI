/* Dora console: account contexts, connected clouds, cloud worlds and organization management. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const API = (document.querySelector('meta[name="dora-api"]')?.content || "").trim().replace(/\/+$/, "");
const LBL = { aws: "AWS", gcp: "Google Cloud", azure: "Azure" };
const STATE = { me: null, contexts: [], active: null, worlds: [], cards: [], notices: [] };
let TOKEN = localStorage.t || "";
const INFRASTRUCTURE_ROUTE = "#/infrastructure";

const ta = document.createElement("a");

function toast(msg, ms = 3800) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hide");
  clearTimeout(toast.h);
  toast.h = setTimeout(() => t.classList.add("hide"), ms);
}

function errText(e) {
  return e && e.message ? e.message : "Something went wrong.";
}

function signInForConsole() {
  sessionStorage.setItem("dora_console_return", location.hash || (location.pathname === "/infrastructure" ? INFRASTRUCTURE_ROUTE : ""));
  location.replace("/#sign-in");
}

async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(API + "/api" + path, {
      ...opts,
      headers: { "Content-Type": "application/json", ...(TOKEN ? { Authorization: "Bearer " + TOKEN } : {}) },
      body: opts.body && JSON.stringify(opts.body),
    });
  } catch (e) {
    throw Object.assign(new Error("Dora cannot reach the server right now. Check your connection and try again."), { network: true });
  }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && TOKEN) {
    localStorage.removeItem("t");
    sessionStorage.dora_auth_notice = "session_expired";
    signInForConsole();
    return new Promise(() => {});
  }
  if (!r.ok) {
    const d = data.detail;
    const msg = typeof d === "string" ? d : (d && (d.message || d.code)) || `Request failed (HTTP ${r.status})`;
    throw Object.assign(new Error(msg), { status: r.status, code: d && d.code, detail: d });
  }
  return data;
}

function fmt(t) {
  return esc(t)
    .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/(https?:\/\/[^\s<)]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/\n/g, "<br>");
}

function initials(n) {
  return String(n || "").trim().split(/[\s@._-]+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase() || "?";
}

function ago(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 60) return "now";
  if (s < 3600) return Math.round(s / 60) + "m ago";
  if (s < 86400) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}

function modal(html, onMount) {
  const root = $("#modalroot");
  const mask = document.createElement("div");
  mask.className = "mask";
  mask.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`;
  root.append(mask);
  mask.addEventListener("click", (e) => { if (e.target === mask) mask.remove(); });
  $$("[data-close]", mask).forEach((b) => (b.onclick = () => mask.remove()));
  if (onMount) onMount(mask, () => mask.remove());
  return mask;
}

function theme() {
  const t = localStorage.dora_theme || "dark";
  document.documentElement.dataset.theme = t;
}
theme();
$("#themeb").onclick = () => {
  localStorage.dora_theme = (localStorage.dora_theme || "dark") === "dark" ? "light" : "dark";
  theme();
};

/* ---------------------------------------------------------------- boot */
async function boot() {
  if (!TOKEN) { signInForConsole(); return; }
  try {
    STATE.me = await api("/me");
  } catch (e) {
    if (e.status === 401) return;
    $("#cxview").innerHTML = `<div class="wrap"><div class="badbox">${esc(errText(e))}</div>
      <button class="btn p" onclick="location.reload()">Try again</button></div>`;
    return;
  }
  $("#av").textContent = initials(STATE.me.name || STATE.me.email);
  $("#whoname").textContent = STATE.me.name || STATE.me.email.split("@")[0];
  $("#whoemail").textContent = STATE.me.email + (STATE.me.email_verified ? "" : " · unverified");
  await refreshContexts();
  refreshWorlds();
  renderNav();
  window.addEventListener("hashchange", route);
  if (!location.hash) history.replaceState(null, "", location.pathname === "/infrastructure" ? INFRASTRUCTURE_ROUTE :
    STATE.me.onboarding_step && STATE.me.onboarding_step !== "ready" ? "#/start" : "#/org");
  await route();
}

async function refreshContexts() {
  const d = await api("/contexts");
  STATE.contexts = d.contexts;
  STATE.active = STATE.contexts.find((c) => c.org_id === d.active.org_id) || d.active;
  STATE.enrollment = d;
  $("#ctxname").textContent = STATE.active ? STATE.active.name : "Personal";
  $("#ctxrole").textContent = (STATE.active ? STATE.active.role : STATE.me.role) + (STATE.active && STATE.active.is_personal ? " · personal" : "");
  $("#ctxdot").className = "dot " + (STATE.me.email_verified ? "ok" : "warn");
}

async function refreshWorlds() {
  try {
    const d = await api("/worlds");
    STATE.worlds = d.worlds || [];
    renderWorldBar();
  } catch { /* non-fatal */ }
}

function renderWorldBar() {
  const bar = $("#worldbar");
  if (!bar) return;
  bar.innerHTML = STATE.worlds.map((w) => {
    const on = location.hash.startsWith("#/world/" + w.provider);
    return `<a class="pill${on ? " on" : ""}" href="#/world/${w.provider}">
      <span class="dot ${w.connected ? "ok" : "warn"}"></span>${esc(LBL[w.provider] || w.provider)}
      <span class="mut">${w.connected ? w.chats + " chats" : "not connected"}</span></a>`;
  }).join("");
}

const PERSONAL_NAV = [
  ["chats", "#/chats", "Cloud chats"],
  ["automation", "#/automation", "Automation"],
  ["infrastructure", INFRASTRUCTURE_ROUTE, "Infrastructure Intelligence"],
  ["clouds", "#/clouds", "Connected clouds"],
  ["integrations", "#/integrations", "Integrations"],
  ["files", "#/files", "Files"],
  ["memory", "#/memory", "Memory"],
  ["account", "#/account", "Account"],
  ["terms", "#/terms", "Terms & Conditions"],
];
const ORG_NAV = [
  ["org", "#/org", "Overview"],
  ["members", "#/members", "Members"],
  ["teams", "#/teams", "Teams"],
  ["workspaces", "#/workspaces", "Workspaces"],
  ["automation", "#/automation", "Automation"],
  ["infrastructure", INFRASTRUCTURE_ROUTE, "Infrastructure Intelligence"],
  ["clouds", "#/clouds", "Connected clouds"],
  ["policies", "#/policies", "Policies"],
  ["billing", "#/billing", "Billing"],
  ["audit", "#/audit", "Audit log"],
  ["org-settings", "#/org-settings", "Settings"],
];

function renderNav() {
  const org = STATE.active && !STATE.active.is_personal;
  const items = org ? ORG_NAV : PERSONAL_NAV;
  const key = (location.hash || "#/org").replace("#/", "").split("/")[0];
  const world = key === "world" ? "chats" : key;
  $("#nav").innerHTML = `
    <div class="navsec">${org ? "Organization" : "Personal"}</div>
    <div class="nav">${items.map(([k, href, label]) => `<a href="${href}" class="${world === k ? "on" : ""}">${esc(label)}</a>`).join("")}</div>
    <div class="navsec">Cloud worlds</div>
    <div class="nav">${["aws", "gcp", "azure"].map((p) => {
      const w = STATE.worlds.find((x) => x.provider === p);
      return `<a href="#/world/${p}"><span class="dot ${w && w.connected ? "ok" : "warn"}"></span>${esc(LBL[p])}
        <span class="count">${w ? w.chats : 0}</span></a>`;
    }).join("")}</div>
    <div class="navsec">Context</div>
    <div class="nav">${STATE.contexts.filter((c) => c.org_id !== (STATE.active && STATE.active.org_id))
      .map((c) => `<a href="#" data-ctx="${c.org_id}"><span class="dot"></span>${esc(c.name)}
        <span class="count">${c.is_personal ? "personal" : c.role}</span></a>`).join("")}
      ${org ? `<a href="#/start"><span class="dot warn"></span>Create organization</a>` : ""}
    </div>`;
  $$("#nav [data-ctx]").forEach((a) => (a.onclick = async (e) => {
    e.preventDefault();
    await enterContext(+a.dataset.ctx);
  }));
}

async function enterContext(orgId) {
  try {
    const d = await api("/contexts/enter", { method: "POST", body: { org_id: orgId } });
    TOKEN = d.token;
    localStorage.t = TOKEN;
    await refreshContexts();
    await refreshWorlds();
    renderNav();
    go("#/org");
    toast("Now working in " + d.context.name);
  } catch (e) { toast(errText(e)); }
}

$("#ctxsw").onclick = () => {
  const rows = STATE.contexts.map((c) => `
    <button class="method${STATE.active && c.org_id === STATE.active.org_id ? " on" : ""}" data-org="${c.org_id}" style="margin:6px 0">
      <b>${esc(c.name)}</b><small>${c.is_personal ? "Personal environment" : "Organization"} · ${esc(c.role)}</small>
    </button>`).join("");
  modal(`<h3>Switch context</h3><p class="mut sm">Chats, cloud connections, files, memory and audit records are
    separate in each context.</p>${rows}
    <div class="row" style="margin-top:12px"><a class="btn" href="#/start" data-close>Create an organization</a>
    <span class="g"></span><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
    $$("[data-org]", m).forEach((b) => (b.onclick = async () => { close(); await enterContext(+b.dataset.org); }));
  });
};
$("#menu").onclick = () => document.body.classList.toggle("sideopen");
$("#signout").onclick = () => { localStorage.removeItem("t"); location.replace("/"); };

function go(h) {
  if (location.hash === h) route();
  else location.hash = h;
}

function setTitle(t) {
  $("#cxtitle").textContent = t;
  document.title = t + " · Dora";
  renderNav();
  renderWorldBar();
}

/* ---------------------------------------------------------------- routing */
const ROUTES = {
  start: pageStart,
  org: pageOverview,
  members: pageMembers,
  teams: pageTeams,
  workspaces: pageWorkspaces,
  clouds: pageClouds,
  policies: pagePolicies,
  billing: pageBilling,
  audit: pageAudit,
  "org-settings": pageOrgSettings,
  account: pageAccount,
  integrations: pageIntegrations,
  files: pageFiles,
  memory: pageMemory,
  terms: pageTerms,
  chats: pageChats,
  world: pageWorld,
  connect: pageConnect,
  automation: (a, b) => window.DoraAutomation.page(a, b),
  infrastructure: () => window.DoraDii.page({ api, esc, view: $("#cxview"), setTitle }),
};

async function route() {
  const hash = location.hash || "#/org";
  const [key, arg] = hash.replace(/^#\//, "").split("/");
  renderNav();
  renderWorldBar();
  const view = $("#cxview");
  if (!STATE.me) return;
  if (STATE.me.deletion_requested && key !== "account") {
    view.innerHTML = `<div class="wrap"><div class="badbox"><b>This account is scheduled for deletion.</b><br>
      Chat, cloud usage and connections are restricted during the deletion period. You can cancel the deletion in
      <a href="#/account">Account</a>.</div></div>`;
    setTitle("Account scheduled for deletion");
    return;
  }
  const fn = ROUTES[key] || pageNotFound;
  // Query strings (e.g. #/connect/aws?resume=1, #/policies?ws=2) are not part of the route arguments.
  const parts = hash.split("?")[0].replace(/^#\//, "").split("/");
  try {
    view.innerHTML = `<div class="wrap"><div class="pstate"><span class="sk"></span>Loading…</div></div>`;
    await fn(parts[1], parts[2]);
  } catch (e) {
    view.innerHTML = `<div class="wrap"><h1>Something went wrong</h1><div class="badbox">${esc(errText(e))}</div>
      <button class="btn p" onclick="route()">Try again</button></div>`;
  }
}

function pageNotFound() {
  setTitle("Not found");
  $("#cxview").innerHTML = `<div class="wrap"><h1>Page not found</h1><p class="lead">That page does not exist.</p>
    <a class="btn p" href="#/org">Go to overview</a></div>`;
}

function loading(label = "Loading…") {
  $("#cxview").innerHTML = `<div class="wrap"><div class="pstate"><span class="sk"></span>${esc(label)}</div></div>`;
}

/* ---------------------------------------------------------------- connected clouds */
function stateTag(state) {
  const map = { connected: ["ok", "Connected"], connecting: ["warn", "Connecting"], pending_verification: ["warn", "Awaiting verification"],
    needs_attention: ["bad", "Needs attention"], error: ["bad", "Connection error"], disconnected: ["", "Disconnected"],
    revoked: ["bad", "Revoked"], not_connected: ["", "Not connected"] };
  const [cls, label] = map[state] || ["", state];
  return `<span class="tag ${cls}">${esc(label)}</span>`;
}

async function pageClouds() {
  setTitle("Connected cloud accounts");
  const d = await api("/connected-clouds");
  STATE.cards = d.cards;
  $("#cxview").innerHTML = `<div class="wrap"><h1>Connected cloud accounts</h1>
    <p class="lead">Each provider has its own connection methods, permissions and chat. A connection is only
      <b>Connected</b> after Dora verifies it against the provider.</p>
    <div class="grid">${d.cards.map((c) => `<div class="card">
      <div class="row"><h3 style="flex:1">${esc(c.label)}</h3>${stateTag(c.status)}</div>
      <p class="mut sm">${esc(c.description)}</p>
      ${c.allowed ? "" : `<div class="warnbox sm">This organization does not allow ${esc(c.label)} connections.</div>`}
      ${c.groups.length ? c.groups.map((g) => `<div class="okbox sm">Organization connection with ${(g.scope.account_results || []).filter((x) => x.ok).length}
        verified account(s). ${g.scope.account_results ? g.scope.account_results.filter((x) => !x.ok).length + " failed." : ""}</div>`).join("") : ""}
      ${c.connections.length ? c.connections.map((a) => `<div class="card tight" style="margin:8px 0">
        <div class="row"><b>${esc(a.name)}</b>${stateTag(a.connection_state)}<span class="g"></span>
          <span class="tag">${esc(a.connection_method)}</span></div>
        <div class="sm mut">${esc(a.provider_account_id || "identifier pending")}${a.region ? " · " + esc(a.region) : ""}</div>
        <div class="sm" style="margin:6px 0">${esc((a.permission_summary || "No permission summary").slice(0, 220))}</div>
        ${a.permission_verification ? `<div class="sm ${a.permission_verification.permissions_verified ? "" : "mut"}">
          ${a.permission_verification.permissions_verified
            ? `<span class="dot ok"></span>Permissions verified (${esc(a.permission_verification.level)})`
            : `<span class="dot warn"></span>Identity verified · permissions not fully verified`}</div>` : ""}
        <div class="row" style="gap:6px;margin-top:6px">
          ${a.connection_state === "connected" ? `<a class="btn sm2 p" href="#/world/${a.provider}">Enter ${esc(LBL[a.provider])} chat</a>` : `<a class="btn sm2 p" href="#/connect/${a.provider}?resume=${a.id}">Finish setup</a>`}
          <button class="btn sm2" data-perm="${a.id}">View permissions</button>
          ${a.connection_state === "connected" ? `<button class="btn sm2" data-disc="${a.id}">Disconnect</button>` : ""}
          ${a.connection_state !== "revoked" ? `<button class="btn sm2 danger" data-rev="${a.id}">Revoke</button>` : `<span class="tag bad">Revoked</span>`}
        </div></div>`).join("") : ""}
      <div class="row" style="margin-top:8px"><a class="btn ${c.connections.length ? "" : "p"}" href="#/connect/${c.provider}">${c.connections.length ? "Add another connection" : "Connect " + esc(c.label)}</a></div>
    </div>`).join("")}</div>
    <div class="card"><h3>How the three operations differ</h3><ul class="sm mut">
      <li><b>Disconnect</b> stops Dora using the connection. The cloud-side role or trust may still exist.</li>
      <li><b>Revoke</b> removes the access mechanism Dora holds and tells you what remains in the cloud account.</li>
      <li><b>Delete account</b> is in Account settings and never deletes cloud resources.</li></ul></div></div>`;
  $$("[data-perm]").forEach((b) => (b.onclick = async () => {
    const r = await api("/connections/" + b.dataset.perm);
    const s = r.permission_summary || {};
    modal(`<h3>${esc(r.connection.name)} permissions</h3><p class="sm">${esc(s.text || r.connection.permission_summary)}</p>
      <div class="row">${(r.connection.permissions || []).map((k) => `<span class="chip">${esc(k)}</span>`).join("")}</div>
      <table class="t" style="margin-top:10px"><tr><td class="mut">Method</td><td>${esc(r.connection.connection_method)}</td></tr>
      <tr><td class="mut">Verified</td><td>${esc(r.connection.verified_at ? new Date(r.connection.verified_at).toLocaleString() : "not verified")}</td></tr>
      ${r.connection.permission_verification ? `<tr><td class="mut">Identity</td><td>${r.connection.permission_verification.identity_verified ? "Verified with the provider" : "Not verified"}</td></tr>
      <tr><td class="mut">Permissions</td><td>${r.connection.permission_verification.permissions_verified
        ? `Verified (${esc(r.connection.permission_verification.level)}, ${r.connection.permission_verification.checked.length} of ${r.connection.permission_verification.selected})`
        : `Not fully verified (${r.connection.permission_verification.checked.length} of ${r.connection.permission_verification.selected} checked)`}</td></tr>
      ${r.connection.permission_verification.reason ? `<tr><td class="mut">Why</td><td>${esc(r.connection.permission_verification.reason)}${r.connection.permission_verification.note ? " — " + esc(r.connection.permission_verification.note) : ""}</td></tr>` : ""}` : ""}
      <tr><td class="mut">Catalog version</td><td>${esc((s.catalog_version) || "—")}</td></tr></table>
      <div class="row" style="margin-top:12px"><button class="btn" data-close>Close</button></div>`);
  }));
  $$("[data-disc]").forEach((b) => (b.onclick = () => modal(`<h3>Disconnect this connection?</h3>
    <p class="sm">Dora stops using it for cloud operations. The role, service principal or trust relationship may still
    exist in your cloud account. You can reconnect later if the configuration is still valid.</p>
    <div class="row"><button class="btn danger" id="dgo">Disconnect</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
    $("#dgo", m).onclick = async () => { try { await api("/connections/" + b.dataset.disc + "/disconnect", { method: "POST" }); close(); toast("Disconnected"); route(); } catch (e) { toast(errText(e)); } };
  })));
  $$("[data-rev]").forEach((b) => (b.onclick = () => modal(`<h3>Revoke this connection?</h3>
    <p class="sm">Revocation is stronger than disconnecting. Dora deletes the access it holds and tells you what still
    needs removing in the cloud account. Cloud-side permissions are not removed by Dora.</p>
    <div class="row"><button class="btn danger" id="rgo">Revoke</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
    $("#rgo", m).onclick = async () => {
      try { const r = await api("/connections/" + b.dataset.rev + "/revoke", { method: "POST" }); close();
        modal(`<h3>Connection revoked</h3><p class="sm">${esc(r.cloud_side)}</p><div class="row"><button class="btn" data-close>Close</button></div>`); route();
      } catch (e) { toast(errText(e)); }
    };
  })));
}

/* ---------------------------------------------------------------- connection wizard */
async function pageConnect(provider) {
  provider = provider || "aws";
  setTitle("Connect " + (LBL[provider] || provider));
  const [cat, clouds] = await Promise.all([api("/catalogs/" + provider), api("/connected-clouds")]);
  const card = clouds.cards.find((c) => c.provider === provider);
  const isOrg = STATE.active && !STATE.active.is_personal;
  let workspaces = [];
  if (isOrg) { try { workspaces = (await api("/orgs/" + STATE.active.org_id + "/workspaces")).items; } catch {} }
  const S = { provider, method: null, keys: new Set(), q: "", name: { aws: "AWS", gcp: "Google Cloud", azure: "Azure" }[provider],
    region: provider === "aws" ? "us-east-1" : "", workspace: "", accept: false, values: {}, connection: null, setup: null, step: 1, summary: null };
  const resume = new URLSearchParams((location.hash.split("?")[1] || "")).get("resume");
  const view = $("#cxview");

  const total = () => cat.categories.reduce((n, c) => n + c.permissions.length, 0);
  const selectedEntries = () => cat.categories.flatMap((c) => c.permissions).filter((p) => S.keys.has(p.key));

  function shell(body) {
    view.innerHTML = `<div class="wrap"><div class="row" style="margin-bottom:6px"><a class="btn sm2" href="#/clouds">← All connections</a>
      <span class="g"></span>${stateTag(card ? card.status : "not_connected")}</div>
      <h1>${esc(cat.label)} connection</h1><p class="lead">${esc(cat.identity)}. Only ${esc(cat.label)} permissions are shown here.</p>
      ${body}</div>`;
  }

  function renderMethods() {
    S.step = 1;
    shell(`<h2 style="margin-top:8px">1. Choose the connection method</h2><div class="methods">
      ${cat.methods.map((m) => `<button class="method ${S.method === m.id ? "on" : ""}" data-m="${m.id}">
        <b>${esc(m.name)}${m.recommended ? ' <span class="tag ac">Recommended</span>' : ""}</b><small>${esc(m.summary)}</small></button>`).join("")}
      </div><div class="row" style="margin-top:12px"><button class="btn p" id="next1" ${S.method ? "" : "disabled"}>Continue</button></div>`);
    $$("[data-m]").forEach((b) => (b.onclick = () => { S.method = b.dataset.m; renderMethods(); }));
    $("#next1").onclick = renderCatalog;
  }

  function renderCatalog() {
    S.step = 2;
    const bundles = cat.bundles.map((b) => `<button class="btn sm2" data-bundle="${b.id}" title="${esc(b.description)}">${esc(b.name)}</button>`).join("");
    shell(`<h2 style="margin-top:8px">2. Select permissions</h2>
      <div class="row" style="margin-bottom:8px"><input class="f" id="pq" placeholder="Search ${esc(cat.label)} permissions" style="flex:1;max-width:340px" value="${esc(S.q)}">
        <span class="sm mut">${total()} available</span><span class="g"></span>${bundles}</div>
      ${cat.categories.map((c) => {
        const items = c.permissions.filter((p) => !S.q || (p.name + " " + p.description).toLowerCase().includes(S.q.toLowerCase()));
        if (!items.length) return "";
        const count = c.permissions.filter((p) => S.keys.has(p.key)).length;
        return `<details class="cat" ${S.q || count ? "open" : ""}><summary><span class="num">${c.number}</span><b>${esc(c.name)}</b>
          ${count ? `<span class="tag ac">${count} selected</span>` : ""}<span class="mut sm">${items.length}</span></summary>
          <div class="body">${items.map((p) => `<label class="perm"><input type="checkbox" data-k="${esc(p.key)}" ${S.keys.has(p.key) ? "checked" : ""}>
            <span style="flex:1"><b>${esc(p.name)}</b><small>${esc(p.description)}</small></span>
            <span class="meta"><span class="tag ${p.risk === "admin" ? "warn" : p.risk === "read" ? "ok" : ""}">${esc(p.risk_label)}</span></span></label>`).join("")}</div></details>`;
      }).join("")}
      <div class="selbar"><span class="sm"><b>${S.keys.size}</b> selected</span>
        <span class="chips">${selectedEntries().slice(0, 6).map((p) => `<span class="chip">${esc(p.name)}</span>`).join("")}</span>
        <span class="g"></span><button class="btn" id="clear">Clear</button><button class="btn p" id="review" ${S.keys.size ? "" : "disabled"}>Review permissions</button></div>`);
    $("#pq").oninput = (e) => { S.q = e.target.value; const pos = e.target.selectionStart; renderCatalog(); const q = $("#pq"); q.focus(); q.setSelectionRange(pos, pos); };
    $$("#cxview [data-k]").forEach((cb) => (cb.onchange = () => { cb.checked ? S.keys.add(cb.dataset.k) : S.keys.delete(cb.dataset.k); renderCatalog(); }));
    $$("[data-bundle]").forEach((b) => (b.onclick = () => { const bundle = cat.bundles.find((x) => x.id === b.dataset.bundle);
      const allOn = bundle.keys.every((k) => S.keys.has(k)); bundle.keys.forEach((k) => allOn ? S.keys.delete(k) : S.keys.add(k)); renderCatalog(); }));
    $("#clear").onclick = () => { S.keys.clear(); renderCatalog(); };
    $("#review").onclick = renderReview;
  }

  async function renderReview() {
    S.step = 3;
    shell(`<div class="pstate"><span class="sk"></span>Preparing the permission summary…</div>`);
    try {
      S.summary = null;
    } catch { S.summary = null; }
    const entries = selectedEntries();
    const elevated = entries.some((p) => p.elevated);
    shell(`<h2 style="margin-top:8px">3. Review and create</h2>
      <div class="card"><h3>Your ${esc(cat.label)} permissions</h3>
        <p class="sm">Dora will be able to perform the operations covered by the ${entries.length} selected permission(s).
        Based on this selection: ${entries.filter((p) => p.risk === "read").length} view-only,
        ${entries.filter((p) => p.risk === "write").length} that can modify resources,
        ${entries.filter((p) => p.risk === "admin").length} administrative.</p>
        <div class="chips">${entries.map((p) => `<span class="chip">${esc(p.name)}</span>`).join("")}</div></div>
      ${elevated ? `<div class="warnbox"><b>Administrator or Full Access selected.</b><br>
        This permission may allow Dora to manage a broad range of resources in your ${esc(cat.label)} account, including
        creating, modifying and deleting infrastructure, depending on the granted policy and other applicable restrictions.<br><br>
        Review the permissions and <a href="#/terms" target="_blank">Terms & Conditions</a> before continuing.
        <label class="row" style="gap:8px;margin-top:8px"><input type="checkbox" id="ack"> I acknowledge and accept the
        Terms & Conditions and understand the permissions I am granting Dora.</label></div>` : ""}
      <div class="card"><h3>Connection details</h3>
        <label class="fl">Connection name</label><input class="f" id="cn" value="${esc(S.name)}" maxlength="100">
        ${provider === "aws" ? `<label class="fl">Default region</label><input class="f" id="cr" value="${esc(S.region)}" placeholder="us-east-1">` : ""}
        ${isOrg && workspaces.length ? `<label class="fl">Workspace (optional)</label><select class="f" id="cw"><option value="">Organization-wide</option>
          ${workspaces.map((w) => `<option value="${w.id}">${esc(w.name)}${w.is_production ? " (production)" : ""}</option>`).join("")}</select>` : ""}
        <label class="fl">Method</label><div class="sm">${esc((cat.methods.find((m) => m.id === S.method) || {}).name || S.method)}</div>
      </div><div class="err sm" id="cerr"></div>
      <div class="row"><button class="btn" id="back">Back</button><button class="btn p" id="create">Create Permissions</button></div>
      <p class="sm mut">Creating permissions prepares the setup. It does not connect anything yet.</p>`);
    $("#back").onclick = renderCatalog;
    $("#create").onclick = async () => {
      const btn = $("#create"); btn.disabled = true; btn.innerHTML = '<span class="sk"></span>Creating';
      try {
        const body = { provider, method: S.method, name: $("#cn").value, permissions: [...S.keys],
          region: ($("#cr") || {}).value || "", workspace_id: ($("#cw") || {}).value ? +$("#cw").value : null,
          accept_terms: $("#ack") ? $("#ack").checked : false };
        const r = await api("/connections", { method: "POST", body });
        S.connection = r.connection; S.setup = r.setup;
        renderSetup();
        refreshWorlds();
      } catch (e) { $("#cerr").textContent = errText(e); btn.disabled = false; btn.textContent = "Create Permissions"; }
    };
  }

  function renderSetup() {
    S.step = 4;
    const st = S.setup || {};
    const fields = (st.fields || []).map((f) => `<label class="fl">${esc(f.label)}</label>
      ${f.type === "secret" ? `<textarea class="f" rows="3" data-v="${f.name}" placeholder="${esc(f.hint || "")}"></textarea>` :
        `<input class="f" data-v="${f.name}" placeholder="${esc(f.hint || "")}" value="${f.name === "role_arn" || f.name === "region" ? "" : ""}">`}
      ${f.hint && f.type !== "secret" ? `<div class="sm mut">${esc(f.hint)}</div>` : ""}`).join("");
    const values = { ...S.values };
    if (provider === "aws" && S.connection) values.external_id = st.external_id;
    shell(`<h2 style="margin-top:8px">4. ${S.connection.connection_state === "connected" ? "Connected" : "Complete setup, then verify"}</h2>
      ${st.warnings && st.warnings.length ? st.warnings.map((w) => `<div class="warnbox">${esc(w)}</div>`).join("") : ""}
      <div class="card"><h3>In your ${esc(cat.label)} account</h3><ol class="steps">${(st.steps || []).map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
        ${st.template ? `<div class="row" style="margin-top:8px"><b class="sm">Setup template (${esc(st.template_format)})</b><span class="g"></span>
          <button class="btn sm2" id="copy">Copy</button><button class="btn sm2" id="dltpl">Download</button></div><pre id="tpl">${esc(st.template)}</pre>` : ""}
        ${(st.commands || []).length ? `<b class="sm">Commands</b><pre id="cmds">${esc(st.commands.join("\n"))}</pre>` : ""}
        ${st.console_url ? `<a class="btn sm2" href="${esc(st.console_url)}" target="_blank" rel="noopener">Open ${esc(cat.label)} console</a>` : ""}
      </div>
      <div class="card"><h3>Verify the connection</h3>
        <p class="mut sm">Dora checks the identity, scope and intended access against the provider. Nothing shows as
        Connected until this succeeds. Verification never stores a token you paste here.</p>${fields}
        <div class="row" style="margin-top:10px"><button class="btn p" id="verify">Verify connection</button>
          <a class="btn" href="#/clouds">Finish later</a></div><div class="sm err" id="verr"></div></div>`);
    const copy = $("#copy");
    if (copy) copy.onclick = async () => { await navigator.clipboard.writeText(st.template || (st.commands || []).join("\n")); toast("Copied"); };
    const dltpl = $("#dltpl");
    if (dltpl) dltpl.onclick = async () => {
      // A plain link cannot carry the bearer token, so the file is fetched with the session and saved as a blob.
      try {
        const r = await fetch(API + "/api/connections/" + S.connection.id + "/template",
          { headers: TOKEN ? { Authorization: "Bearer " + TOKEN } : {} });
        if (!r.ok) throw new Error("The template could not be downloaded.");
        const text = await r.text();
        const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = "dora-connection-" + S.connection.id + "." + (st.template_format === "json" ? "json" : "yaml");
        document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (e) { toast(errText(e)); }
    };
    $("#verify").onclick = async () => {
      const btn = $("#verify"); btn.disabled = true; btn.innerHTML = '<span class="sk"></span>Verifying';
      const body = { values: {} };
      $$("[data-v]").forEach((el) => { if (el.value.trim()) body.values[el.dataset.v] = el.value.trim(); });
      body.values = { ...values, ...body.values };
      try {
        const r = await api("/connections/" + S.connection.id + "/verify", { method: "POST", body });
        S.connection = r.connection; S.setup = r.setup;
        const pv = r.connection && r.connection.permission_verification;
        toast("Verified — " + (LBL[provider] || provider) + " connected" +
          (pv && !pv.permissions_verified ? " · permissions not fully verified" : ""), 6000);
        await refreshWorlds();
        go("#/clouds");
      } catch (e) { $("#verr").textContent = errText(e); btn.disabled = false; btn.textContent = "Verify connection"; }
    };
  }

  if (resume) {
    const r = await api("/connections/" + resume);
    S.connection = r.connection; S.setup = r.setup; S.method = r.connection.connection_method;
    S.keys = new Set(r.connection.permissions || []);
    if (r.connection.connection_state === "connected") { toast("This connection is already connected"); go("#/clouds"); return; }
    renderSetup();
    return;
  }
  renderMethods();
}

/* ---------------------------------------------------------------- organization pages */
function orgId() { return STATE.active ? STATE.active.org_id : STATE.me.org_id; }
function isOrg() { return STATE.active && !STATE.active.is_personal; }

async function pageOverview() {
  setTitle(isOrg() ? "Organization overview" : "Personal overview");
  const [o, inv] = await Promise.all([api("/orgs/" + orgId() + "/overview"), api("/invitations").catch(() => ({ items: [] }))]);
  const c = o.counts, e = o.empty;
  $("#cxview").innerHTML = `<div class="wrap"><h1>${esc(o.org.name)}</h1>
    <p class="lead">${isOrg() ? "Organization" : "Personal environment"} · your role: ${esc(o.role)}${o.org.slug ? " · " + esc(o.org.slug) : ""}</p>
    ${inv.items.length ? `<div class="okbox"><b>You have an invitation.</b> ${inv.items.map((i) => `${esc(i.org.name)} as ${esc(i.role)}`).join(", ")}
      <span class="sm mut">(Open the invitation link in your email to accept.)</span></div>` : ""}
    ${STATE.me.email_verified ? "" : `<div class="warnbox"><b>Verify your email</b> to connect clouds, approve changes and join organizations.
      <a href="#/start">Resend the verification email</a>.</div>`}
    <div class="grid">
      <div class="stat"><b>${c.members}</b><span>members</span></div>
      <div class="stat"><b>${c.pending_invitations}</b><span>pending invitations</span></div>
      <div class="stat"><b>${c.teams}</b><span>teams</span></div>
      <div class="stat"><b>${c.workspaces}</b><span>workspaces</span></div>
      <div class="stat"><b>${c.connections}</b><span>cloud connections</span></div>
      <div class="stat"><b>${c.pending_approvals}</b><span>pending approvals</span></div>
    </div>
    <div class="card"><h3>What to do next</h3>
      <ul class="sm" style="line-height:1.9">
        ${e.connections ? '<li>Connect a cloud account in <a href="#/clouds">Connected clouds</a>. You can chat without one.</li>' : ""}
        ${isOrg() && e.members ? '<li>Invite your team in <a href="#/members">Members</a>.</li>' : ""}
        ${isOrg() && e.workspaces ? '<li>Create a workspace (production, staging, development) in <a href="#/workspaces">Workspaces</a>.</li>' : ""}
        ${isOrg() && e.teams ? '<li>Group people into teams in <a href="#/teams">Teams</a>.</li>' : ""}
        ${isOrg() ? '<li>Review the organization <a href="#/policies">Policies</a> that limit what members may do.</li>' : ""}
        <li>Start a cloud chat: <a href="#/world/aws">AWS</a>, <a href="#/world/gcp">Google Cloud</a>, <a href="#/world/azure">Azure</a>.</li>
      </ul></div>
    <div class="card"><h3>Recent activity</h3>${o.recent_activity.length ? `<table class="t">${o.recent_activity.map((a) => `<tr><td>${esc(a.event)}</td><td class="mut">${ago(a.ts)}</td></tr>`).join("")}</table>` :
      `<div class="empty3"><b>No activity yet</b>Actions like invitations, connections and approvals appear here.</div>`}
      ${isOrg() ? '<a class="btn sm2" href="#/audit">Open the audit log</a>' : ""}</div>
    <div class="card tight"><b class="sm">Billing</b><div class="sm mut">${esc(o.billing_status)}</div></div></div>`;
}

async function pageMembers() {
  setTitle("Members");
  const [d, org] = await Promise.all([api("/orgs/" + orgId() + "/members"), api("/orgs/" + orgId())]);
  const canManage = d.can_manage;
  const canTransfer = !org.is_personal && org.owner_user_id === STATE.me.id;
  $("#cxview").innerHTML = `<div class="wrap"><h1>Members</h1><p class="lead">Manage organization membership and access.</p>
    ${canManage ? `<div class="card tight"><h3>Invite a member</h3><div class="row"><input class="f" id="ie" placeholder="name@company.com" style="flex:2">
      <select class="f" id="ir" style="flex:1"><option value="developer">Developer</option><option value="admin">Admin</option><option value="viewer">Viewer</option></select>
      <button class="btn p" id="inv">Send invitation</button></div><div class="sm mut" id="imsg"></div></div>` : ""}
    <h2>Active members</h2><table class="t"><thead><tr><th>Member</th><th>Role</th><th>Joined</th><th></th></tr></thead><tbody>
      ${d.members.map((m) => `<tr><td><b>${esc(m.name || m.email.split("@")[0])}</b><div class="sm mut">${esc(m.email)}</div></td>
        <td>${canManage && !m.is_owner && m.user_id !== STATE.me.id ? `<select class="f" data-role="${m.user_id}" style="height:32px">
            ${["admin", "developer", "viewer"].map((r) => `<option value="${r}" ${m.role === r ? "selected" : ""}>${r}</option>`).join("")}</select>` : `<span class="tag ${m.is_owner ? "ac" : ""}">${esc(m.role)}</span>`}</td>
        <td class="mut">${ago(m.joined)}</td><td>${canManage && !m.is_owner && m.user_id !== STATE.me.id ? `<button class="btn sm2" data-perms="${m.user_id}">Permissions</button>
        <button class="btn sm2 danger" data-rm="${m.user_id}">Remove</button>` : ""}
        ${canTransfer && m.role === "admin" && m.email_verified ? `<button class="btn sm2" data-owner="${m.user_id}">Transfer ownership</button>` : ""}</td></tr>`).join("")}</tbody></table>
    <section id="member-permissions" class="card hide" aria-live="polite"></section>
    ${canManage ? `<h2>Pending invitations</h2>${d.pending.length ? `<table class="t"><thead><tr><th>Email</th><th>Role</th><th>Expires</th><th></th></tr></thead><tbody>
      ${d.pending.map((i) => `<tr><td>${esc(i.email)}</td><td>${esc(i.role)}</td><td class="mut">${esc(i.expires ? new Date(i.expires).toLocaleDateString() : "")}</td>
        <td><button class="btn sm2" data-resend="${i.id}">Resend</button> <button class="btn sm2 danger" data-rev="${i.id}">Revoke</button></td></tr>`).join("")}</tbody></table>` :
      `<div class="empty3"><b>No pending invitations</b>Invite someone above.</div>`}` : ""}
    ${org.role !== "owner" ? `<div style="margin-top:18px"><button class="btn danger" id="leave">Leave organization</button></div>` : ""}</div>`;
  const inv = $("#inv");
  $$("[data-perms]").forEach((b) => (b.onclick = async () => {
    const panel = $("#member-permissions");
    panel.classList.remove("hide");
    panel.textContent = "Loading permissions…";
    try {
      const r = await api(`/orgs/${org.id}/effective?user_id=${b.dataset.perms}`);
      const member = d.members.find((m) => m.user_id === Number(b.dataset.perms));
      panel.innerHTML = `<h2>${esc(member.name || member.email)}</h2><p>Organization permissions · ${esc(r.role)}</p>
        <ul>${r.permissions.map((permission) => `<li>${esc(permission.replaceAll("_", " "))}</li>`).join("")}</ul>`;
    } catch (e) { panel.textContent = errText(e); }
  }));
  $$("[data-owner]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Transfer ownership to this administrator? You will become an administrator.")) return;
    b.disabled = true;
    try {
      await api(`/orgs/${org.id}/ownership`, { method: "POST", body: { user_id: Number(b.dataset.owner) } });
      location.reload();
    } catch (e) { toast(errText(e)); b.disabled = false; }
  }));
  if (inv) inv.onclick = async () => {
    try {
      const r = await api("/orgs/" + orgId() + "/invitations", { method: "POST", body: { email: $("#ie").value, role: $("#ir").value } });
      $("#imsg").innerHTML = r.dev_link ? `Development link: <a href="${esc(r.dev_link)}">accept invitation</a>` :
        (r.email_sent ? "Invitation sent." : "Invitation created, but email is not configured on this server.");
      toast("Invitation created");
    } catch (e) { $("#imsg").textContent = errText(e); }
  };
  $$("[data-role]").forEach((s) => (s.onchange = async () => {
    try { await api(`/orgs/${orgId()}/members/${s.dataset.role}`, { method: "PATCH", body: { role: s.value } }); toast("Role updated"); }
    catch (e) { toast(errText(e)); route(); }
  }));
  $$("[data-rm]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Remove this member from the organization?")) return;
    try { await api(`/orgs/${orgId()}/members/${b.dataset.rm}`, { method: "DELETE" }); toast("Member removed"); route(); }
    catch (e) { toast(errText(e)); }
  }));
  $$("[data-resend]").forEach((b) => (b.onclick = async () => {
    try { const r = await api(`/orgs/${orgId()}/invitations/${b.dataset.resend}/resend`, { method: "POST" });
      toast(r.dev_link ? "Development invitation link created" : (r.email_sent ? "Invitation resent" : "Email is not configured on this server")); }
    catch (e) { toast(errText(e)); }
  }));
  $$("[data-rev]").forEach((b) => (b.onclick = async () => {
    try { await api(`/orgs/${orgId()}/invitations/${b.dataset.rev}/revoke`, { method: "POST" }); toast("Invitation revoked"); route(); }
    catch (e) { toast(errText(e)); }
  }));
  const lv = $("#leave");
  if (lv) lv.onclick = async () => {
    if (!confirm("Leave this organization?")) return;
    try { const r = await api(`/orgs/${orgId()}/leave`, { method: "POST" }); TOKEN = r.token; localStorage.t = TOKEN; toast("You left the organization"); location.reload(); }
    catch (e) { toast(errText(e)); }
  };
}

async function pageTeams() {
  setTitle("Teams");
  const [d, m] = await Promise.all([api("/orgs/" + orgId() + "/teams"), api("/orgs/" + orgId() + "/members")]);
  const canManage = d.can_manage;
  $("#cxview").innerHTML = `<div class="wrap"><h1>Teams</h1><p class="lead">Teams group members so access is easier to manage.</p>
    ${canManage ? `<div class="card tight"><div class="row"><input class="f" id="tn" placeholder="Team name (e.g. Infrastructure)" style="flex:1">
      <input class="f" id="td" placeholder="Description (optional)" style="flex:2"><button class="btn p" id="tadd">Create team</button></div><div class="sm mut" id="tmsg"></div></div>` : ""}
    ${d.items.length ? d.items.map((t) => `<div class="card"><div class="row"><h3 style="flex:1">${esc(t.name)}</h3>
      ${canManage ? `<button class="btn sm2 danger" data-dt="${t.id}">Delete</button>` : ""}</div>
      <div class="sm mut">${esc(t.description || "No description")}</div>
      ${canManage ? `<details><summary>Edit team</summary><form data-team-edit="${t.id}">
        <label>Name <input class="f" name="name" value="${esc(t.name)}" maxlength="80" required></label>
        <label>Description <input class="f" name="description" value="${esc(t.description || "")}" maxlength="300"></label>
        <button class="btn sm2">Save team</button><p role="status"></p></form></details>` : ""}
      <div class="chips" style="margin:8px 0">${t.members.length ? t.members.map((x) => `<span class="chip">${esc(x.name || x.email)}
        ${canManage ? `<button type="button" class="btn sm2" data-tm="${t.id}:${x.user_id}" aria-label="Remove ${esc(x.name || x.email)}">×</button>` : ""}</span>`).join("") : '<span class="sm mut">No members yet.</span>'}</div>
      ${canManage ? `<div class="row"><select class="f" data-add="${t.id}" style="max-width:260px"><option value="">Add a member…</option>
        ${m.members.filter((x) => !t.members.some((y) => y.user_id === x.user_id)).map((x) => `<option value="${x.user_id}">${esc(x.name || x.email)}</option>`).join("")}</select></div>` : ""}</div>`).join("") :
      `<div class="empty3"><b>No teams yet</b>Create Infrastructure, Backend, Frontend or DevOps groups.</div>`}</div>`;
  const add = $("#tadd");
  $$("[data-team-edit]").forEach((form) => (form.onsubmit = async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    try { await api(`/orgs/${orgId()}/teams/${form.dataset.teamEdit}`, {method:"PATCH", body}); route(); }
    catch (e) { form.querySelector("[role=status]").textContent = errText(e); }
  }));
  if (add) add.onclick = async () => {
    try { await api("/orgs/" + orgId() + "/teams", { method: "POST", body: { name: $("#tn").value, description: $("#td").value } }); toast("Team created"); route(); }
    catch (e) { $("#tmsg").textContent = errText(e); }
  };
  $$("[data-add]").forEach((s) => (s.onchange = async () => {
    if (!s.value) return;
    try { await api(`/orgs/${orgId()}/teams/${s.dataset.add}/members`, { method: "POST", body: { user_id: +s.value } }); toast("Member added"); route(); }
    catch (e) { toast(errText(e)); }
  }));
  $$("[data-tm]").forEach((a) => (a.onclick = async (e) => { e.preventDefault(); const [tid, uid] = a.dataset.tm.split(":");
    try { await api(`/orgs/${orgId()}/teams/${tid}/members/${uid}`, { method: "DELETE" }); toast("Member removed"); route(); } catch (er) { toast(errText(er)); } }));
  $$("[data-dt]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Delete this team?")) return;
    try { await api(`/orgs/${orgId()}/teams/${b.dataset.dt}`, { method: "DELETE" }); toast("Team deleted"); route(); } catch (e) { toast(errText(e)); }
  }));
}

async function pageWorkspaces() {
  setTitle("Workspaces");
  const [d, m] = await Promise.all([api("/orgs/" + orgId() + "/workspaces"), api("/orgs/" + orgId() + "/members")]);
  const canManage = ["owner", "admin"].includes(m.role);
  $("#cxview").innerHTML = `<div class="wrap"><h1>Workspaces</h1><p class="lead">A workspace is a distinct environment with its own
    members, chats, connections and approvals. Access is enforced by the backend.</p>
    ${canManage ? `<div class="card tight"><h3>Create a workspace</h3><div class="row">
      <input class="f" id="wn" placeholder="Workspace name (e.g. Production)" style="flex:1">
      <input class="f" id="wd" placeholder="Description (optional)" style="flex:1">
      <label class="switch"><input type="checkbox" id="wp"> Production</label>
      <button class="btn p" id="wadd">Create</button></div><div class="sm mut" id="wmsg"></div></div>` : ""}
    ${d.items.length ? `<div class="grid">${d.items.map((w) => `<div class="card"><div class="row"><h3 style="flex:1">${esc(w.name)}</h3>
      ${w.is_production ? '<span class="tag warn">production</span>' : ''}</div>
      <div class="sm mut">${esc(w.description || "No description")}</div>
      <div class="sm mut" style="margin:6px 0">${w.chats} chat(s) · ${w.connections} connection(s)</div>
      <div class="chips">${w.members.length ? w.members.map((x) => `<span class="chip">${esc(x.name || x.email)} · ${esc(x.role)}</span>`).join("") : '<span class="sm mut">Open to the organization</span>'}</div>
      <div class="row" style="margin-top:8px">${canManage ? `<select class="f" data-wadd="${w.id}" style="max-width:240px"><option value="">Add a member…</option>
        ${m.members.filter((x) => !w.members.some((y) => y.user_id === x.user_id)).map((x) => `<option value="${x.user_id}">${esc(x.name || x.email)}</option>`).join("")}</select>
        ${w.is_production ? "" : `<button class="btn sm2 danger" data-wdel="${w.id}">Delete</button>`}` : ""}
        <a class="btn sm2" href="#/clouds">Connections</a></div></div>`).join("")}</div>` :
      `<div class="empty3"><b>No workspaces yet</b>Create Production, Staging and Development environments.</div>`}</div>`;
  const add = $("#wadd");
  if (add) add.onclick = async () => {
    try { await api("/orgs/" + orgId() + "/workspaces", { method: "POST", body: { name: $("#wn").value, description: $("#wd").value, is_production: $("#wp").checked } }); toast("Workspace created"); route(); }
    catch (e) { $("#wmsg").textContent = errText(e); }
  };
  $$("[data-wadd]").forEach((s) => (s.onchange = async () => {
    if (!s.value) return;
    try { await api(`/orgs/${orgId()}/workspaces/${s.dataset.wadd}/members`, { method: "POST", body: { user_id: +s.value } }); toast("Member added"); route(); }
    catch (e) { toast(errText(e)); }
  }));
  $$("[data-wdel]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Delete this workspace?")) return;
    try { await api(`/orgs/${orgId()}/workspaces/${b.dataset.wdel}`, { method: "DELETE" }); toast("Workspace deleted"); route(); } catch (e) { toast(errText(e)); }
  }));
}

async function pagePolicies() {
  setTitle("Policies");
  const org = orgId();
  let workspaces = [];
  try { workspaces = (await api("/orgs/" + org + "/workspaces")).items; } catch {}
  const wsParam = new URLSearchParams((location.hash.split("?")[1] || "")).get("ws") || "";
  const [d, eff] = await Promise.all([api(`/orgs/${org}/policies${wsParam ? "?workspace_id=" + wsParam : ""}`), api(`/orgs/${org}/effective${wsParam ? "?workspace_id=" + wsParam : ""}`)]);
  const control = (k, v, meta) => {
    if (meta.type === "boolean") return `<label class="switch" style="display:flex;margin-top:6px"><input type="checkbox" data-p="${k}" ${v ? "checked" : ""}> ${esc(meta.label)}</label>
      <div class="sm mut">${esc(meta.hint)}</div>`;
    if (meta.type.startsWith("choice:")) return `<label class="fl">${esc(meta.label)}</label><select class="f" data-p="${k}">
      ${meta.type.split(":")[1].split(",").map((o) => `<option value="${o}" ${v === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select><div class="sm mut">${esc(meta.hint)}</div>`;
    if (meta.type.startsWith("list:")) return `<label class="fl">${esc(meta.label)}</label><div class="row" style="margin:6px 0">
      ${meta.type.split(":")[1].split(",").map((o) => `<label class="pill"><input type="checkbox" data-pl="${k}" value="${o}" ${(v || []).includes(o) ? "checked" : ""}> ${esc(o)}</label>`).join("")}</div>`;
    if (meta.type === "number") return `<label class="fl">${esc(meta.label)}</label><input class="f" type="number" min="0" step="1" data-p="${k}" data-t="number" value="${Number(v) || 0}">
      <div class="sm mut">${esc(meta.hint)}</div>`;
    if (meta.type === "csv") return `<label class="fl">${esc(meta.label)}</label><input class="f" data-p="${k}" data-t="csv" value="${esc((v || []).join(", "))}" placeholder="s3:*, ec2:Describe*">
      <div class="sm mut">${esc(meta.hint)}</div>`;
    if (meta.type === "json") return `<label class="fl">${esc(meta.label)}</label><textarea class="f" rows="4" data-p="${k}" data-t="json">${esc(JSON.stringify(v || {}, null, 1))}</textarea>
      <div class="sm mut">${esc(meta.hint)}</div>`;
    return "";
  };
  $("#cxview").innerHTML = `<div class="wrap"><h1>Policies</h1><p class="lead">Organization policies decide what members may do inside
    Dora. They are separate from the cloud permission catalog, which decides what Dora may do in the cloud.</p>
    <div class="card tight"><label class="fl">Scope</label><select class="f" id="scope"><option value="">Organization baseline</option>
      ${workspaces.map((w) => `<option value="${w.id}" ${String(w.id) === wsParam ? "selected" : ""}>${esc(w.name)}${w.is_production ? " (production)" : ""}</option>`).join("")}</select>
      <div class="sm mut">Lower levels can only narrow these controls, never bypass them.</div></div>
    <div class="card">${Object.entries(d.labels).map(([k, meta]) => `<div style="margin-bottom:14px">${control(k, d.values[k], meta)}
      ${d.overridden[k] !== undefined ? '<span class="tag ac">overridden here</span>' : ''}</div>`).join("")}
      <div class="sm err" id="pmsg"></div></div>
    <div class="card"><h3>Effective permissions in this scope</h3>
      <p class="sm mut">Your role: ${esc(eff.role)}. Calculated from role, workspace membership and policies.</p>
      <div class="chips">${eff.permissions.map((p) => `<span class="chip">${esc(p)}</span>`).join("")}</div></div></div>`;
  $("#scope").onchange = (e) => { location.hash = "#/policies" + (e.target.value ? "?ws=" + e.target.value : ""); };
  const save = async (key, value) => {
    try { await api("/orgs/" + org + "/policies", { method: "PUT", body: { key, value, workspace_id: wsParam ? +wsParam : null } }); toast("Policy saved"); route(); }
    catch (e) { $("#pmsg").textContent = errText(e); }
  };
  $$("[data-p]").forEach((el) => (el.onchange = () => {
    const t = el.dataset.t || (el.type === "checkbox" ? "bool" : "text");
    let value;
    if (t === "number") value = Number(el.value);
    else if (t === "csv") value = el.value.split(",").map((x) => x.trim()).filter(Boolean);
    else if (t === "json") { try { value = JSON.parse(el.value); } catch { $("#pmsg").textContent = "That is not valid JSON."; return; } }
    else value = el.type === "checkbox" ? el.checked : el.value;
    save(el.dataset.p, value);
  }));
  $$("[data-pl]").forEach((el) => (el.onchange = () => {
    const key = el.dataset.pl;
    const vals = $$(`[data-pl="${key}"]`).filter((x) => x.checked).map((x) => x.value);
    save(key, vals);
  }));
}

async function pageBilling() {
  setTitle("Billing");
  const d = await api("/orgs/" + orgId() + "/billing");
  $("#cxview").innerHTML = `<div class="wrap"><h1>Billing</h1><p class="lead">Dora billing is separate from your cloud provider bills.</p>
    <div class="card"><div class="row"><h3 style="flex:1">${esc(d.plan)}</h3><span class="tag ${d.configured ? "ok" : "warn"}">${esc(d.status)}</span></div>
      <p class="sm">${esc(d.note)}</p>
      <div class="grid" style="margin-top:10px">${Object.entries(d.usage).map(([k, v]) => `<div class="stat"><b>${v}</b><span>${esc(k)}</span></div>`).join("")}</div></div>
    <div class="card"><h3>Payment methods</h3><div class="empty3"><b>No payment method</b>This deployment has no billing integration, so none can be shown.</div></div>
    <div class="card"><h3>Invoices</h3><div class="empty3"><b>No invoices</b>Invoices appear only when a real billing integration exists.</div></div></div>`;
}

async function pageAudit() {
  setTitle("Audit log");
  const q = new URLSearchParams((location.hash.split("?")[1] || "")).get("event") || "";
  const d = await api(`/orgs/${orgId()}/audit?limit=200${q ? "&event=" + encodeURIComponent(q) : ""}`);
  $("#cxview").innerHTML = `<div class="wrap"><h1>Audit log</h1><p class="lead">Requests, proposals, approvals and executions are
    recorded as different events. ${d.full_detail ? "" : "Technical details are hidden for your role."}</p>
    <div class="card tight"><input class="f" id="aq" placeholder="Filter by event (e.g. plan., cloud., member.)" value="${esc(q)}"></div>
    ${d.items.length ? `<table class="t"><thead><tr><th>Event</th><th>Actor</th><th>Outcome</th><th>When</th><th>Detail</th></tr></thead><tbody>
      ${d.items.map((a) => `<tr><td><b>${esc(a.event)}</b></td><td>${esc(a.actor)}</td><td>${esc(a.outcome)}</td><td class="mut">${esc(new Date(a.ts).toLocaleString())}</td>
        <td class="sm mut" style="max-width:360px;word-break:break-word">${esc(Object.entries(a.detail || {}).map(([k, v]) => k + ": " + JSON.stringify(v)).join(" · ")).slice(0, 240)}</td></tr>`).join("")}</tbody></table>` :
      `<div class="empty3"><b>No audit activity</b>Actions taken in this organization will appear here.</div>`}</div>`;
  $("#aq").onkeydown = (e) => { if (e.key === "Enter") location.hash = "#/audit" + (e.target.value ? "?event=" + encodeURIComponent(e.target.value) : ""); };
}

async function pageOrgSettings() {
  setTitle("Organization settings");
  const d = await api("/orgs/" + orgId());
  const can = ["owner", "admin"].includes(d.role);
  $("#cxview").innerHTML = `<div class="wrap"><h1>${esc(d.name)}</h1><p class="lead">Organization settings are separate from your personal account.</p>
    <div class="card"><h3>Profile</h3>
      <label class="fl">Name</label><input class="f" id="oname" value="${esc(d.name)}" ${can ? "" : "disabled"}>
      <label class="fl">Slug</label><input class="f" value="${esc(d.slug || "—")}" disabled>
      <label class="fl">Description</label><textarea class="f" id="odesc" rows="2" ${can ? "" : "disabled"}>${esc(d.description)}</textarea>
      <div class="row" style="margin-top:8px">${can ? '<button class="btn p" id="osave">Save</button>' : '<span class="sm mut">Your role can view but not edit these settings.</span>'}</div>
      <div class="sm err" id="omsg"></div></div>
    <div class="card"><h3>Ownership and lifecycle</h3><table class="t"><tr><td class="mut">Owner</td><td>${esc(d.owner || "—")}</td></tr>
      <tr><td class="mut">Created</td><td>${esc(d.created ? new Date(d.created).toLocaleDateString() : "—")}</td></tr>
      <tr><td class="mut">Your role</td><td>${esc(d.role)}</td></tr></table>
      ${d.role === "owner" ? '<p class="sm mut" style="margin-top:10px">Closing an organization keeps audit records for accountability and removes it from every member\'s context list.</p><button class="btn danger" id="odel">Close organization</button>' : ""}</div></div>`;
  const s = $("#osave");
  if (s) s.onclick = async () => {
    try { await api("/orgs/" + orgId(), { method: "PATCH", body: { name: $("#oname").value, description: $("#odesc").value } }); toast("Saved"); refreshContexts(); }
    catch (e) { $("#omsg").textContent = errText(e); }
  };
  const del = $("#odel");
  if (del) del.onclick = async () => {
    if (!confirm("Close this organization?")) return;
    try { await api("/orgs/" + orgId(), { method: "DELETE" }); toast("Organization closed"); location.reload(); }
    catch (e) { toast(errText(e)); }
  };
}

/* ---------------------------------------------------------------- cloud chats */
async function pageChats() {
  setTitle("Cloud chats");
  const d = await api("/worlds");
  const rows = await Promise.all(d.worlds.map((w) => w.connected ? api("/worlds/" + w.provider + "/chats").then((x) => x.chats).catch(() => []) : Promise.resolve([])));
  $("#cxview").innerHTML = `<div class="wrap"><h1>Cloud chats</h1><p class="lead">AWS, Google Cloud and Azure are separate
    environments. Chats never move between them, and an account is never switched silently.</p>
    <div class="grid">${d.worlds.map((w, i) => `<div class="card"><div class="row"><h3 style="flex:1">${esc(w.label)}</h3>
      <span class="tag ${w.connected ? "ok" : "warn"}">${w.connected ? "connected" : "not connected"}</span></div>
      ${w.connected ? `<div class="sm mut">${w.accounts.length} account(s) · ${w.chats} chat(s)</div>
        ${rows[i].slice(0, 4).map((c) => `<a class="chatitem" href="#/world/${w.provider}/${c.id}">${esc(c.title)}</a>`).join("") || '<div class="empty3 sm">Start a new chat in ' + esc(w.label) + '.</div>'}
        <a class="btn sm2 p" style="margin-top:8px" href="#/world/${w.provider}">Enter ${esc(w.label)} chat</a>` :
        `<p class="mut sm">Connect ${esc(w.label)} to work with its resources.</p><a class="btn sm2 p" href="#/connect/${w.provider}">Connect ${esc(w.label)}</a>`}
      </div>`).join("")}</div></div>`;
}

async function pageWorld(provider, cid) {
  provider = provider || "aws";
  setTitle((LBL[provider] || provider) + " chat");
  const worlds = (await api("/worlds")).worlds;
  const world = worlds.find((w) => w.provider === provider);
  const view = $("#cxview");
  if (!world || !world.connected) {
    view.innerHTML = `<div class="wrap"><div class="empty3"><b>No verified ${esc(LBL[provider] || provider)} connection</b>
      Connect ${esc(LBL[provider] || provider)} first, then start a chat in this world.</div>
      <a class="btn p" href="#/connect/${provider}">Connect ${esc(LBL[provider] || provider)}</a>
      <a class="btn" href="#/clouds">Connected clouds</a></div>`;
    return;
  }
  let chats = (await api("/worlds/" + provider + "/chats")).chats;
  let current = cid ? chats.find((c) => String(c.id) === String(cid)) : null;
  if (!current) current = chats[0] || null;
  let pending = [];
  try { pending = (await api("/plans")).filter((p) => p.status === "proposed" && (p.provider === provider)); } catch {}

  view.innerHTML = `<div class="chatwrap">
    <aside class="chatside">
      <div class="head"><b style="flex:1">${esc(LBL[provider])}</b><button class="btn sm2 p" id="newchat">+ New</button></div>
      <div class="chatlist" id="chatlist">${chats.length ? chats.map((c) => `<button class="chatitem ${current && c.id === current.id ? "on" : ""}" data-c="${c.id}">
        ${esc(c.title)}<div class="sm mut">${ago(c.updated)}</div></button>`).join("") : `<div class="empty3 sm">Start a new chat in ${esc(LBL[provider])}.</div>`}</div>
      <div style="padding:8px;border-top:1px solid var(--bd)" class="sm mut">${pending.length ? pending.length + " pending approval(s)" : "No pending approvals"}</div>
    </aside>
    <section class="chatmain" id="worldmain"><div class="pstate" style="padding:20px"><span class="sk"></span>Loading chat…</div></section></div>`;

  $$("#chatlist [data-c]").forEach((b) => (b.onclick = () => { location.hash = `#/world/${provider}/${b.dataset.c}`; }));
  $("#newchat").onclick = async () => {
    try {
      const c = await api("/worlds/" + provider + "/chats", { method: "POST", body: {} });
      toast("New " + LBL[provider] + " chat");
      location.hash = `#/world/${provider}/${c.id}`;
    } catch (e) { toast(errText(e)); }
  };

  const main = $("#worldmain");
  if (!current) {
    main.innerHTML = `<div class="empty3" style="margin:20px"><b>Start a new chat in ${esc(LBL[provider])}</b>
      Your ${esc(LBL[provider])} chats live here, separate from the other clouds.</div>`;
    return;
  }
  await renderWorldChat(provider, current.id, main);
}

const STAGE_LABEL = { preflight: "Checking permissions", init: "Initializing", plan: "Planning",
  plan_save: "Preparing approval", approval_wait: "Awaiting approval", init_apply: "Initializing",
  apply: "Applying", verify: "Verifying", proposed: "Awaiting approval", completed: "Completed",
  finished: "Completed", failed: "Failed" };

function costLine(p) {
  const c = p.cost;
  if (c && c.supported === false) return "No priced estimate for this provider";
  if (c && typeof c.monthly_usd === "number") {
    const range = c.range && c.range.high > c.range.low ? ` (roughly $${c.range.low}–$${c.range.high}/mo)` : "";
    return `Estimated $${c.monthly_usd.toFixed(2)}/month${range} · ${esc(c.confidence)} confidence`;
  }
  if (typeof p.est_monthly_cost === "number") return `Estimated $${p.est_monthly_cost}/month`;
  return "";
}

function changeRows(p) {
  const d = p.changes;
  if (!d || !(d.resources || []).length) return `<div class="sm mut">No per-resource changes were recorded for this plan.</div>`;
  return `<div class="sm mut">${esc(d.plain_summary || "")}</div>
    <table class="sm" style="width:100%;margin:8px 0"><tbody>${d.resources.slice(0, 60).map((r) => `<tr>
      <td><span class="tag ${r.action === "delete" ? "bad" : r.action === "replace" ? "warn" : r.action === "create" ? "ok" : "ac"}">${esc(r.action)}</span></td>
      <td>${esc(r.address)}</td><td class="mut">${r.downtime ? "brief downtime" : ""}${r.data_loss ? " · data loss" : ""}</td></tr>`).join("")}</tbody></table>
    ${(d.warnings || []).length ? `<ul class="sm">${d.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}`;
}

function planCard(p, onDone) {
  const status = p.status || "proposed";
  const cls = status === "completed" ? "ok" : ["failed", "partial", "rejected", "expired", "cancelled"].includes(status) ? "bad" : status === "proposed" ? "warn" : "ac";
  // A real stage reported by the worker, never an invented percentage.
  const stage = STAGE_LABEL[p.stage] || "";
  const change = p.changes || {};
  return `<div class="plan" data-plan="${p.id}"><div class="row"><b style="flex:1">${esc(p.title)}</b>
    <span class="tag ${cls}">${esc(stage && ["planning", "executing"].includes(status) ? stage : status)}</span></div>
    <div class="sm mut" style="margin:4px 0">${esc(p.summary || "")}</div>
    ${change.plain_summary ? `<div class="sm" style="margin:4px 0"><b>What changes:</b> ${esc(change.plain_summary)}</div>` : ""}
    ${(change.warnings || []).length ? `<div class="warnbox sm">${change.warnings.slice(0, 2).map(esc).join("<br>")}</div>` : ""}
    ${(p.risks || []).length ? `<ul class="sm">${p.risks.slice(0, 4).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}
    <div class="sm mut">${(p.actions || []).length} action(s) · ${esc(p.provider || "")} ${esc(p.region || "")}${costLine(p) ? " · " + costLine(p) : ""}</div>
    ${status === "proposed" ? `<div class="acts"><button class="btn sm2 ok" data-ap="${p.id}">Approve</button>
      <button class="btn sm2" data-dt="${p.id}">Review details</button>
      <button class="btn sm2" data-rj="${p.id}">Reject</button></div>` : `<div class="acts"><button class="btn sm2" data-dt="${p.id}">Details</button></div>`}</div>`;
}

function planDetails(p) {
  const c = p.cost || {};
  const lp = p.least_privilege || {};
  modal(`<h3>${esc(p.title)}</h3>
    <div class="sm mut">${esc(p.provider || "")} ${esc(p.region || "")} · ${(p.actions || []).length} action(s)</div>
    <h3 style="margin-top:12px">What will change</h3>${changeRows(p)}
    <h3 style="margin-top:12px">Cost</h3>
    <div class="sm">${costLine(p) || "No estimate available."}</div>
    ${(c.items || []).length ? `<ul class="sm">${c.items.map((i) => `<li>${esc(i.resource)}${i.detail ? " (" + esc(i.detail) + ")" : ""}: $${i.monthly_usd}/mo <span class="mut">(${esc(i.basis || "")})</span></li>`).join("")}</ul>` : ""}
    ${(c.unpriced || []).length ? `<div class="warnbox sm">Not priced (not assumed free): ${esc((c.unpriced || []).join(", "))}</div>` : ""}
    ${c.source ? `<div class="sm mut">${esc(c.source)}</div>` : ""}
    ${(p.cost_assumptions || "").length ? `<div class="sm mut">${esc(p.cost_assumptions)}</div>` : ""}
    <h3 style="margin-top:12px">What it is allowed to do</h3>
    <div class="sm">${(lp.review && lp.review.actions || []).length ? `<div class="chips">${lp.review.actions.slice(0, 40).map((a) => `<span class="chip">${esc(a)}</span>`).join("")}</div>` : "No cloud action list was derived for this plan."}</div>
    ${(lp.review && lp.review.destructive_actions || []).length ? `<div class="warnbox sm">Destructive actions: ${esc(lp.review.destructive_actions.join(", "))}</div>` : ""}
    ${(lp.review && lp.review.underivable_types || []).length ? `<div class="warnbox sm">Could not derive permissions for: ${esc(lp.review.underivable_types.join(", "))}</div>` : ""}
    ${p.dii_available ? '<h3>Observed change impact</h3><div data-dii-impact role="status">Loading…</div>' : ""}
    <div class="row" style="margin-top:12px"><button class="btn" data-close>Close</button></div>`, (m) => {
      const target = m.querySelector("[data-dii-impact]");
      if (target) window.DoraDii.impact(p, target, { api, esc });
    });
}

async function renderWorldChat(provider, id, main) {
  const data = await api("/worlds/chats/" + id);
  const ctx = data.context || {};
  const accounts = (await api(`/worlds/chats/${id}/context`)).accounts || [];
  const msgs = data.messages || [];
  main.innerHTML = `<div class="ctxbar">
      <span class="tag ac">${esc(LBL[provider])}</span>
      <span>Account <b>${esc(ctx.account_name || "—")}</b>${ctx.account_identifier ? " · " + esc(ctx.account_identifier) : ""}</span>
      <span>${ctx.region ? "Region " + esc(ctx.region) : "Region not set"}</span>
      ${ctx.workspace ? `<span>${esc(ctx.workspace.name)}${ctx.workspace.is_production ? ' <span class="tag warn">production</span>' : ""}</span>` : ""}
      <span class="g"></span>
      <button class="btn sm2" id="ctxswitch" title="Switch account">Switch account</button>
      <button class="btn sm2" id="permview" title="Permissions">Permissions</button></div>
    <div class="msgs" id="msgs">${msgs.length ? "" : `<div class="empty3"><b>Start a new chat in ${esc(LBL[provider])}</b>
      Ask Dora what exists, or describe what you want to build. Every change needs your approval.</div>`}</div>
    <div class="composer"><button class="btn sm2" id="attach" title="Attach a file">+</button>
      <textarea id="in" rows="1" placeholder="Message Dora in ${esc(LBL[provider])}…"></textarea>
      <input type="file" id="file" class="hide"><button class="btn p" id="send">Send</button></div>`;
  const msgsEl = $("#msgs");
  const addMsg = (role, text, when) => {
    const d = document.createElement("div");
    d.className = "msg " + (role === "user" ? "user" : "dora");
    d.innerHTML = `<div class="h">${role === "user" ? "You" : "Dora"}${when ? " · " + ago(when) : ""}</div>${fmt(text)}`;
    msgsEl.append(d); msgsEl.scrollTop = msgsEl.scrollHeight; return d;
  };
  msgs.forEach((m) => {
    addMsg(m.role, m.content, m.created);
    (m.plan_ids || []).forEach((pid) => { const p = (data.plans || {})[pid]; if (p) msgsEl.insertAdjacentHTML("beforeend", planCard(p)); });
  });
  msgsEl.scrollTop = msgsEl.scrollHeight;
  const taEl = $("#in");
  taEl.oninput = () => { taEl.style.height = "auto"; taEl.style.height = Math.min(taEl.scrollHeight, 150) + "px"; };
  taEl.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMsg(); } };
  $("#send").onclick = sendMsg;
  $("#attach").onclick = () => $("#file").click();

  async function sendMsg() {
    const text = taEl.value.trim();
    if (!text) return;
    const btn = $("#send"); btn.disabled = true; taEl.disabled = true;
    addMsg("user", text); taEl.value = ""; taEl.style.height = "auto";
    const thinking = addMsg("dora", "Thinking…");
    try {
      const files = $("#file").files;
      let attIds = [];
      if (files && files.length) {
        const f = files[0];
        const b64 = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.readAsDataURL(f); });
        const up = await api("/files", { method: "POST", body: { name: f.name, base64: b64, conversation_id: id } });
        if (up.message) toast(up.message, 6000); else attIds = [up.id];
        $("#file").value = "";
      }
      const r = await api(`/worlds/chats/${id}/send`, { method: "POST", body: { text, attachment_ids: attIds } });
      thinking.remove();
      addMsg("dora", r.reply);
      (r.plan_ids || []).forEach((pid) => { api("/plans/" + pid).then((p) => msgsEl.insertAdjacentHTML("beforeend", planCard(p))).catch(() => {}); });
      if (r.notice) toast(r.notice, 6000);
      if (r.fallback) toast("No AI provider is configured, so this answer came from the local, non-model helper.", 6000);
      msgsEl.scrollTop = msgsEl.scrollHeight;
    } catch (e) {
      thinking.remove();
      addMsg("dora", "I couldn't complete that: " + errText(e));
    } finally { btn.disabled = false; taEl.disabled = false; taEl.focus(); }
  }

  $$("[data-dt]").forEach((b) => (b.onclick = async () => {
    try { planDetails(await api("/plans/" + b.dataset.dt)); } catch (e) { toast(errText(e)); }
  }));
  $$("[data-ap]").forEach((b) => (b.onclick = async () => {
    try {
      const [p, req] = await Promise.all([api("/plans/" + b.dataset.ap), api("/plans/" + b.dataset.ap + "/requirements")]);
      const doApprove = async (confirm) => {
        const r = await api(`/plans/${p.id}/approve`, { method: "POST", body: { plan_hash: p.plan_hash, confirm: confirm || "" } });
        toast(r.pending ? r.message : "Approved. The approved plan is queued and runs in the background.", r.pending ? 7000 : 3800);
        await renderWorldChat(provider, id, main);
      };
      const needPhrase = p.needs_confirm || req.over_budget;
      if (needPhrase) {
        modal(`<h3>Confirm a high-impact change</h3>
          <p class="sm">${req.over_budget ? `This plan is estimated at $${req.estimated_usd}/month, above the $${req.budget_usd} budget. ` : ""}This plan can stop, delete or replace resources.</p>
          <p class="sm">Type <b>${esc(req.phrase)}</b> to confirm.</p><input class="f" id="cf">
          <div class="row"><button class="btn danger" id="cgo">Approve plan</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
          $("#cgo", m).onclick = async () => { try { await doApprove($("#cf", m).value); close(); } catch (e) { toast(errText(e)); } };
        });
      } else if (req.approvers_required > 1) {
        modal(`<h3>Production change</h3><p class="sm">This plan needs ${req.approvers_required} approvers;
          ${req.approvers_so_far} so far. ${esc(req.change_window || "")}</p>
          <div class="row"><button class="btn ok" id="cgo">Record my approval</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
          $("#cgo", m).onclick = async () => { try { await doApprove(""); close(); } catch (e) { toast(errText(e)); } };
        });
      } else await doApprove("");
    } catch (e) { toast(errText(e)); }
  }));
  $$("[data-rj]").forEach((b) => (b.onclick = async () => {
    try { await api("/plans/" + b.dataset.rj + "/reject", { method: "POST" }); toast("Plan rejected"); await renderWorldChat(provider, id, main); }
    catch (e) { toast(errText(e)); }
  }));

  $("#ctxswitch").onclick = () => modal(`<h3>Switch the account for this chat</h3>
    <p class="sm">The switch is explicit and only affects this chat. The destination is shown before anything runs.</p>
    <label class="fl">${esc(LBL[provider])} account</label><select class="f" id="sa">${accounts.map((a) => `<option value="${a.id}" ${a.id === ctx.account_id ? "selected" : ""}>${esc(a.name)} · ${esc(a.identifier || "")}${a.region ? " · " + esc(a.region) : ""}</option>`).join("")}</select>
    <div class="row" style="margin-top:10px"><button class="btn p" id="sgo">Switch and continue</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
    $("#sgo", m).onclick = async () => {
      try {
        await api(`/worlds/chats/${id}/switch`, { method: "POST", body: { account_id: +$("#sa", m).value } });
        close(); toast("Switched this chat"); await renderWorldChat(provider, id, main);
      } catch (e) { toast(errText(e)); }
    };
  });
  $("#permview").onclick = () => modal(`<h3>Permissions for this chat</h3>
    <p class="sm">${esc(ctx.permission_summary || "No permission summary is available.")}</p>
    <div class="row">${((ctx.permissions || {}).policies || []).map((p) => `<span class="chip">${esc(p.name)}</span>`).join("")}</div>
    <div class="sm mut" style="margin-top:8px">Catalog version ${esc((ctx.permissions || {}).catalog_version || "—")}.
      Approval is required before any change.</div><button class="btn" data-close style="margin-top:10px">Close</button>`);
}

/* ---------------------------------------------------------------- onboarding */
async function pageStart() {
  setTitle("Get started");
  const d = await api("/terms/status");
  const verify = STATE.me.email_verified ? "" : `<div class="warnbox"><b>Verify your email.</b> You can chat now, but connecting a cloud
    account, joining an organization and approving changes need a verified email.
    <div class="row" style="margin-top:8px"><button class="btn sm2" id="resend">Resend verification email</button></div>
    <div class="sm mut" id="resendmsg"></div></div>`;
  const terms = d.accepted ? `<div class="okbox">You accepted the Terms & Conditions (version ${esc(d.version)}).</div>` :
    `<div class="warnbox"><b>Accept the Terms & Conditions.</b> Every account needs a recorded acceptance.
      <a href="#/terms">Read the current version</a> or <button class="btn sm2" id="acceptterms">Accept now</button></div>`;
  $("#cxview").innerHTML = `<div class="wrap"><h1>Who are you setting up Dora for?</h1>
    <p class="lead">You can be part of both. Your personal environment and each organization are kept completely separate.</p>
    ${verify}${terms}
    <div class="grid">
      <div class="card"><h3>Just Me</h3><p class="mut sm">A personal cloud environment. Manage your own accounts, projects,
        chats and permissions. No team, no setup questionnaire.</p>
        <button class="btn p" id="justme">Continue with Just Me</button></div>
      <div class="card"><h3>Organization</h3><p class="mut sm">Manage cloud accounts, members, teams, shared workspaces
        and organizational controls.</p><button class="btn" id="org-btn">Create an organization</button></div>
    </div>
    <div id="orgform"></div></div>`;
  const resendBtn = $("#resend");
  if (resendBtn) resendBtn.onclick = async () => {
    const b = resendBtn; b.disabled = true;
    try {
      const r = await api("/auth/resend-verification", { method: "POST" });
      $("#resendmsg").innerHTML = r.dev_link ? `Development link: <a href="${esc(r.dev_link)}">verify email</a>` :
        (r.sent ? "Email sent. Check your inbox." : "Email is not configured on this server, so no message was sent.");
      if (r.dev_link) STATE.notices.push(r.dev_link);
    } catch (e) { $("#resendmsg").textContent = errText(e); }
    b.disabled = false;
  };
  const accept = $("#acceptterms");
  if (accept) accept.onclick = async () => {
    await api("/terms/accept", { method: "POST", body: { event: "signup", scope: "general" } });
    toast("Terms accepted and recorded"); route();
  };
  $("#justme").onclick = async () => {
    await api("/onboarding/type", { method: "POST", body: { account_type: "personal" } });
    await api("/onboarding/complete", { method: "POST" });
    STATE.me.onboarding_step = "ready";
    toast("Your personal environment is ready");
    go("#/org");
  };
  $("#org-btn").onclick = () => {
    $("#orgform").innerHTML = `<div class="card"><h3>Create an organization</h3>
      <label class="fl">Organization name</label><input class="f" id="on" placeholder="Safaricom Dev Team" maxlength="100">
      <label class="fl">Slug (used to identify the organization)</label><input class="f" id="os" placeholder="safaricom-dev" maxlength="60">
      <label class="fl">Description (optional)</label><textarea class="f" id="od" rows="2" maxlength="500"></textarea>
      <label class="fl">Cloud providers this organization will use</label>
      <div class="row" style="margin:6px 0">${["aws", "gcp", "azure"].map((p) => `<label class="pill"><input type="checkbox" value="${p}" checked> ${LBL[p]}</label>`).join("")}</div>
      <label class="fl">Initial invitations (optional)</label><div id="invrows"></div>
      <button class="btn sm2" id="addinv" type="button">+ Add invitation</button>
      <div class="warnbox" style="margin-top:12px"><label class="row" style="gap:8px"><input type="checkbox" id="oterms">
        I have read and accept the <a href="#/terms" target="_blank">Terms & Conditions</a> on behalf of this organization.</label></div>
      <div class="err sm" id="oerr"></div>
      <div class="row" style="margin-top:10px"><button class="btn p" id="ocreate">Create organization</button></div></div>`;
    const addRow = () => {
      const row = document.createElement("div");
      row.className = "row";
      row.style.margin = "6px 0";
      row.innerHTML = `<input class="f" placeholder="name@company.com" style="flex:2">
        <select class="f" style="flex:1"><option value="developer">Developer</option><option value="admin">Admin</option><option value="viewer">Viewer</option></select>
        <button class="btn sm2" type="button">Remove</button>`;
      row.querySelector("button").onclick = () => row.remove();
      $("#invrows").append(row);
    };
    $("#addinv").onclick = addRow;
    addRow();
    $("#ocreate").onclick = async () => {
      const invites = $$("#invrows .row").map((r) => ({ email: r.querySelector("input").value.trim(), role: r.querySelector("select").value })).filter((x) => x.email);
      const providers = $$("#orgform .pill input:checked").map((x) => x.value);
      if (!$("#oterms").checked) { $("#oerr").textContent = "Accept the Terms & Conditions to create the organization."; return; }
      const btn = $("#ocreate"); btn.disabled = true;
      try {
        const r = await api("/orgs", { method: "POST", body: { name: $("#on").value, slug: $("#os").value, description: $("#od").value, invites, providers, accept_terms: true } });
        TOKEN = r.token; localStorage.t = TOKEN;
        await refreshContexts();
        toast("Organization created");
        go("#/org");
      } catch (e) { $("#oerr").textContent = errText(e); btn.disabled = false; }
    };
  };
}

/* ---------------------------------------------------------------- terms */
async function pageTerms() {
  setTitle("Terms & Conditions");
  const [doc, status] = await Promise.all([api("/terms"), api("/terms/status")]);
  $("#cxview").innerHTML = `<div class="wrap"><h1>${esc(doc.title)}</h1>
    <p class="lead">Version ${esc(doc.version)} · effective ${esc(doc.effective)}</p>
    ${status.accepted ? `<div class="okbox">Accepted in this context.${status.last ? " Last recorded " + ago(status.last.accepted_at) + "." : ""}</div>` :
      `<div class="warnbox">This version has not been accepted in this context yet. <button class="btn sm2" id="taccept">Accept version ${esc(doc.version)}</button></div>`}
    <div class="card">${doc.sections.map((s) => `<h3 style="margin-top:16px">${esc(s.heading)}</h3>${s.paragraphs.map((p) => `<p class="sm" style="line-height:1.7">${esc(p)}</p>`).join("")}`).join("")}</div>
    <p class="mut sm">Acceptances are recorded with your identity, context, Terms version, timestamp and event.
      A material revision asks again.</p></div>`;
  const b = $("#taccept");
  if (b) b.onclick = async () => {
    await api("/terms/accept", { method: "POST", body: { event: "general", scope: "general" } });
    toast("Acceptance recorded"); route();
  };
}

/* ---------------------------------------------------------------- account */
async function pageAccount() {
  setTitle("Account");
  const [p, deletion] = await Promise.all([api("/me/profile"), api("/me/deletion")]);
  const del = deletion.deletion;
  $("#cxview").innerHTML = `<div class="wrap"><h1>Account</h1><p class="lead">Personal settings. Organization settings live in the organization context.</p>
    <div class="card"><h3>Profile</h3>
      <label class="fl">Name</label><input class="f" id="pn" value="${esc(p.name)}" maxlength="120">
      <label class="fl">Email ${p.email_verified ? '<span class="tag ok">verified</span>' : '<span class="tag warn">not verified</span>'}</label>
      <input class="f" value="${esc(p.email)}" disabled>
      ${p.email_verified ? "" : '<button class="btn sm2" id="resend">Resend verification email</button>'}
      <div class="row" style="margin-top:10px"><button class="btn p" id="savep">Save profile</button></div>
      <div class="sm mut" id="pmsg"></div></div>
    <div class="card"><h3>Change email</h3>
      <p class="mut sm">Changing your email marks it unverified until you confirm the new address.</p>
      <input class="f" id="ne" type="email" placeholder="New email address">
      ${p.auth_provider === "email" ? '<input class="f" id="nepw" type="password" placeholder="Current password">' : ""}
      <button class="btn sm2" id="ce">Change email</button><div class="sm mut" id="cemsg"></div></div>
    <div class="card"><h3>Password</h3>
      ${p.auth_provider !== "email" ? '<p class="mut sm">This account signs in with ' + esc(p.auth_provider) + '. Set a password to add email sign-in.</p>' : ""}
      <input class="f" id="cpw" type="password" placeholder="Current password" autocomplete="current-password">
      <input class="f" id="npw" type="password" placeholder="New password (at least 10 characters)" autocomplete="new-password">
      <input class="f" id="npw2" type="password" placeholder="Confirm new password" autocomplete="new-password">
      <button class="btn sm2" id="spw">Update password</button><div class="sm mut" id="spwmsg"></div></div>
    <div class="card"><h3>Security</h3><p class="mut sm">Sessions are bearer tokens and are not stored server-side.
      Sign out everywhere by changing your password.</p>
      <button class="btn sm2" id="signoutall">Sign out of this browser</button></div>
    <div class="card" style="border-color:color-mix(in srgb,var(--bad) 45%,transparent)">
      <h3>Delete account</h3>
      <p class="sm">Your account enters a ${del.days}-day deletion period. You can cancel during that period. After it ends,
      chats, files, memory, connections and membership records are permanently deleted, subject to legally required retention.</p>
      <ul class="sm mut"><li>Cloud connections stop being used and their stored credentials are removed.</li>
        <li>Audit records needed for accountability are retained in minimized form.</li>
        <li><b>Your AWS, GCP and Azure resources are not deleted.</b> Deleting Dora is not deleting your infrastructure.</li></ul>
      ${del.requested ? `<div class="warnbox">Deletion requested. Scheduled for ${esc(new Date(del.due_at).toLocaleString())}.
        <button class="btn sm2" id="canceldele">Cancel deletion</button></div>` :
        `<button class="btn danger" id="del">Delete my account</button>`}
      <div class="sm err" id="delmsg"></div></div></div>`;
  $("#savep").onclick = async () => {
    try {
      await api("/me/profile", { method: "PUT", body: { name: $("#pn").value } });
      STATE.me.name = $("#pn").value;
      $("#whoname").textContent = STATE.me.name || STATE.me.email.split("@")[0];
      $("#av").textContent = initials(STATE.me.name || STATE.me.email);
      toast("Profile saved");
    }
    catch (e) { $("#pmsg").textContent = errText(e); }
  };
  const rs = $("#resend");
  if (rs) rs.onclick = async () => {
    const r = await api("/auth/resend-verification", { method: "POST" });
    toast(r.dev_link ? "Development verification link created" : (r.sent ? "Email sent" : "Email is not configured on this server"));
  };
  $("#ce").onclick = async () => {
    try {
      const body = { email: $("#ne").value };
      const pw = $("#nepw"); if (pw) body.password = pw.value;
      const r = await api("/me/email", { method: "PUT", body });
      $("#cemsg").textContent = r.verification.dev_link || (r.verification.sent ? "Verification email sent." : "Email is not configured on this server; the change is saved but unverified.");
    } catch (e) { $("#cemsg").textContent = errText(e); }
  };
  $("#spw").onclick = async () => {
    try {
      await api("/me/password", { method: "PUT", body: { current_password: $("#cpw").value, password: $("#npw").value, password_confirm: $("#npw2").value } });
      toast("Password updated"); $("#cpw").value = $("#npw").value = $("#npw2").value = "";
    } catch (e) { $("#spwmsg").textContent = errText(e); }
  };
  $("#signoutall").onclick = () => { localStorage.removeItem("t"); location.replace("/"); };
  const delb = $("#del");
  if (delb) delb.onclick = () => modal(`<h3>Delete your Dora account?</h3>
    <p class="sm">This starts a ${del.days}-day deletion period. Your cloud resources are not deleted.</p>
    <label class="fl">Type DELETE to confirm</label><input class="f" id="dc">
    ${p.auth_provider === "email" ? '<label class="fl">Password</label><input class="f" id="dp" type="password">' : ""}
    <div class="err sm" id="de"></div><div class="row" style="margin-top:10px"><button class="btn danger" id="dgo">Schedule deletion</button>
    <button class="btn" data-close>Cancel</button></div>`, (m, close) => {
    $("#dgo", m).onclick = async () => {
      try {
        await api("/me/delete", { method: "POST", body: { confirm: $("#dc", m).value, password: ($("#dp", m) || {}).value || "" } });
        close(); toast("Deletion scheduled"); route();
      } catch (e) { $("#de", m).textContent = errText(e); }
    };
  });
  const cd = $("#canceldele");
  if (cd) cd.onclick = async () => { await api("/me/delete/cancel", { method: "POST" }); toast("Deletion cancelled"); route(); };
}

/* ---------------------------------------------------------------- integrations */
async function pageIntegrations() {
  setTitle("Integrations");
  const d = await api("/integrations");
  $("#cxview").innerHTML = `<div class="wrap"><h1>Integrations</h1><p class="lead">Connect Dora to the tools you already use.
    Each integration has a real state; nothing shows as connected until it is.</p><div class="grid">
    ${d.items.map((i) => `<div class="card"><div class="row"><h3 style="flex:1">${esc(i.label)}</h3>
      <span class="tag ${i.state === "connected" ? "ok" : i.state === "not_configured" ? "warn" : ""}">${esc(i.state.replace(/_/g, " "))}</span></div>
      <p class="mut sm">${esc(i.description)}</p>${i.note ? `<div class="warnbox sm">${esc(i.note)}</div>` : ""}
      ${i.connected_at ? `<div class="sm mut">Connected ${ago(i.connected_at)}</div>` : ""}
      <div class="row" style="margin-top:8px">${i.state === "connected" ? `<button class="btn sm2 danger" data-disc="${i.id}">Disconnect</button>` :
        `<button class="btn sm2 p" data-con="${i.id}" ${i.state === "not_configured" ? "disabled" : ""}>Connect</button>`}</div></div>`).join("")}
    </div><div id="intmsg"></div></div>`;
  $$("[data-con]").forEach((b) => (b.onclick = async () => {
    try {
      const r = await api("/integrations/" + b.dataset.con + "/connect", { method: "POST", body: {} });
      if (r.instructions) modal(`<h3>Finish connecting ${esc(b.dataset.con)}</h3><p class="sm">${esc(r.instructions)}</p>
        <pre>${esc(r.code)}</pre><p class="sm mut">The code expires in ${r.expires_minutes} minutes.</p>
        <div class="row"><button class="btn p" data-close>Done</button></div>`);
      else { toast("Connected"); route(); }
    } catch (e) { $("#intmsg").textContent = errText(e); }
  }));
  $$("[data-disc]").forEach((b) => (b.onclick = async () => {
    try { await api("/integrations/" + b.dataset.disc, { method: "DELETE" }); toast("Disconnected"); route(); }
    catch (e) { toast(errText(e)); }
  }));
}

/* ---------------------------------------------------------------- files and memory */
async function pageFiles() {
  setTitle("Files");
  const d = await api("/files");
  $("#cxview").innerHTML = `<div class="wrap"><h1>Files</h1><p class="lead">Files belong to the context you uploaded them in.
    They are scanned for secrets first; a file containing a secret is blocked and not stored.</p>
    <div class="card tight"><input type="file" id="fu"><button class="btn sm2 p" id="up">Upload</button>
      <span class="sm mut" id="umsg"></span></div>
    ${d.items.length ? `<table class="t"><thead><tr><th>Name</th><th>Size</th><th>Status</th><th>Added</th><th></th></tr></thead><tbody>
      ${d.items.map((f) => `<tr><td>${esc(f.name)}</td><td>${Math.round(f.size / 1024)} KB</td>
        <td><span class="tag ${f.status === "ok" ? "ok" : "bad"}">${esc(f.status)}</span></td><td class="mut">${ago(f.created)}</td>
        <td><button class="btn sm2 danger" data-df="${f.id}">Delete</button></td></tr>`).join("")}</tbody></table>` :
      `<div class="empty3"><b>No files yet</b>Attach files in a chat or upload one here.</div>`}
    </div>`;
  const b64 = (buf) => { let s = ""; const u = new Uint8Array(buf); for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };
  $("#up").onclick = async () => {
    const f = $("#fu").files[0];
    if (!f) return;
    try {
      const r = await api("/files", { method: "POST", body: { name: f.name, base64: b64(await f.arrayBuffer()) } });
      if (r.message) toast(r.message, 7000);
      route();
    } catch (e) { $("#umsg").textContent = errText(e); }
  };
  $$("[data-df]").forEach((b) => (b.onclick = async () => { await api("/files/" + b.dataset.df, { method: "DELETE" }); route(); }));
}

async function pageMemory() {
  setTitle("Memory");
  const rows = await api("/memories");
  $("#cxview").innerHTML = `<div class="wrap"><h1>Memory</h1><p class="lead">Memory is separate from chat history.
    It is scoped to you in this context and never becomes visible to organization members.</p>
    <div class="card tight"><div class="row"><input class="f" id="mk" placeholder="What to remember (key)" style="flex:1">
      <input class="f" id="mv" placeholder="Value" style="flex:2"><button class="btn sm2 p" id="madd">Remember</button></div>
      <div class="sm err" id="merr"></div></div>
    ${rows.length ? rows.map((m) => `<div class="card tight"><div class="row"><b>${esc(m.key)}</b><span class="tag">${esc(m.kind)}</span>
      <span class="g"></span><button class="btn sm2 danger" data-dm="${m.id}">Forget</button></div>
      <div class="sm" style="white-space:pre-wrap">${esc(m.value)}</div><div class="sm mut">Updated ${esc(m.updated)}</div></div>`).join("") :
      `<div class="empty3"><b>Nothing remembered yet</b>Ask Dora to remember a preference, or add one above.</div>`}</div>`;
  $("#madd").onclick = async () => {
    try { await api("/memories", { method: "POST", body: { kind: "note", key: $("#mk").value, value: $("#mv").value } }); route(); }
    catch (e) { $("#merr").textContent = errText(e); }
  };
  $$("[data-dm]").forEach((b) => (b.onclick = async () => { await api("/memories/" + b.dataset.dm, { method: "DELETE" }); route(); }));
}

boot();
