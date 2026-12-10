export async function inventory(el, { api, esc }) {
  const initial = await api("/resource-inventory");
  el.innerHTML = `<h1>Resource Explorer</h1>
    <p class="mut">Resources recorded by Dora during infrastructure work.</p>
    <p><a href="/static/console.html#/clouds">Cloud accounts</a> ·
      <a href="/static/console.html#/infrastructure">Relationships and graph availability</a></p>
    <form class="card resource-filters">
      <label>Search <input class="f" name="q" maxlength="100" type="search"></label>
      <label>Provider <select class="f" name="provider"><option value="">All</option><option value="aws">AWS</option>
        <option value="azure">Azure</option><option value="gcp">Google Cloud</option></select></label>
      <label>Account <select class="f" name="account_id"><option value="">All accessible accounts</option>
        ${initial.accounts.map(account => `<option value="${esc(account.id)}">${esc(account.name)}</option>`).join("")}
      </select></label>
      <label>Region <input class="f" name="region" maxlength="40"></label>
      <label>Resource type <input class="f" name="kind" maxlength="100"></label>
      <label>Sort <select class="f" name="sort"><option value="newest">Newest recorded</option>
        <option value="oldest">Oldest recorded</option><option value="name">Name</option>
        <option value="type">Resource type</option></select></label>
      <button class="sm-btn">Apply filters</button>
    </form>
    <p role="status"></p><div id="inventory-rows"></div><div class="row">
      <button type="button" class="sm-btn" data-prev>Previous page</button>
      <button type="button" class="sm-btn" data-next>Next page</button></div>`;
  const form = el.querySelector("form");
  const status = el.querySelector("[role=status]");
  const rows = el.querySelector("#inventory-rows");
  const previous = el.querySelector("[data-prev]");
  const next = el.querySelector("[data-next]");
  let page = 1;
  let sequence = 0;

  function render(data) {
    rows.innerHTML = data.items.map(row => `<article class="card">
      <h2><a href="#/resources/${esc(row.id)}">${esc(row.name)}</a></h2>
      <p class="mut">${esc(row.type)} · ${esc(row.provider)} · ${esc(row.account_name)} · ${esc(row.region || "Region unknown")}</p>
      <p class="sm">Recorded ${esc(new Date(row.recorded_at).toLocaleString())}</p></article>`).join("");
    previous.disabled = page === 1;
    next.disabled = !data.has_more;
    status.textContent = data.items.length ? "Page " + page : "No recorded resources match these filters.";
  }

  async function load(target) {
    const request = ++sequence;
    const params = new URLSearchParams({ page:target });
    for (const [key, value] of new FormData(form)) {
      if (value.trim()) params.set(key, value.trim());
    }
    status.textContent = "Loading resources…";
    try {
      const data = await api("/resource-inventory?" + params);
      if (request === sequence) { page = target; render(data); }
    } catch (e) {
      if (request === sequence) status.textContent = e.message;
    }
  }
  form.onsubmit = event => { event.preventDefault(); load(1); };
  previous.onclick = () => load(page - 1);
  next.onclick = () => load(page + 1);
  render(initial);
}

export async function resource(el, ident, { api, esc, ask }) {
  const row = await api("/resource-inventory/" + ident);
  el.innerHTML = `<a href="#/resources">Back to Resource Explorer</a><h1>${esc(row.name)}</h1>
    <dl class="card"><dt>Resource type</dt><dd>${esc(row.type)}</dd><dt>Identifier</dt>
    <dd>${esc(row.identifier || "Unavailable")}</dd><dt>Cloud account</dt><dd>${esc(row.account_name)}</dd>
    <dt>Provider</dt><dd>${esc(row.provider)}</dd>
    <dt>Region</dt><dd>${esc(row.region || "Unknown")}</dd><dt>Recorded</dt>
    <dd>${esc(new Date(row.recorded_at).toLocaleString())}</dd></dl>
    <p class="mut">Source: ${esc(row.source)}. Live status and configuration are unknown.</p>
    ${row.conversation_id ? `<a href="#/chat/${esc(row.conversation_id)}">Open originating conversation</a>` : ""}
    <p><a href="/static/console.html#/infrastructure">Explore available relationship evidence</a></p>
    <button type="button" class="sm-btn p" data-ask>Ask Dora about this resource</button><p role="status"></p>`;
  const button = el.querySelector("[data-ask]");
  button.onclick = async () => {
    button.disabled = true;
    try { await ask(row); }
    catch (e) { el.querySelector("[role=status]").textContent = e.message; }
    finally { button.disabled = false; }
  };
}
