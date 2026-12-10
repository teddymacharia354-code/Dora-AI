const scope = (workspace) => ({
  ...(workspace ? { workspace_id: workspace } : {}),
});

function projectForm(esc, record = {}) {
  return `<label>Project name <input class="f" name="name" required maxlength="100" value="${esc(record.name || "")}"></label>
    <label>Type <input class="f" name="kind" required maxlength="40" value="${esc(record.kind || "Other")}"></label>
    <label>Description <textarea class="f" name="description" maxlength="1000">${esc(record.description || "")}</textarea></label>`;
}

export async function projects(el, { api, esc, go, orgId }) {
  const { items: workspaces } = await api(`/orgs/${orgId}/workspaces`);
  el.innerHTML = `<h1>Projects</h1><p><a href="#/environments">Infrastructure environments</a></p>
    <form class="card" id="project-filter">
      <label>Scope <select class="f" name="workspace"><option value="">My private projects</option>
        ${workspaces.map(w => `<option value="${esc(w.id)}">${esc(w.name)}</option>`).join("")}
      </select></label>
      <label>Search <input class="f" type="search" name="q" maxlength="100"></label>
      <label><input name="archived" type="checkbox"> Archived projects</label>
      <button class="sm-btn" type="submit">Apply filters</button>
    </form>
    <details class="card"><summary>New project</summary><form id="project-create">
      ${projectForm(esc)}
      <button class="sm-btn p">Create in selected scope</button>
    </form></details>
    <div id="project-results"></div><p id="project-status" role="status"></p>
    <button class="sm-btn" id="project-more" type="button" hidden>Load more</button>`;
  const filter = el.querySelector("#project-filter");
  const results = el.querySelector("#project-results");
  const status = el.querySelector("#project-status");
  const more = el.querySelector("#project-more");
  let next = 0;
  let version = 0;

  async function load(offset = 0) {
    const current = ++version;
    more.disabled = true;
    status.textContent = "Loading projects…";
    const params = new URLSearchParams({
      ...scope(filter.elements.workspace.value), q: filter.elements.q.value,
      archived: filter.elements.archived.checked, offset,
    });
    try {
      const values = await api("/engineering-projects?" + params);
      if (current !== version) return;
      const rows = values.items.map(item => `<article class="card">
        <h2><a href="#/projects/${esc(item.id)}">${esc(item.name)}</a></h2>
        <p class="mut">${esc(item.kind)}</p>
        ${item.description ? `<p>${esc(item.description)}</p>` : ""}
      </article>`).join("");
      if (!offset) results.replaceChildren();
      results.insertAdjacentHTML("beforeend", rows);
      next = values.next_offset;
      more.hidden = next == null;
      status.textContent = !offset && !rows ? "No projects match this scope and filter." : "";
    } catch (e) {
      if (current === version) status.textContent = e.message;
    } finally {
      if (current === version) more.disabled = false;
    }
  }

  filter.onsubmit = (event) => { event.preventDefault(); load(); };
  filter.elements.workspace.onchange = () => load();
  more.onclick = () => load(next);
  el.querySelector("#project-create").onsubmit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const record = await api("/engineering-projects", { method:"POST", body:{
        ...Object.fromEntries(new FormData(form)),
        workspace_id:Number(filter.elements.workspace.value) || null,
      } });
      go("#/projects/" + record.id);
    } catch (e) { status.textContent = e.message; }
    finally { button.disabled = false; }
  };
  await load();
}

export async function project(el, id, { api, esc, go }) {
  const route = "/engineering-projects/" + id;
  const record = await api(route);
  el.innerHTML = `<a href="#/projects">Back to projects</a><h1>${esc(record.name)}</h1>
    <p class="mut">${record.workspace_id ? "Workspace project" : "Private project"} · ${record.archived ? "Archived" : "Active"}</p>
    <form class="card">${projectForm(esc, record)}
      <label><input type="checkbox" name="archived" ${record.archived ? "checked" : ""}> Archived</label>
      <button class="sm-btn p">Save project</button><p role="status"></p>
    </form>`;
  const form = el.querySelector("form");
  form.onsubmit = async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await api(route, { method:"PUT", body:{
        ...Object.fromEntries(new FormData(form)), archived:form.elements.archived.checked,
      } });
      go("#/projects");
    } catch (e) { form.querySelector("[role=status]").textContent = e.message; }
    finally { button.disabled = false; }
  };
}
