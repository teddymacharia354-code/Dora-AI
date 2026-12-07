/* Infrastructure intelligence within Dora's authenticated console. */
(() => {
  const scoped = (account, options = {}) => {
    const query = new URLSearchParams(options);
    if (account.workspace_id != null) query.set("workspace_id", account.workspace_id);
    return query.toString();
  };

  function pathList(result, esc) {
    if (!result) return "";
    const rows = (result.paths || []).map(({ resource, path }) => `
      <li><b>${esc(resource.identifier)}</b> <span class="mut">${esc(resource.kind)}</span>
        <ol class="sm">${path.map((edge) => `<li>
          ${esc(edge.type.replaceAll("_", " ").toLowerCase())}
          · ${esc(edge.evidence.confidence || "unknown")}
          ${edge.evidence.field ? " · " + esc(edge.evidence.field) : ""}
          · ${esc(edge.observed_at)}
        </li>`).join("")}</ol>
      </li>`).join("");
    const freshness = result.freshness === "stale" ? '<p class="warnbox">Some observations are more than 24 hours old.</p>' : "";
    return rows ? `${freshness}<ul class="dii-paths">${rows}</ul>${result.truncated ? '<p class="mut">More paths may exist.</p>' : ""}`
      : freshness + '<p class="mut">No dependency paths were observed in this scope.</p>';
  }

  async function page({ api, esc, view, setTitle }) {
    const route = window.location.hash;
    setTitle("Infrastructure intelligence");
    const result = await api("/dii/accounts");
    if (window.location.hash !== route) return;
    view.innerHTML = `<div class="wrap dii"><h2>Infrastructure intelligence</h2>
      ${!result.enabled ? '<p class="mut">Infrastructure intelligence is disabled for this deployment.</p>' :
        !result.accounts.length ? '<p class="mut">Connect a cloud account to explore infrastructure.</p>' :
        `<div class="row dii-filters"><label for="dii-account">Cloud account</label><select id="dii-account">
          ${result.accounts.map((a) => `<option value="${a.id}">${esc(a.name)} · ${esc(a.provider)}
              ${a.workspace_id ? " · workspace " + a.workspace_id : ""}</option>`).join("")}</select>
          <label for="dii-type">Resource type</label><input id="dii-type" maxlength="100" placeholder="All types">
          <button class="btn" id="dii-filter">Filter</button>
          <label for="dii-region">Discovery region</label><input id="dii-region" maxlength="40">
          <span id="dii-region-hint" class="mut sm"></span>
          <button class="btn" id="dii-discover">Discover</button></div>
          <p id="dii-status" class="mut" role="status"></p>
          <div class="dii-grid"><section class="card"><h3>Resource explorer</h3>
          <div id="dii-resources"></div><button class="btn" id="dii-more" hidden>Load more</button></section>
          <section class="card" id="dii-map"><h3>Dependency map</h3><p class="mut">Select a resource.</p></section></div>`}
      </div>`;
    if (!result.enabled || !result.accounts.length) return;
    const root = view.querySelector(".dii");
    const find = (name) => root.querySelector("#dii-" + name);
    const account = () => result.accounts.find((a) => String(a.id) === find("account").value);
    let cursor = null;
    let request = 0;
    let selection = 0;

    async function inspect(resource) {
      const ticket = ++selection;
      const selected = account();
      const map = find("map");
      map.innerHTML = `<h3>Dependency map</h3><b>${esc(resource.identifier)}</b>
        <p class="mut">${esc(resource.kind)} · ${esc(resource.region)} · Observed ${esc(resource.observed_at)}
          ${resource.freshness === "stale" ? ' · <span class="tag warn">stale</span>' : ""}</p>
        <label for="dii-direction">Direction</label> <select id="dii-direction">
          <option value="downstream">Dependents</option><option value="upstream">Dependencies</option>
        </select><div id="dii-paths" role="status">Loading…</div>
        <div class="dii-note"><label for="dii-note">Your note</label>
          <textarea id="dii-note" rows="2" maxlength="1000" placeholder="Private to you; never sent to a cloud provider."></textarea>
          <div class="row"><button class="btn" id="dii-note-save" type="button">Save note</button>
            <span id="dii-note-status" class="mut sm" role="status"></span></div></div>`;
      const noteStatus = find("note-status");
      try {
        const note = await api(`/dii/accounts/${selected.id}/resources/${resource.key}/note?` + scoped(selected));
        if (ticket === selection) find("note").value = note.note || "";
      } catch {
        if (ticket === selection) noteStatus.textContent = "A saved note could not be loaded.";
      }
      find("note-save").onclick = async () => {
        const box = find("note"), button = find("note-save");
        if (ticket !== selection) return;
        if (!box.value.trim()) { noteStatus.textContent = "Write a note first."; return; }
        button.disabled = true;
        noteStatus.textContent = "Saving…";
        try {
          await api(`/dii/accounts/${selected.id}/resources/${resource.key}/note?` + scoped(selected),
            { method: "PUT", body: { note: box.value.trim() } });
          if (ticket === selection) noteStatus.textContent = "Saved. Only you can read this note.";
        } catch {
          if (ticket === selection) noteStatus.textContent = "The note was not saved.";
        } finally {
          if (ticket === selection) button.disabled = false;
        }
      };
      const render = async () => {
        const direction = find("direction").value;
        const paths = find("paths");
        paths.textContent = "Loading…";
        try {
          const data = await api(`/dii/accounts/${selected.id}/resources/${resource.key}/dependencies?` +
            scoped(selected, { direction }));
          if (ticket === selection && find("direction").value === direction) paths.innerHTML = pathList(data, esc);
        } catch {
          if (ticket === selection) paths.textContent = "Dependencies are unavailable or waiting for projection.";
        }
      };
      find("direction").onchange = render;
      await render();
    }

    async function load(append = false) {
      const ticket = ++request;
      const selected = account();
      const type = find("type").value.trim();
      find("status").textContent = "Loading observations…";
      find("more").disabled = true;
      if (!append) {
        ++selection;
        find("resources").replaceChildren();
        find("map").innerHTML = '<h3>Dependency map</h3><p class="mut">Select a resource.</p>';
      }
      try {
        const data = await api(`/dii/accounts/${selected.id}/resources?` +
          scoped(selected, { after: append ? cursor : "", ...(type ? { kind: type } : {}) }));
        if (ticket !== request) return;
        cursor = data.next;
        find("status").textContent = data.resources.length
          ? "Inventory reflects the most recent observations." : "No observations match this filter.";
        for (const resource of data.resources) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "btn dii-resource";
          button.innerHTML = `${esc(resource.identifier)} <span class="mut">· ${esc(resource.kind)}</span>` +
            (resource.freshness === "stale" ? ' <span class="tag warn">stale</span>' : "");
          button.onclick = () => inspect(resource);
          find("resources").append(button);
        }
        find("more").hidden = !cursor;
      } catch {
        if (ticket === request) find("status").textContent = "Inventory is unavailable.";
      } finally {
        if (ticket === request) find("more").disabled = false;
      }
    }

    const updateRegion = () => {
      const selected = account();
      const aws = selected.provider === "aws";
      find("region").value = aws && selected.region && selected.region !== "global" ? selected.region : "";
      find("region").disabled = !aws;
      find("region-hint").textContent = aws
        ? "Required: one AWS region per discovery."
        : "Optional: discovery covers the whole subscription or project.";
    };
    find("account").onchange = () => {
      updateRegion();
      load();
    };
    updateRegion();
    find("filter").onclick = () => load();
    find("more").onclick = () => load(true);
    find("discover").onclick = async () => {
      const selected = account();
      const region = find("region").value.trim();
      if (selected.provider === "aws" && !region) {
        find("status").textContent = "Enter the AWS region to discover.";
        return;
      }
      const button = find("discover");
      button.disabled = true;
      find("status").textContent = "Reading cloud inventory…";
      try {
        const out = await api(`/dii/accounts/${selected.id}/discover?` + scoped(selected, { region }), { method: "POST" });
        if (selected !== account()) return;
        await load();
        const partial = Object.entries(out.coverage).filter(([, status]) => status === "unavailable_or_partial");
        find("status").textContent = `${out.resources} resources observed.` +
          (partial.length ? ` Partial or unavailable: ${partial.map(([kind]) => kind).join(", ")}.` : "");
      } catch {
        if (selected === account()) find("status").textContent = "Discovery did not complete.";
      } finally { button.disabled = false; }
    };
    await load();
  }

  const IMPACT_STATUS = {
    unresolved: "No observed resource matched this change.",
    ambiguous_identity: "More than one observed resource matched; impact is not guessed.",
    graph_unavailable: "The dependency projection is unavailable.",
    analysis_limit: "Impact analysis reached its bound.",
  };

  function impactPaths(change, esc) {
    const block = (label, result) => {
      if (!result || !(result.paths || []).length) return "";
      return `<p class="sm mut">${esc(label)}</p>${pathList(result, esc)}`;
    };
    return block("Dependents (downstream)", change.downstream) +
      block("Dependencies (upstream)", change.upstream) ||
      '<p class="mut">Impact unknown for this change.</p>';
  }

  async function impact(plan, target, { api, esc }) {
    try {
      const info = await api("/dii/accounts");
      const account = info.accounts.find((entry) => entry.id === plan.account_id);
      if (!account) { target.textContent = "Impact is unavailable for this account."; return; }
      const data = await api(`/dii/plans/${plan.id}/impact?` + scoped(account));
      const notes = [];
      if (data.freshness === "stale") notes.push("Some observations are more than 24 hours old.");
      if (data.truncated) notes.push("Some observations were outside the analysis bound.");
      const empty = data.status === "no_saved_change_targets"
        ? "This plan was saved before impact targets were recorded."
        : "No saved change targets are available.";
      target.innerHTML = `<p class="mut">Based on observed dependencies. Human approval is required.</p>
        ${notes.map((note) => `<p class="warnbox sm">${esc(note)}</p>`).join("")}
        ${data.changes.map((change) => `<details><summary>${esc(change.action)} · ${esc(change.address)}</summary>
          ${change.status === "observed" ? impactPaths(change, esc) :
            `<p class="mut">${esc(IMPACT_STATUS[change.status] || "Impact unknown for this change.")}</p>`}
        </details>`).join("") || `<p class="mut">${esc(empty)}</p>`}
        ${(data.limitations || []).map((line) => `<p class="sm mut">${esc(line)}</p>`).join("")}`;
    } catch { target.textContent = "Impact is unavailable for this plan."; }
  }

  window.DoraDii = { page, impact };
})();
