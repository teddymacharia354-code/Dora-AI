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
          · ${esc(edge.evidence?.confidence || "unknown")}
          ${edge.evidence?.field ? " · " + esc(edge.evidence.field) : ""}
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
      ${!result.enabled ? '<p class="mut">The graph projection worker is disabled for this deployment. Relationship traversal and advanced Impact Analysis are unavailable.</p>' :
        !result.accounts.length ? '<p class="mut">Connect a cloud account to explore infrastructure.</p>' :
        `<div class="row dii-filters"><label for="dii-account">Cloud account</label><select id="dii-account">
          ${result.accounts.map((a) => `<option value="${a.id}">${esc(a.name)} · ${esc(a.provider)}
              ${a.workspace_id ? " · workspace " + a.workspace_id : ""}</option>`).join("")}</select>
          <label for="dii-type">Resource type</label><input id="dii-type" maxlength="100" placeholder="All types">
          <button class="btn" id="dii-filter">Filter</button>
          <label for="dii-region">Discovery region</label><input id="dii-region" maxlength="40">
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
      let depth = 1;
      let traversal = 0;
      map.innerHTML = `<h3>Dependency map</h3><b>${esc(resource.identifier)}</b>
        <p class="mut">${esc(resource.kind)} · ${esc(resource.region)} · Observed ${esc(resource.observed_at)}</p>
        <label for="dii-direction">Direction</label> <select id="dii-direction">
          <option value="downstream">Dependents</option><option value="upstream">Dependencies</option>
        </select><div class="row"><button type="button" class="btn" id="dii-expand">Expand one hop</button>
        <button type="button" class="btn" id="dii-export" disabled>Export evidence</button></div>
        <p class="mut" id="dii-depth"></p><div id="dii-paths" role="status">Loading…</div>`;
      const render = async () => {
        const requestId = ++traversal;
        const direction = find("direction").value;
        const paths = find("paths");
        const expand = find("expand"), exportButton = find("export");
        expand.disabled = exportButton.disabled = true;
        find("depth").textContent = `Loading up to ${depth} ${depth === 1 ? "hop" : "hops"}. Each request returns at most 25 paths.`;
        paths.textContent = "Loading…";
        try {
          const data = await api(`/dii/accounts/${selected.id}/resources/${resource.key}/dependencies?` +
            scoped(selected, { direction, depth, limit:25 }));
          if (ticket !== selection || requestId !== traversal) return;
          paths.innerHTML = pathList(data, esc);
          find("depth").textContent = `Showing up to ${depth} ${depth === 1 ? "hop" : "hops"}.`;
          expand.disabled = depth >= 4 || !data.paths?.length;
          exportButton.disabled = !data.paths?.length;
          exportButton.onclick = () => {
            const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:"application/json"}));
            const link = document.createElement("a");
            link.href = url;
            link.download = "dora-relationship-evidence.json";
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
          };
        } catch {
          if (ticket === selection && requestId === traversal) paths.textContent = "Dependencies are unavailable or waiting for projection.";
        }
      };
      find("direction").onchange = () => { depth = 1; render(); };
      find("expand").onclick = () => { if (depth < 4) { depth += 1; render(); } };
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
          button.textContent = `${resource.identifier} · ${resource.kind}`;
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

    find("account").onchange = () => {
      find("region").value = account().region || "";
      load();
    };
    find("region").value = account().region || "";
    find("filter").onclick = () => load();
    find("more").onclick = () => load(true);
    find("discover").onclick = async () => {
      const selected = account();
      const region = find("region").value.trim();
      if (!region) { find("status").textContent = "Enter a discovery region."; return; }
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

  async function impact(plan, target, { api, esc }) {
    try {
      const info = await api("/dii/accounts");
      const account = info.accounts.find((entry) => entry.id === plan.account_id);
      if (!account) { target.textContent = "Impact is unavailable for this account."; return; }
      const data = await api(`/dii/plans/${plan.id}/impact?` + scoped(account));
      target.innerHTML = `<p class="mut">Based on observed dependencies. Human approval is required.</p>
        ${data.changes.map((change) => `<details><summary>${esc(change.action)} · ${esc(change.address)}</summary>
          ${change.status === "observed" ? pathList(change.downstream, esc) : '<p class="mut">Impact unknown for this change.</p>'}
        </details>`).join("") || '<p class="mut">No saved change targets are available.</p>'}`;
    } catch { target.textContent = "Impact is unavailable for this plan."; }
  }

  window.DoraDii = { page, impact };
})();
