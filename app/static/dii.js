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

  function relationshipTree(result, esc) {
    const nodes = new Map([[result.resource.key, { resource: result.resource, children: [] }]]);
    for (const item of result.paths) {
      const edge = item.path.at(-1);
      if (edge) nodes.set(edge.to, { resource: item.resource, edge, children: [] });
    }
    for (const node of nodes.values()) {
      if (node.edge) nodes.get(node.edge.from)?.children.push(node);
    }
    function branch(node) {
      const edge = node.edge;
      const evidence = edge?.evidence || {};
      const classification = evidence.confidence === "confirmed" ? "Observed" :
        evidence.confidence === "inferred" ? "Inferred" : "Unclassified";
      const label = `${esc(node.resource.identifier)} <span class="mut">${esc(node.resource.kind)}</span>`;
      return `<li>${edge ? `<details class="dii-edge" data-evidence="${classification.toLowerCase()}"><summary>${label}
        <span class="tag">${classification}</span></summary><dl>
        <dt>Relationship</dt><dd>${esc(edge.type.replaceAll("_", " "))}</dd>
        <dt>Connected resources</dt><dd>${esc(nodes.get(edge.from)?.resource.identifier || "Unavailable")}
          · ${esc(node.resource.identifier)}</dd>
        <dt>Source</dt><dd>${esc(evidence.source || "Unavailable")}</dd>
        <dt>Method</dt><dd>${esc(evidence.method || "Unavailable")}</dd>
        <dt>Evidence field</dt><dd>${esc(evidence.field || "Unavailable")}</dd>
        <dt>Observed at</dt><dd>${esc(edge.observed_at)}</dd>
        <dt>Freshness</dt><dd>${edge.freshness === "stale" ? "Stale" : "Recent observation"}</dd>
        <dt>Evidence version</dt><dd>${esc(evidence.version ?? "Unavailable")}</dd>
        </dl><button class="btn" type="button" data-resource-key="${esc(node.resource.key)}">Explore this resource</button></details>` : `<b>${label}</b>`}
        ${node.children.length ? `<ul>${node.children.map(branch).join("")}</ul>` : ""}</li>`;
    }
    const freshness = result.freshness === "stale" ? '<p class="warnbox">Some observations are more than 24 hours old.</p>' : "";
    return freshness + (result.paths.length
      ? `<ul class="dii-tree" aria-label="Dependency tree">${branch(nodes.get(result.resource.key))}</ul>`
        + (result.truncated ? '<p class="mut">The displayed tree reached the traversal limit. Other relationships may exist.</p>' : "")
      : '<p class="mut">No dependency paths were observed in this scope.</p>');
  }

  async function page({ api, esc, view, setTitle }) {
    const route = window.location.hash;
    setTitle("Infrastructure intelligence");
    const result = await api("/dii/accounts");
    if (window.location.hash !== route) return;
    view.innerHTML = `<div class="wrap dii"><h1>Infrastructure Intelligence</h1>
      <p class="lead">See how your cloud resources are connected with Neo4j Relate. Review evidence and potential impact before approving a change.</p>
      ${!result.enabled ? '<p class="mut">The graph projection worker is disabled for this deployment. Relationship traversal and advanced Impact Analysis are unavailable.</p>' :
        !result.accounts.length ? '<p class="mut">No verified cloud account is available in this organization.</p><a class="btn" href="#/clouds">Open connected clouds</a>' :
        `<div class="row dii-filters"><label for="dii-account">Cloud account</label><select id="dii-account">
          ${result.accounts.map((a) => `<option value="${a.id}">${esc(a.name)} · ${esc(a.provider)}
              ${a.workspace_id ? " · workspace " + a.workspace_id : ""}</option>`).join("")}</select>
          <label for="dii-search">Resource search</label><input id="dii-search" type="search" maxlength="100" placeholder="Provider resource ID">
          <label for="dii-type">Resource type</label><select id="dii-type"><option value="">All types</option></select>
          <button class="btn" id="dii-filter">Filter</button>
          <label for="dii-region">Discovery region</label><input id="dii-region" maxlength="40">
          <span id="dii-region-hint" class="mut sm"></span>
          <button class="btn" id="dii-discover">Discover</button></div>
          <p id="dii-status" class="mut" role="status"></p>
          <section class="card" id="dii-overview" aria-label="Discovery overview">Loading discovery overview…</section>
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

    async function overview() {
      const selected = account();
      const target = find("overview");
      try {
        const info = await api(`/dii/accounts/${selected.id}/overview?` + scoped(selected));
        if (selected !== account() || !target.isConnected) return;
        const coverage = Object.entries(info.coverage || {});
        target.innerHTML = `<h3>Discovery overview</h3>
          <p><b>${esc(selected.name)}</b> · ${esc(selected.provider.toUpperCase())} · ${info.resources} observed resources · ${info.relationships} observed relationships</p>
          <p class="mut">${info.last_discovery ? `Last discovery ${esc(new Date(info.last_discovery).toLocaleString())} · ${esc(info.region || "Unknown region")}` : "Discovery has not run for this account."}
            · ${info.worker_active ? "Projection worker online" : "Projection worker status unavailable"}</p>
          ${coverage.length ? `<details><summary>Discovery coverage</summary><ul>${coverage.map(([kind, state]) =>
            `<li>${esc(kind)} · ${info.types[kind] || 0} · ${state === "bounded_observation" ? "Observed within discovery limits" : "Incomplete or unavailable"}</li>`).join("")}</ul></details>` : ""}`;
        const type = find("type");
        const currentType = type.value;
        type.innerHTML = '<option value="">All types</option>' + Object.keys(info.types).map(kind =>
          `<option value="${esc(kind)}">${esc(kind)} (${info.types[kind]})</option>`).join("");
        if (currentType in info.types) type.value = currentType;
        find("discover").hidden = !info.can_discover;
      } catch {
        if (selected === account()) target.textContent = "Discovery overview is temporarily unavailable.";
      }
    }

    async function inspect(resource) {
      const ticket = ++selection;
      const selected = account();
      const map = find("map");
      let depth = 1;
      let traversal = 0;
      map.innerHTML = `<h3>Dependency map</h3><b>${esc(resource.identifier)}</b>
        <p class="mut">${esc(resource.kind)} · ${esc(resource.region)} · Observed ${esc(resource.observed_at)}
          ${resource.freshness === "stale" ? ' · <span class="tag warn">stale</span>' : ""}</p>
        <label for="dii-direction">Direction</label> <select id="dii-direction">
          <option value="downstream">Dependents</option><option value="upstream">Dependencies</option>
        </select><div class="row"><button type="button" class="btn" id="dii-expand">Expand one hop</button>
        <button type="button" class="btn" id="dii-impact">Assess change impact</button>
        <button type="button" class="btn" id="dii-ask">Ask Dora</button>
        <button type="button" class="btn" id="dii-export" disabled>Export evidence</button></div>
        <p class="mut" id="dii-depth"></p><div id="dii-paths" role="status">Loading…</div>
        <div class="dii-note"><label for="dii-note">Your note</label>
          <textarea id="dii-note" rows="2" maxlength="1000" disabled placeholder="Private to you; never sent to a cloud provider."></textarea>
          <div class="row"><button class="btn" id="dii-note-save" type="button" disabled>Save note</button>
            <span id="dii-note-status" class="mut sm" role="status"></span></div></div>`;
      const noteStatus = find("note-status");
      const noteBox = find("note");
      const noteSave = find("note-save");
      const notePath = `/dii/accounts/${selected.id}/resources/${resource.key}/note?` + scoped(selected);
      api(notePath).then(note => {
        if (ticket !== selection) return;
        noteBox.value = note.note || "";
        noteBox.disabled = noteSave.disabled = false;
      }).catch(() => {
        if (ticket === selection) noteStatus.textContent = "A saved note could not be loaded.";
      });
      noteSave.onclick = async () => {
        if (ticket !== selection) return;
        if (!noteBox.value.trim()) { noteStatus.textContent = "Write a note first."; return; }
        noteSave.disabled = true;
        noteStatus.textContent = "Saving…";
        try {
          await api(notePath,
            { method: "PUT", body: { note: noteBox.value.trim() } });
          if (ticket === selection) noteStatus.textContent = "Saved. Only you can read this note.";
        } catch {
          if (ticket === selection) noteStatus.textContent = "The note was not saved.";
        } finally {
          if (ticket === selection) noteSave.disabled = false;
        }
      };
      const render = async (impact = false) => {
        const requestId = ++traversal;
        const direction = find("direction").value;
        const paths = find("paths");
        const expand = find("expand"), exportButton = find("export");
        expand.disabled = exportButton.disabled = true;
        find("depth").textContent = impact ? "Checking downstream dependency paths…" :
          `Loading up to ${depth} ${depth === 1 ? "hop" : "hops"}. Each request returns at most 25 paths.`;
        paths.textContent = "Loading…";
        try {
          const data = await api(`/dii/accounts/${selected.id}/resources/${resource.key}/${impact ? "impact" : "dependencies"}?` +
            scoped(selected, impact ? {} : { direction, depth, limit:25 }));
          if (ticket !== selection || requestId !== traversal) return;
          paths.innerHTML = relationshipTree(data, esc);
          find("depth").textContent = impact ?
            `${data.direct} direct and ${data.indirect} indirect dependents within four hops. These are observed paths and indicate potential impact.` :
            `Showing up to ${depth} ${depth === 1 ? "hop" : "hops"}.`;
          expand.disabled = impact || depth >= 4 || !data.paths?.length;
          for (const button of paths.querySelectorAll("[data-resource-key]")) {
            button.onclick = () => {
              const match = data.paths.find(item => item.resource.key === button.dataset.resourceKey);
              if (match) inspect(match.resource);
            };
          }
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
      find("impact").onclick = () => render(true);
      find("ask").onclick = async () => {
        const button = find("ask");
        button.disabled = true;
        try {
          const chat = await api("/chats", { method:"POST", body:{force_new:true, account_id:selected.id,
            workspace_id:selected.workspace_id, ...(resource.region === "global" ? {} : {region:resource.region})} });
          if (ticket !== selection) return;
          sessionStorage.setItem("dora_graph_question", JSON.stringify({chat:chat.id,
            text:`What depends on ${resource.identifier}? Use the observed graph for resource key ${resource.key}. Cite the relationship evidence, observation time and any uncertainty.`}));
          location.assign("/#/chat/" + chat.id);
        } catch { if (ticket === selection) find("depth").textContent = "A chat could not be opened for this account."; }
        finally { button.disabled = false; }
      };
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
          scoped(selected, { after: append ? cursor : "", ...(type ? { kind: type } : {}), q:find("search").value.trim() }));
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
      find("type").value = "";
      find("overview").textContent = "Loading discovery overview…";
      overview();
      load();
    };
    updateRegion();
    find("filter").onclick = () => load();
    find("search").onkeydown = event => { if (event.key === "Enter") load(); };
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
      find("status").textContent = "Reading supported inventory categories from the cloud provider. Relationship projection follows discovery.";
      try {
        const out = await api(`/dii/accounts/${selected.id}/discover?` + scoped(selected, { region }), { method: "POST" });
        if (selected !== account()) return;
        await Promise.all([load(), overview()]);
        if (selected !== account()) return;
        const partial = Object.entries(out.coverage).filter(([, status]) => status === "unavailable_or_partial");
        find("status").textContent = `${out.resources} resources and ${out.relationships} relationships observed.` +
          (partial.length ? ` Partial or unavailable: ${partial.map(([kind]) => kind).join(", ")}.` : "");
      } catch (error) {
        if (selected === account()) find("status").textContent = error.status === 409 ?
          (typeof error.detail === "string" ? error.detail : "Discovery could not start. Refresh the account and try again.") :
          "Discovery did not complete. Check the region and connected account’s read permissions.";
      } finally { button.disabled = false; }
    };
    await Promise.all([load(), overview()]);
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
