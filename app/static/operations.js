export async function operations(el, { api, esc, orgId }) {
  const { items: workspaces } = await api(`/orgs/${orgId}/workspaces`);
  el.innerHTML = `<h1>Operations</h1>
    <nav class="row" aria-label="Operations destinations">
      <a href="#/plans">Plans</a> · <a href="/static/console.html#/automation">Automations</a> ·
      <a href="/static/console.html#/audit">Activity</a>
    </nav>
    <h2>Execution history</h2>
    <form class="card resource-filters">
      <label>Workspace <select class="f" name="workspace_id"><option value="">All accessible workspaces</option>
        ${workspaces.map(w => `<option value="${esc(w.id)}">${esc(w.name)}</option>`).join("")}</select></label>
      <label>Type <select class="f" name="kind"><option value="all">All</option><option value="job">Infrastructure jobs</option>
        <option value="automation">Automation runs</option></select></label>
      <label>Status <input class="f" name="status" maxlength="24"></label>
      <button class="sm-btn">Apply filters</button>
    </form>
    <p role="status"></p><div id="execution-rows"></div>
    <div class="row"><button class="sm-btn" type="button" data-prev>Previous</button>
      <button class="sm-btn" type="button" data-next>Next</button></div>`;
  const form = el.querySelector("form");
  const status = el.querySelector("[role=status]");
  const rows = el.querySelector("#execution-rows");
  const previous = el.querySelector("[data-prev]");
  const next = el.querySelector("[data-next]");
  let page = 1;
  let sequence = 0;

  async function load(target) {
    const ticket = ++sequence;
    previous.disabled = next.disabled = true;
    status.textContent = "Loading executions…";
    const params = new URLSearchParams({ page:target });
    for (const [field,value] of new FormData(form)) if (value.trim()) params.set(field,value.trim());
    try {
      const data = await api("/operations/executions?" + params);
      if (ticket !== sequence) return;
      page = target;
      rows.innerHTML = data.items.map(item => `<details class="card">
        <summary>${esc(item.title)} · ${esc(item.status.replaceAll("_", " "))}</summary>
        <p class="mut">${item.kind === "job" ? "Infrastructure job" : "Automation run"} #${esc(item.id)}
        · Attempts: ${esc(item.attempts)}</p>
        <p>Recorded ${esc(new Date(item.time).toLocaleString())}${item.finished ?
          " · Finished " + esc(new Date(item.finished).toLocaleString()) : ""}</p>
        <a href="${item.kind === "job" ? "#/plans" : "/static/console.html#/automation/run/" + encodeURIComponent(item.id)}">
          ${item.kind === "job" ? "Go to plans" : "Open automation run"}</a></details>`).join("");
      previous.disabled = page === 1;
      next.disabled = !data.has_more;
      status.textContent = data.items.length ? "Page " + page : "No executions match these filters.";
    } catch (e) {
      if (ticket === sequence) status.textContent = e.message;
    }
  }
  form.onsubmit = (event) => { event.preventDefault(); load(1); };
  previous.onclick = () => load(page - 1);
  next.onclick = () => load(page + 1);
  await load(1);
}
