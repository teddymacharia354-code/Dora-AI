/* Dora Automation: dashboard, templates, AI builder, review, detail and run history.
   Everything here talks to /api/automations* and renders what the backend actually stores. There is no client-side
   scheduling, no simulated run and no local state that pretends an automation exists. */
(function () {
  const STATUS = {
    active: ["ok", "Active"], paused: ["warn", "Paused"], draft: ["", "Draft"],
    needs_attention: ["bad", "Needs attention"], failed: ["bad", "Failed"], archived: ["", "Archived"],
    queued: ["ac", "Queued"], running: ["ac", "Running"], waiting_approval: ["warn", "Waiting for approval"],
    completed: ["ok", "Completed"], cancelled: ["", "Cancelled"], skipped: ["", "Skipped"],
    pending: ["", "Pending"],
  };
  const tag = (s) => { const [c, l] = STATUS[s] || ["", s]; return `<span class="tag ${c}">${esc(l)}</span>`; };
  const when = (iso) => (iso ? new Date(iso).toLocaleString() : "—");
  const rel = (iso) => (iso ? ago(iso) : "never");

  async function ctxData() {
    const [ctx, me] = await Promise.all([api("/context").catch(() => ({ accounts: [], active: null })), Promise.resolve(STATE.me)]);
    let workspaces = [];
    try { workspaces = (await api("/orgs/" + orgId() + "/workspaces")).items || []; } catch { workspaces = []; }
    return { accounts: ctx.accounts || [], active: ctx.active || null, workspaces, me };
  }
  const accountOptions = (accounts, selected) => accounts.length
    ? accounts.map((a) => `<option value="${a.id}" ${a.id === selected ? "selected" : ""}>${esc(a.name)} · ${esc(LBL[a.provider] || a.provider)}${a.region ? " · " + esc(a.region) : ""}</option>`).join("")
    : `<option value="">No connected account — connect one in Connected clouds</option>`;
  const workspaceOptions = (rows, selected) => `<option value="">No workspace (organization-wide)</option>` +
    rows.map((w) => `<option value="${w.id}" ${String(w.id) === String(selected || "") ? "selected" : ""}>${esc(w.name)}${w.is_production ? " (production)" : ""}</option>`).join("");

  /* ---------------------------------------------------------------- dashboard */
  async function dashboard() {
    setTitle("Automation");
    const [d, n] = await Promise.all([api("/automations"), api("/notifications?unread=true").catch(() => ({ items: [], unread: 0 }))]);
    const s = d.stats || {};
    const stat = (label, value, cls) => `<div class="card tight"><div class="sm mut">${esc(label)}</div>
      <div style="font-size:26px;font-weight:700" class="${cls || ""}">${value}</div></div>`;
    const row = (a) => `<div class="card tight" style="margin:8px 0">
      <div class="row"><a href="#/automation/a/${a.id}" style="flex:1"><b>${esc(a.name)}</b></a>${tag(a.status)}
        <span class="tag">${esc(a.level_label)}</span></div>
      <div class="sm mut">${esc(a.description || "").slice(0, 180)}</div>
      <div class="sm" style="margin-top:4px">${esc((a.provider || "").toUpperCase())} · ${esc(a.schedule_text)}
        ${a.next_run_at ? " · next " + esc(when(a.next_run_at)) : ""}</div>
      <div class="sm mut">Last run ${esc(rel(a.last_run_at))}${a.last_run ? " · " + esc(a.last_run.status) : ""}
        ${a.last_success_at ? " · last success " + esc(rel(a.last_success_at)) : ""}
        ${a.consecutive_failures ? ` · <span class=\"err\">${a.consecutive_failures} failure(s) in a row</span>` : ""}</div>
      <div class="row" style="gap:6px;margin-top:8px">
        <a class="btn sm2" href="#/automation/a/${a.id}">Open</a>
        ${a.status === "active" ? `<button class="btn sm2" data-run="${a.id}">Run now</button>
          <button class="btn sm2" data-pause="${a.id}">Pause</button>` : ""}
        ${a.status === "paused" ? `<button class="btn sm2" data-resume="${a.id}">Resume</button>` : ""}
        ${a.status === "draft" ? `<button class="btn sm2 ok" data-activate="${a.id}">Activate</button>` : ""}
      </div></div>`;
    $("#cxview").innerHTML = `<div class="wrap"><div class="row"><h1 style="flex:1">Automation</h1>
      <a class="btn p" href="#/automation/new">New automation</a></div>
      <p class="lead">Automations run on Dora's own scheduler and worker, not in your browser. They can inspect your
        cloud and, at higher permission levels, prepare plans that still need your approval.</p>
      <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(140px,1fr))">
        ${stat("Automations", s.total || 0)}${stat("Active", s.active || 0, "ok")}
        ${stat("Paused", s.paused || 0)}${stat("Needs attention", s.attention || 0, s.attention ? "err" : "")}
        ${stat("Failed runs (7 days)", s.failed_runs_7d || 0, s.failed_runs_7d ? "err" : "")}
      </div>
      ${(d.upcoming || []).length ? `<div class="card tight"><h3>Upcoming</h3>
        ${d.upcoming.map((u) => `<div class="row sm"><span style="flex:1">${esc(u.name)}</span><span class="mut">${esc(when(u.next_run_at))}</span></div>`).join("")}</div>` : ""}
      ${n.items && n.items.length ? `<div class="card tight"><div class="row"><h3 style="flex:1">Notifications</h3>
        <button class="btn sm2" id="nread">Mark all read</button></div>
        ${n.items.slice(0, 6).map((x) => `<div class="sm" style="margin:6px 0"><b>${esc(x.title)}</b>
          <span class="mut"> · ${esc(rel(x.created))}</span><br>${esc((x.body || "").slice(0, 220))}</div>`).join("")}</div>` : ""}
      <h3 style="margin-top:16px">Your automations</h3>
      ${(d.items || []).length ? d.items.map(row).join("") : `<div class="empty3" style="margin:12px">
        <b>No automations yet</b> Start from a template or describe what you want Dora to watch.</div>`}
      <h3 style="margin-top:16px">Recent runs</h3>
      ${(d.recent_runs || []).length ? `<div class="card tight"><table class="sm" style="width:100%"><tbody>
        ${d.recent_runs.map((r) => `<tr><td>${tag(r.status)}</td><td>${esc(r.automation_name || "")}</td>
          <td class="mut">${esc(r.trigger)}</td><td class="mut">${esc(rel(r.finished || r.created))}</td>
          <td><a href="#/automation/run/${r.id}">Open</a></td></tr>`).join("")}</tbody></table></div>`
        : `<div class="sm mut">No runs yet.</div>`}</div>`;

    if ($("#nread")) $("#nread").onclick = async () => { try { await api("/notifications/read-all", { method: "POST" }); route(); } catch (e) { toast(errText(e)); } };
    $$("[data-run]").forEach((b) => (b.onclick = () => act(`/automations/${b.dataset.run}/run`, "Queued. The worker will run it in the background.")));
    $$("[data-pause]").forEach((b) => (b.onclick = () => act(`/automations/${b.dataset.pause}/pause`, "Paused.")));
    $$("[data-resume]").forEach((b) => (b.onclick = () => act(`/automations/${b.dataset.resume}/resume`, "Resumed.")));
    $$("[data-activate]").forEach((b) => (b.onclick = () => act(`/automations/${b.dataset.activate}/activate`, "Activated.")));
  }

  async function act(path, okMsg) {
    try { await api(path, { method: "POST" }); toast(okMsg); route(); }
    catch (e) { toast(errText(e), 6000); }
  }

  /* ---------------------------------------------------------------- creation hub */
  async function hub() {
    setTitle("New automation");
    const [{ categories }, ctx] = await Promise.all([api("/automation-templates"), ctxData()]);
    const cats = categories.map((c) => `<div class="card tight" style="margin:8px 0"><h3>${esc(c.name)}</h3>
      ${c.templates.map((t) => `<div style="margin:10px 0"><div class="row"><b style="flex:1">${esc(t.title)}</b>
        <span class="tag">${esc(t.level_label)}</span></div>
        <div class="sm mut">${esc(t.description)}</div>
        <div class="sm">${esc(t.schedule_text)} · ${esc(t.targets.join(", "))}</div>
        <div class="row" style="margin-top:6px"><a class="btn sm2 p" href="#/automation/t/${encodeURIComponent(t.key)}">Use template</a></div>
      </div>`).join("")}</div>`).join("");
    $("#cxview").innerHTML = `<div class="wrap"><div class="row"><h1 style="flex:1">New automation</h1>
      <a class="btn" href="#/automation">Back</a></div>
      <div class="card"><h3>Create with Dora</h3>
        <p class="sm mut">Describe the responsibility in your own words. Dora turns it into a typed workflow you review
          before anything is activated. Needs an AI provider on the server; templates work without one.</p>
        <textarea class="f" id="req" rows="5" placeholder="Every morning at 8, inspect my AWS account in us-east-1. Check EC2, RDS and security groups, find unhealthy or risky things and unnecessary cost. Give me a report. Don't change anything."></textarea>
        <div class="row" style="margin-top:8px;gap:8px">
          <select class="f" id="dacct" style="flex:1">${accountOptions(ctx.accounts, ctx.active && ctx.active.account_id)}</select>
          <select class="f" id="dws" style="flex:1">${workspaceOptions(ctx.workspaces, ctx.active && ctx.active.workspace_id)}</select>
          <button class="btn p" id="dgo">Design it</button></div>
        <div class="sm mut" id="dmsg" style="margin-top:6px"></div></div>
      <h3 style="margin-top:16px">Start from a template</h3>${cats || `<div class="sm mut">No templates are available.</div>`}</div>`;
    $("#dgo").onclick = async () => {
      const request = $("#req").value.trim();
      if (request.length < 10) { $("#dmsg").textContent = "Describe it in a sentence or two first."; return; }
      if (!$("#dacct").value) { $("#dmsg").textContent = "Choose the cloud account this automation works on."; return; }
      $("#dgo").disabled = true; $("#dmsg").textContent = "Dora is designing the automation…";
      try {
        const r = await api("/automations/design", { method: "POST", body: { request, account_id: +$("#dacct").value, workspace_id: $("#dws").value ? +$("#dws").value : null, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone } });
        await review(r.definition, { notice: r.notice, existing: null });
      } catch (e) { $("#dmsg").textContent = errText(e); }
      finally { $("#dgo").disabled = false; }
    };
  }

  /* ---------------------------------------------------------------- template configure */
  async function template(key) {
    setTitle("Configure automation");
    const [{ categories }, ctx] = await Promise.all([api("/automation-templates"), ctxData()]);
    const t = categories.flatMap((c) => c.templates).find((x) => x.key === decodeURIComponent(key));
    if (!t) { $("#cxview").innerHTML = `<div class="wrap"><h1>Template not found</h1><a class="btn" href="#/automation/new">Back</a></div>`; return; }
    await review(t.definition, { notice: "", existing: null, templateKey: t.key, template: t, ctx });
  }

  /* ---------------------------------------------------------------- review / builder */
  async function review(definition, opts = {}) {
    const ctx = opts.ctx || await ctxData();
    const d = JSON.parse(JSON.stringify(definition || {}));
    d.workspace_id = d.workspace_id || (ctx.active && ctx.active.workspace_id) || null;
    d.account_id = d.account_id || (ctx.active && ctx.active.account_id) || null;
    const sched = ((d.trigger || {}).schedule) || { kind: "daily", time: "08:00", timezone: "UTC" };
    const frequency = d.trigger?.kind === "manual" ? "manual" : sched.kind;
    const tz = sched.timezone || "UTC";
    const level = d.permission_level || 1;
    const stepList = (d.steps || []).map((s, i) => `<div class="sm" style="margin:4px 0">
      <span class="tag ac">${i + 1}</span> <b>${esc(s.title || s.type)}</b>
      <span class="mut"> · ${esc(s.type)}${s.target ? " " + esc(s.target) : ""}${s.workspace ? " → " + esc(s.workspace) : ""}</span></div>`).join("")
      || `<div class="sm err">No steps yet.</div>`;
    const t = opts.template;
    $("#cxview").innerHTML = `<div class="wrap"><div class="row"><h1 style="flex:1">${esc(d.name || "Review automation")}</h1>
      <a class="btn" href="#/automation/new">Back</a></div>
      ${t ? `<div class="card tight"><div class="row"><b style="flex:1">${esc(t.title)}</b><span class="tag">${esc(t.level_label)}</span></div>
        <div class="sm mut">${esc(t.description)}</div>
        <div class="sm">${esc(t.schedule_text)} · reads ${esc(t.targets.join(", "))}</div></div>` : ""}
      ${opts.notice ? `<div class="okbox sm">Dora assumed: ${esc(opts.notice)}</div>` : ""}
      <div class="card"><h3>What it does</h3>
        <div class="sm">${esc(d.notice || d.description || "")}</div>
        <div class="mut sm" style="margin:6px 0">${esc(d.summary_text || "")}</div>
        <label class="fl">Name</label><input class="f" id="fname" value="${esc(d.name || "")}" maxlength="120">
        <label class="fl">Description</label><textarea class="f" id="fdesc" rows="2">${esc(d.description || "")}</textarea>
      </div>
      <div class="card"><h3>Where it runs</h3>
        <div class="row" style="gap:8px;flex-wrap:wrap">
          <div style="flex:1;min-width:220px"><label class="fl">Cloud account</label><select class="f" id="facct">${accountOptions(ctx.accounts, d.account_id)}</select></div>
          <div style="flex:1;min-width:220px"><label class="fl">Workspace</label><select class="f" id="fws">${workspaceOptions(ctx.workspaces, d.workspace_id)}</select></div>
          <div style="flex:0 0 180px"><label class="fl">Region</label><input class="f" id="freg" value="${esc(d.region || "")}" placeholder="account default"></div>
        </div>
        <div class="sm mut">An automation is bound to this account and workspace. It cannot reach any other account.</div>
      </div>
      <div class="card"><h3>When it runs</h3>
        <div class="row" style="gap:8px;flex-wrap:wrap">
          <div style="flex:1;min-width:160px"><label class="fl">Frequency</label><select class="f" id="fkind">
            ${["manual", "daily", "weekly", "monthly", "interval", "once"].map((k) => `<option value="${k}" ${frequency === k ? "selected" : ""}>${k}</option>`).join("")}</select></div>
          <div style="flex:1;min-width:130px" id="ftw"><label class="fl">Time (local to timezone)</label><input class="f" id="ftime" type="time" value="${esc(sched.time || "08:00")}"></div>
          <div style="flex:0 0 200px" id="ftzw"><label class="fl">Timezone</label><input class="f" id="ftz" value="${esc(tz)}"></div>
          <div style="flex:0 0 120px" id="fwdw"><label class="fl">Weekday</label><input class="f" id="fwd" type="number" min="1" max="7" value="${sched.weekday || 1}"></div>
          <div style="flex:0 0 120px" id="fdayw"><label class="fl">Day of month</label><input class="f" id="fday" type="number" min="1" max="28" value="${sched.day || 1}"></div>
          <div style="flex:0 0 140px" id="fminw"><label class="fl">Every N minutes</label><input class="f" id="fmin" type="number" min="15" max="10080" value="${sched.minutes || 60}"></div>
          <div style="flex:0 0 240px" id="fatw"><label class="fl">One-time date and time (ISO)</label><input class="f" id="fat" value="${esc(sched.at || "")}" placeholder="2026-12-01T08:00"></div>
        </div>
        <div class="sm mut">Schedules are computed in this timezone by the server and survive restarts and deployments.</div>
      </div>
      <div class="card"><h3>What it may do</h3>
        <select class="f" id="flevel">
          <option value="1" ${level === 1 ? "selected" : ""}>1 · Read-only: inspect and report, never change anything</option>
          <option value="2" ${level === 2 ? "selected" : ""}>2 · Plan-only: may prepare plans for your review</option>
          <option value="3" ${level === 3 ? "selected" : ""}>3 · Approval-gated: may prepare plans; applying needs your approval</option>
        </select>
        <div class="sm mut" style="margin-top:6px">Automations never apply changes by themselves. A plan they prepare is
          an ordinary Dora plan: you review the diff, the cost and the permissions, then approve it.</div>
        <h3 style="margin-top:12px">Workflow</h3>${stepList}
      </div>
      <div class="card"><h3>Advanced: definition</h3>
        <p class="sm mut">Structured data, not code. The backend validates it and may reject anything unsafe.</p>
        <details><summary class="sm">Show JSON</summary>
          <textarea class="f" id="fjson" rows="10" spellcheck="false">${esc(JSON.stringify(d, null, 2))}</textarea>
          <div class="row" style="margin-top:6px"><button class="btn sm2" id="fapply">Use this JSON</button></div></details>
      </div>
      <div class="row" style="gap:8px;margin-bottom:20px">
        <button class="btn p" id="factivate">Activate</button>
        <button class="btn" id="fdraft">Save as draft</button>
        <a class="btn" href="#/automation">Cancel</a></div>
      <div class="sm err" id="fmsg"></div></div>`;

    let current = d;
    // Only the fields that belong to the chosen frequency are shown; the others are meaningless for it.
    const syncSchedule = () => {
      const kind = $("#fkind").value;
      const show = (id, on) => { const el = $(id); if (el) el.style.display = on ? "" : "none"; };
      show("#ftzw", kind !== "manual");
      show("#ftw", ["daily", "weekly", "monthly"].includes(kind));
      show("#fwdw", kind === "weekly");
      show("#fdayw", kind === "monthly");
      show("#fminw", kind === "interval");
      show("#fatw", kind === "once");
    };
    $("#fkind").onchange = syncSchedule;
    syncSchedule();
    const build = () => {
      const kind = $("#fkind").value;
      const base = JSON.parse(JSON.stringify(current));
      base.name = $("#fname").value.trim();
      base.description = $("#fdesc").value.trim();
      base.account_id = $("#facct").value ? +$("#facct").value : null;
      base.workspace_id = $("#fws").value ? +$("#fws").value : null;
      base.region = $("#freg").value.trim() || null;
      base.permission_level = +$("#flevel").value;
      const schedule = { kind, timezone: $("#ftz").value.trim() || "UTC" };
      if (kind === "daily" || kind === "weekly" || kind === "monthly") schedule.time = $("#ftime").value || "08:00";
      if (kind === "weekly") schedule.weekday = +$("#fwd").value || 1;
      if (kind === "monthly") schedule.day = +$("#fday").value || 1;
      if (kind === "interval") schedule.minutes = +$("#fmin").value || 60;
      if (kind === "once") schedule.at = $("#fat").value.trim();
      base.trigger = kind === "manual" ? { kind: "manual" } : { kind: "schedule", schedule };
      base.approval = { mode: base.permission_level >= 2 ? "plan_requires_approval" : "none" };
      return base;
    };
    $("#fapply").onclick = () => {
      try { current = JSON.parse($("#fjson").value); toast("Definition updated in this form"); }
      catch (e) { $("#fmsg").textContent = "That JSON is not valid."; }
    };
    const submit = async (activate) => {
      const def = build();
      $("#fmsg").textContent = "";
      const btn = activate ? $("#factivate") : $("#fdraft");
      btn.disabled = true;
      try {
        let a;
        if (opts.existing) {
          a = await api(`/automations/${opts.existing}`, { method: "PUT", body: { definition: def } });
          if (activate) { await api(`/automations/${a.id}/activate`, { method: "POST" }); }
        } else {
          a = await api("/automations", { method: "POST", body: { definition: def, activate, template_key: opts.templateKey || null } });
        }
        toast(activate ? "Automation activated" : "Draft saved");
        go(`#/automation/a/${a.id}`);
      } catch (e) { $("#fmsg").textContent = errText(e); }
      finally { btn.disabled = false; }
    };
    $("#factivate").onclick = () => submit(true);
    $("#fdraft").onclick = () => submit(false);
  }

  /* ---------------------------------------------------------------- detail */
  async function detail(id) {
    const a = await api("/automations/" + id);
    setTitle(a.name);
    const d = a.definition || {};
    const steps = (d.steps || []).map((s, i) => `<div class="sm" style="margin:4px 0"><span class="tag ac">${i + 1}</span>
      <b>${esc(s.title || s.type)}</b> <span class="mut">· ${esc(s.type)}${s.target ? " " + esc(s.target) : ""}</span></div>`).join("");
    $("#cxview").innerHTML = `<div class="wrap"><div class="row"><h1 style="flex:1">${esc(a.name)}</h1>${tag(a.status)}
      <span class="tag">v${a.version}</span></div>
      <div class="sm mut">${esc(a.description || "")}</div>
      <div class="row" style="gap:6px;margin:10px 0;flex-wrap:wrap">
        ${a.status === "active" ? `<button class="btn sm2" id="run">Run now</button><button class="btn sm2" id="pause">Pause</button>` : ""}
        ${a.status === "paused" ? `<button class="btn sm2 ok" id="resume">Resume</button>` : ""}
        ${a.status === "draft" ? `<button class="btn sm2 ok" id="activate">Activate</button>` : ""}
        ${a.status !== "draft" ? `<button class="btn sm2" id="edit">Edit</button>` : `<button class="btn sm2" id="edit">Edit</button>`}
        <button class="btn sm2" id="dup">Duplicate</button>
        <button class="btn sm2 danger" id="del">Delete</button>
        <a class="btn sm2" href="#/automation">All automations</a></div>
      <div class="card"><h3>Configuration</h3>
        <div class="sm"><b>${esc(a.level_label)}</b> · ${esc((a.provider || "").toUpperCase())} · ${esc(a.schedule_text)}</div>
        <div class="sm mut">Next run: ${esc(when(a.next_run_at))} · Last run: ${esc(when(a.last_run_at))} · Last success: ${esc(when(a.last_success_at))}</div>
        <div class="sm mut">Reads: ${esc((a.targets || []).join(", ") || "nothing yet")}</div>
        <div class="sm">${esc(d.summary_text || "")}</div>
        <h3 style="margin-top:10px">Workflow</h3>${steps}
      </div>
      <div class="card"><h3>Runs</h3>
        ${(a.runs || []).length ? `<table class="sm" style="width:100%"><tbody>${a.runs.map((r) => `<tr>
          <td>${tag(r.status)}</td><td>${esc(r.trigger)}</td><td class="mut">${esc(when(r.started || r.created))}</td>
          <td class="mut">${r.duration_seconds != null ? r.duration_seconds + "s" : "—"}</td>
          <td><a href="#/automation/run/${r.id}">Open</a></td></tr>`).join("")}</tbody></table>`
        : `<div class="sm mut">No runs yet.</div>`}
      </div></div>`;
    const goAct = (path, msg) => async () => { try { await api(path, { method: "POST" }); toast(msg); route(); } catch (e) { toast(errText(e), 6000); } };
    if ($("#run")) $("#run").onclick = goAct(`/automations/${a.id}/run`, "Queued. The worker will run it in the background.");
    if ($("#pause")) $("#pause").onclick = goAct(`/automations/${a.id}/pause`, "Paused.");
    if ($("#resume")) $("#resume").onclick = goAct(`/automations/${a.id}/resume`, "Resumed.");
    if ($("#activate")) $("#activate").onclick = goAct(`/automations/${a.id}/activate`, "Activated.");
    $("#edit").onclick = () => review(a.definition, { existing: a.id });
    $("#dup").onclick = async () => {
      try { const c = await api(`/automations/${a.id}/duplicate`, { method: "POST" }); toast("Duplicated as a draft"); go(`#/automation/a/${c.id}`); }
      catch (e) { toast(errText(e), 6000); }
    };
    $("#del").onclick = () => modal(`<h3>Delete this automation?</h3>
      <p class="sm">Its schedule and its run history are deleted. Audit entries stay. This cannot be undone.</p>
      <div class="row"><button class="btn danger" id="dgo">Delete</button><button class="btn" data-close>Cancel</button></div>`, (m, close) => {
      $("#dgo", m).onclick = async () => {
        try { await api(`/automations/${a.id}`, { method: "DELETE" }); close(); toast("Deleted"); go("#/automation"); }
        catch (e) { toast(errText(e), 6000); }
      };
    });
  }

  /* ---------------------------------------------------------------- run detail */
  async function runDetail(id) {
    const r = await api("/automation-runs/" + id);
    setTitle("Run " + r.id);
    const stepRow = (s) => `<div class="card tight" style="margin:6px 0"><div class="row">
      <span class="tag ac">${s.idx + 1}</span><b style="flex:1">${esc(s.title || s.type)}</b>${tag(s.status)}</div>
      <div class="sm mut">${esc(s.type)}${s.started ? " · " + esc(when(s.started)) : ""}${s.finished ? " → " + esc(when(s.finished)) : ""}</div>
      ${s.error ? `<div class="badbox sm">${esc(s.error)}</div>` : ""}
      ${s.output && s.output.permission_fix ? `<div class="warnbox sm">${esc(s.output.permission_fix.title)}</div>` : ""}
      ${s.output && s.output.plan_id ? `<div class="sm">Plan #${s.output.plan_id} · <a href="#/plans?plan=${s.output.plan_id}">review in Plans</a></div>` : ""}
      ${s.output && s.output.findings && s.output.findings.length ? `<ul class="sm">${s.output.findings.slice(0, 10).map((f) => `<li><b>${esc(f.severity || "")}</b> ${esc(f.title || "")} — ${esc(f.detail || "")}</li>`).join("")}</ul>` : ""}
      </div>`;
    $("#cxview").innerHTML = `<div class="wrap"><div class="row"><h1 style="flex:1">Run ${r.id}</h1>${tag(r.status)}</div>
      <div class="sm mut">${esc((r.automation && r.automation.name) || "Automation #" + r.automation_id)} · ${esc(r.trigger)}
        · version ${r.version} · ${esc(when(r.started || r.created))}${r.duration_seconds != null ? " · " + r.duration_seconds + "s" : ""}</div>
      ${r.summary ? `<div class="card tight"><b>Summary</b><div class="sm">${esc(r.summary)}</div></div>` : ""}
      ${r.error && r.status !== "cancelled" ? `<div class="badbox sm">${esc(r.error)}</div>` : ""}
      ${r.attempt_error ? `<div class="warnbox sm"><b>Earlier attempt failed</b>
        <div class="sm mut">This error is from the attempt before the run was cancelled; it is not the reason the run
          was cancelled.</div><div class="sm" style="margin-top:4px">${esc(r.attempt_error)}</div></div>` : ""}
      <div class="row" style="gap:6px;margin:8px 0">
        <a class="btn sm2" href="#/automation/a/${r.automation_id}">Automation</a>
        ${r.plan_id ? `<a class="btn sm2" href="#/plans?plan=${r.plan_id}">Related plan</a>` : ""}
        ${r.can_retry ? '<button class="btn sm2" id="retry-run">Retry read-only run</button>' : ""}
        ${["queued", "running", "waiting_approval"].includes(r.status) ? `<button class="btn sm2 danger" id="cancel">Cancel run</button>` : ""}</div>
      <h3>Steps</h3>${(r.steps || []).map(stepRow).join("") || `<div class="sm mut">No steps recorded.</div>`}
      ${r.report ? `<h3 style="margin-top:14px">Report</h3><pre class="card sm" style="white-space:pre-wrap;max-height:520px;overflow:auto">${esc(r.report)}</pre>` : ""}</div>`;
    if ($("#cancel")) $("#cancel").onclick = async () => {
      try { await api(`/automation-runs/${r.id}/cancel`, { method: "POST" }); toast("Cancellation requested"); route(); }
      catch (e) { toast(errText(e), 6000); }
    };
    const retry = $("#retry-run");
    if (retry) retry.onclick = async () => {
      retry.disabled = true;
      try {
        const out = await api(`/automation-runs/${r.id}/retry`, {method:"POST"});
        location.hash = "#/automation/run/" + out.run.id;
      } catch (e) { toast(errText(e), 6000); retry.disabled = false; }
    };
  }

  async function page(a, b) {
    try {
      if (a === "new") return await hub();
      if (a === "t") return await template(b);
      if (a === "a") return await detail(b);
      if (a === "run") return await runDetail(b);
      return await dashboard();
    } catch (e) {
      $("#cxview").innerHTML = `<div class="wrap"><h1>Automation</h1><div class="badbox">${esc(errText(e))}</div>
        <button class="btn p" onclick="route()">Try again</button></div>`;
    }
  }

  window.DoraAutomation = { page };
})();
