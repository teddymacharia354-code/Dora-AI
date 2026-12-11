const kinds = ["Document", "Code", "Architecture", "Runbook", "Template", "Knowledge", "Standard", "Research", "Decision"];
const transitions = {
  draft: [["in_review", "Submit for review"], ["archived", "Archive"]],
  in_review: [["draft", "Return to draft"], ["published", "Publish"], ["archived", "Archive"]],
  published: [["archived", "Archive"]],
  archived: [["draft", "Restore as draft"]],
};

function fields(esc, item = {}) {
  return `<label>Title <input class="f" name="title" required maxlength="140" value="${esc(item.title || "")}"></label>
    <label>Type <select class="f" name="kind">${kinds.map(kind =>
      `<option${item.kind === kind ? " selected" : ""}>${kind}</option>`).join("")}</select></label>
    <label>Content <textarea class="f" name="content" required maxlength="20000" rows="8">${esc(item.content || "")}</textarea></label>`;
}

export async function library(el, { api, esc, orgId }) {
  const { items: workspaces } = await api(`/orgs/${orgId}/workspaces`);
  el.innerHTML = `<h1>Library</h1><p><a href="#/resources">Resources from Dora deployments</a></p>
    <form class="card" id="knowledge-filter">
      <label>Scope <select name="workspace" class="f"><option value="">Private</option>${workspaces.map(w =>
        `<option value="${esc(w.id)}">${esc(w.name)}</option>`).join("")}</select></label>
      <label>Search <input class="f" name="q" type="search" maxlength="100"></label>
      <button class="sm-btn">Search</button>
    </form>
    <details class="card"><summary>New library item</summary><form id="knowledge-create">
      ${fields(esc)}<button class="sm-btn p">Save draft in selected scope</button>
    </form></details>
    <div id="knowledge-rows"></div>
    <button type="button" class="sm-btn" id="knowledge-more" hidden>Load more</button>
    <p id="knowledge-status" role="status"></p><section id="knowledge-detail"></section>`;
  const filter = el.querySelector("#knowledge-filter");
  const rows = el.querySelector("#knowledge-rows");
  const panel = el.querySelector("#knowledge-detail");
  const status = el.querySelector("#knowledge-status");
  const more = el.querySelector("#knowledge-more");
  let next;
  let sequence = 0;
  let selection = 0;

  async function read(id, revision) {
    const current = ++selection;
    const route = "/knowledge/" + id;
    const item = await api(route + (revision ? "?revision=" + revision : ""));
    if (current !== selection) return;
    const latest = item.revision === item.current_revision;
    panel.innerHTML = `<article class="card"><h2>${esc(item.title)}</h2>
      <p class="mut">${esc(item.kind)} · ${esc(item.status.replace("_", " "))} · Revision ${esc(item.revision)}</p>
      <pre class="knowledge-content">${esc(item.content)}</pre>
      ${item.can_edit ? `<form data-history><label>Revision <input type="number" name="revision" min="1" max="${esc(item.current_revision)}"
          value="${esc(item.revision)}" required></label><button class="sm-btn">View revision</button></form>` : ""}
      ${item.can_edit && latest && item.status === "draft" ? `<details><summary>Edit draft</summary>
        <form data-edit>${fields(esc,item)}<button class="sm-btn p">Save new revision</button></form></details>` : ""}
      ${item.can_edit && latest ? transitions[item.status].map(([value,label]) =>
        `<button type="button" class="sm-btn" data-status="${value}">${label}</button>`).join("") : ""}</article>`;
    const history = panel.querySelector("[data-history]");
    if (history) history.onsubmit = (event) => {
      event.preventDefault();
      read(id, Number(history.elements.revision.value)).catch(e => { status.textContent = e.message; });
    };
    const edit = panel.querySelector("[data-edit]");
    if (edit) edit.onsubmit = async (event) => {
      event.preventDefault();
      const button = edit.querySelector("button");
      button.disabled = true;
      try {
        await api(route + "/revisions", { method:"POST", body:{
          ...Object.fromEntries(new FormData(edit)), expected_revision:item.current_revision,
        } });
        await read(id);
      } catch (e) { status.textContent = e.message; }
      finally { button.disabled = false; }
    };
    panel.querySelectorAll("[data-status]").forEach(button => {
      button.onclick = async () => {
        button.disabled = true;
        try {
          await api(route + "/status", { method:"PUT", body:{
            expected_revision:item.current_revision, expected_status:item.status, status:button.dataset.status,
          } });
          await load();
          await read(id);
        } catch (e) { status.textContent = e.message; }
        finally { button.disabled = false; }
      };
    });
  }

  async function load(offset = 0) {
    const current = ++sequence;
    status.textContent = "Loading library…";
    more.disabled = true;
    if (!offset) {
      rows.replaceChildren();
      panel.replaceChildren();
      ++selection;
    }
    const params = new URLSearchParams({ q:filter.elements.q.value, offset });
    if (filter.elements.workspace.value) params.set("workspace_id", filter.elements.workspace.value);
    try {
      const data = await api("/knowledge?" + params);
      if (current !== sequence) return;
      for (const item of data.items) {
        const button = document.createElement("button");
        button.className = "sm-btn knowledge-row";
        button.type = "button";
        button.textContent = `${item.title} · ${item.kind} · ${item.status.replace("_", " ")}`;
        button.onclick = () => read(item.id).catch(e => { status.textContent = e.message; });
        rows.append(button);
      }
      status.textContent = !offset && !data.items.length ? "No library items match this scope and search." : "";
      next = data.next_offset;
      more.hidden = next == null;
    } catch (e) {
      if (current === sequence) status.textContent = e.message;
    } finally {
      if (current === sequence) more.disabled = false;
    }
  }

  filter.onsubmit = event => { event.preventDefault(); load(); };
  filter.elements.workspace.onchange = () => load();
  more.onclick = () => load(next);
  el.querySelector("#knowledge-create").onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const item = await api("/knowledge", { method:"POST", body:{
        ...Object.fromEntries(new FormData(form)), workspace_id:Number(filter.elements.workspace.value) || null,
      } });
      form.reset();
      await load();
      await read(item.id);
    } catch (e) { status.textContent = e.message; }
    finally { button.disabled = false; }
  };
  await load();
}
