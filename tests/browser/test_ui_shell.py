"""Browser tests for the app shell: navigation, history, the mobile drawer, the desktop sidebar, interaction styles,
the theme control and the workspace snapshots page. See conftest.py for what is real and what is simulated.

Run: DORA_BROWSER_TESTS=1 python -m pytest tests/browser/test_ui_shell.py -v
"""
import json
import pathlib
import re

import pytest

from test_hybrid_browser import api_get, open_app, seed_chat

EN = json.loads((pathlib.Path(__file__).resolve().parents[2] / "app" / "static" / "locales" / "en.json").read_text(encoding="utf-8"))


def raw_keys(text):
    """Translation keys that leaked into the page untranslated (e.g. "offline.no_snapshot")."""
    return [k for k in re.findall(r"\b[a-z]+\.[a-z_0-9]{3,}\b", text) if k in EN]

ROUTES = {
    "projects": "Projects", "library": "Library", "files": "Files", "resources": "Resource Explorer", "operations": "Operations", "memories": "Memories", "explore": "Explore", "plans": "Plans",
    "settings": "Settings", "settings/accounts": None, "settings/integrations": "Connected apps",
    "settings/appearance": "Appearance & language", "settings/snapshots": "Workspace snapshots",
    "settings/activity": None,
}


def errors_of(pg):
    pg.page_errors = []
    pg.on("pageerror", lambda e: pg.page_errors.append(str(e)))
    return pg


def wait_page(pg):
    """A page has finished rendering when its loading state is gone and it shows a heading or an error card."""
    pg.wait_for_function("() => { const p = document.querySelector('#pg'); return p && !p.querySelector('.pstate') && p.querySelector('h1'); }",
                         timeout=20000)


def test_every_destination_renders_its_page(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    for route, title in ROUTES.items():
        pg.evaluate(f"location.hash = '#/{route}'")
        wait_page(pg)
        h1 = pg.locator("#pg h1").first.inner_text()
        if title:
            assert h1 == title, (route, h1)
        # The diagnostics event log lists internal event names (e.g. snapshot.restored), which are not UI text.
        body = pg.evaluate("(() => { const v = document.querySelector('#view').cloneNode(true); v.querySelectorAll('table.ev').forEach(e => e.remove()); return v.innerText; })()")
        assert "couldn't be loaded" not in body, (route, body[:300])
        assert raw_keys(body) == [], (route, raw_keys(body))
        assert pg.locator("#apptitle").inner_text().strip(), route
        if route.startswith("settings/"):
            assert pg.locator("#crumb").is_visible(), route
    assert pg.page_errors == []


def test_sidebar_items_navigate_and_mark_active(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    assert pg.get_attribute("#workspaceMenu", "aria-expanded") == "false"
    pg.click("#workspaceMenu")
    for k in ["projects", "library", "files", "memories", "explore", "resources", "operations", "settings"]:
        pg.click(f'#items .it[data-k="{k}"]')
        pg.wait_for_function(f"location.hash === '#/{k}'")
        wait_page(pg)
        assert pg.locator(f'#items .it[data-k="{k}"]').get_attribute("aria-current") == "page"
        assert pg.locator("#items .it.on").count() == 1
    pg.click('#items .it[data-k="chat"]')
    pg.wait_for_selector("#in")
    assert pg.page_errors == []


def test_back_forward_and_alias_redirects(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    pg.evaluate("location.hash = '#/library'")
    wait_page(pg)
    pg.evaluate("location.hash = '#/settings'")
    wait_page(pg)
    pg.click('[data-route="settings/appearance"]')
    pg.wait_for_function("location.hash === '#/settings/appearance'")
    wait_page(pg)
    pg.go_back()
    pg.wait_for_function("location.hash === '#/settings'")
    wait_page(pg)
    assert pg.locator("#pg h1").inner_text() == "Settings"
    pg.go_back()
    pg.wait_for_function("location.hash === '#/library'")
    wait_page(pg)
    assert pg.locator("#pg h1").inner_text() == "Library"
    pg.go_forward()
    pg.wait_for_function("location.hash === '#/settings'")
    wait_page(pg)
    # Public aliases redirect in place so Back does not bounce through the old address.
    pg.evaluate("location.hash = '#/appearance'")
    pg.wait_for_function("location.hash === '#/settings/appearance'")
    wait_page(pg)
    pg.go_back()
    pg.wait_for_function("location.hash === '#/settings'")
    assert pg.page_errors == []


def test_customer_navigation_to_infrastructure_and_diagnostics_are_guarded(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    pg.click("#workspaceMenu")
    pg.locator('[data-k="intelligence"]').click()
    pg.wait_for_url("**/infrastructure#/infrastructure")
    pg.get_by_role("heading", name="Infrastructure Intelligence").wait_for()
    pg.reload()
    pg.get_by_role("heading", name="Infrastructure Intelligence").wait_for()
    pg.goto(user["base"] + "/#/settings/diagnostics")
    pg.wait_for_url("**/#/settings")
    pg.get_by_role("heading", name="Settings", exact=True).wait_for()
    assert not pg.locator('[data-route="settings/diagnostics"]').count()
    assert pg.page_errors == []


def test_mobile_drawer(make_page, user, browser):
    ctx = browser.new_context(viewport={"width": 360, "height": 740}, has_touch=True, is_mobile=True, service_workers="block")
    pg = errors_of(make_page(context=ctx))
    open_app(pg, user)
    side = pg.locator("#side")
    assert not side.is_visible() or side.bounding_box()["x"] + side.bounding_box()["width"] <= 0
    assert pg.evaluate("document.querySelector('#side').inert") is True
    pg.tap("#workspaceMenu")
    pg.wait_for_function("document.body.classList.contains('drawer-open')")
    pg.wait_for_timeout(350)  # slide-in transition
    box = side.bounding_box()
    assert side.is_visible() and box["x"] >= -1 and box["width"] <= 360, box
    assert pg.locator("#drawerScrim").is_visible()
    assert pg.get_attribute("#workspaceMenu", "aria-expanded") == "true"
    pg.keyboard.press("Escape")
    pg.wait_for_function("!document.body.classList.contains('drawer-open')")
    pg.tap("#workspaceMenu")
    pg.wait_for_function("document.body.classList.contains('drawer-open')")
    pg.wait_for_timeout(350)
    pg.mouse.click(350, 400)  # the scrim, beside the drawer
    pg.wait_for_function("!document.body.classList.contains('drawer-open')")
    pg.tap("#workspaceMenu")
    pg.wait_for_timeout(350)
    pg.tap('#items .it[data-k="library"]')
    pg.wait_for_function("location.hash === '#/library' && !document.body.classList.contains('drawer-open')")
    wait_page(pg)
    # No horizontal overflow on a small phone.
    assert pg.evaluate("document.documentElement.scrollWidth") <= 360
    assert pg.page_errors == []


def test_desktop_sidebar_collapse_persists(make_page, user, browser):
    ctx = browser.new_context(viewport={"width": 1366, "height": 768}, service_workers="block")
    pg = errors_of(make_page(context=ctx))
    open_app(pg, user)
    assert pg.get_attribute("#workspaceMenu", "aria-expanded") == "false"
    pg.click("#workspaceMenu")
    pg.wait_for_function("!document.body.classList.contains('side-collapsed')")
    pg.click("#workspaceMenu")
    pg.wait_for_function("document.body.classList.contains('side-collapsed')")
    assert pg.evaluate("localStorage.dora_side") == "0"
    pg.reload()
    pg.wait_for_selector("#in")
    assert pg.evaluate("document.body.classList.contains('side-collapsed')")
    assert pg.get_attribute("#workspaceMenu", "aria-expanded") == "false"
    pg.click("#workspaceMenu")
    pg.wait_for_function("!document.body.classList.contains('side-collapsed')")
    assert pg.evaluate("localStorage.dora_side") == "1"
    assert pg.page_errors == []


def test_interaction_styles_no_tap_glow_but_keyboard_focus(make_page, user):
    pg = make_page()
    open_app(pg, user)
    tap = pg.evaluate("getComputedStyle(document.querySelector('#newb')).webkitTapHighlightColor")
    assert tap in ("rgba(0, 0, 0, 0)", "transparent"), tap
    # Mouse focus: no ring. Keyboard focus: a visible ring.
    pg.click("#newb")
    pg.wait_for_selector("#in")
    pg.focus("#workspaceMenu")
    pg.keyboard.press("Tab")
    pg.keyboard.press("Shift+Tab")
    ring = pg.evaluate("(() => { const s = getComputedStyle(document.activeElement); return [document.activeElement.id, s.outlineStyle, s.outlineWidth]; })()")
    assert ring[1] != "none" and ring[2] != "0px", ring


def test_theme_control(make_page, user):
    pg = make_page()
    open_app(pg, user)
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    pg.evaluate("location.hash = '#/settings/appearance'")
    wait_page(pg)
    pg.click('[data-theme-choice="light"]')
    pg.wait_for_function("document.documentElement.dataset.theme === 'light'")
    assert pg.get_attribute('[data-theme-choice="light"]', "aria-pressed") == "true"
    bg = pg.evaluate("getComputedStyle(document.body).backgroundColor")
    pg.reload()
    pg.wait_for_selector("#pg h1")
    assert pg.evaluate("document.documentElement.dataset.theme") == "light"
    pg.click('[data-theme-choice="dark"]')
    pg.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    assert pg.evaluate("getComputedStyle(document.body).backgroundColor") != bg


def test_snapshots_page_shows_the_real_server_copy_and_restores_it(make_page, user, browser):
    seed_chat(user)
    pg = make_page()
    open_app(pg, user)
    pg.wait_for_function("DoraHybrid.Snapshots.state().uploaded_at", timeout=30000)
    listed = api_get(user, "/api/hybrid/snapshots")["items"]
    assert len(listed) == 1 and listed[0]["readable"] is True
    # A new device: empty storage, and taking a snapshot there is blocked so the page must show the server's copy.
    ctx = browser.new_context(service_workers="block")
    ctx.route("**/api/hybrid/snapshot", lambda r: r.abort())
    pg2 = errors_of(make_page(context=ctx))
    pg2.goto(user["base"] + "/#/settings/snapshots")
    pg2.wait_for_selector("#snsync", timeout=20000)
    pg2.wait_for_function("document.querySelector('#snsync').dataset.sync !== 'unknown'", timeout=20000)
    srv = pg2.locator("#snserver").inner_text()
    assert listed[0]["content_hash"][:12] in srv
    assert "Server database" in srv and "Readable" in srv  # S3_BUCKET is empty in tests, so the copy is in the DB
    assert pg2.locator("#snsync").get_attribute("data-sync") in ("local_missing", "server_newer")
    assert "no copy yet" in pg2.locator("#sndevice").inner_text()
    pg2.click("#snrestore")
    pg2.wait_for_function("document.querySelector('#snsync') && document.querySelector('#snsync').dataset.sync === 'in_sync'", timeout=20000)
    assert listed[0]["content_hash"][:12] in pg2.locator("#sndevice").inner_text()
    assert "now this device's offline copy" in pg2.locator("#pg").inner_text()
    local = pg2.evaluate("DoraHybrid.Snapshots.local().then(l => l.current && l.current.content_hash)")
    assert local == listed[0]["content_hash"]
    assert pg2.page_errors == []


def test_snapshots_page_reports_an_unreadable_server_copy(make_page, user):
    """The server's read-back error is shown with its code; nothing is invented to fill the gap."""
    pg = make_page()

    def unreadable(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"storage": "s3", "table_ready": True, "items": [{
            "stored_at": "2026-11-20T10:00:00Z", "taken_at": "2026-11-20T09:59:58Z", "location": "s3", "size": 12350, "reason": "first",
            "content_hash": "abcdef0123456789", "readable": False, "error": "snapshot_unreadable", "detail": "InvalidToken", "summary": None}]}))
    pg.context.route("**/api/hybrid/snapshots", unreadable)
    open_app(pg, user)
    pg.evaluate("location.hash = '#/settings/snapshots'")
    pg.wait_for_function("document.querySelector('#snsync') && document.querySelector('#snsync').dataset.sync === 'server_unreadable'", timeout=20000)
    txt = pg.locator("#snserver").inner_text()
    assert "Amazon S3" in txt and "12.1 KB" in txt and "First snapshot" in txt and "Can't be read" in txt
    assert pg.locator("#snrestore").count() == 0  # nothing to restore from an unreadable copy


@pytest.mark.parametrize("w,h", [(360, 740), (412, 915), (768, 1024), (1366, 768), (1920, 1080)])
def test_no_horizontal_overflow(make_page, user, browser, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h}, service_workers="block", has_touch=w < 1024, is_mobile=w < 1024)
    pg = errors_of(make_page(context=ctx))
    open_app(pg, user)
    for r in ["chat", "settings", "settings/snapshots", "settings/accounts", "explore"]:
        pg.evaluate(f"location.hash = '#/{r}'")
        if r == "chat":
            pg.wait_for_selector("#in")
        else:
            wait_page(pg)
        assert pg.evaluate("document.documentElement.scrollWidth") <= w, (r, w)
    assert pg.page_errors == []


def test_dialogs_close_on_escape_and_navigation(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    pg.click("#plus")
    pg.wait_for_selector(".mask .modal")
    pg.keyboard.press("Escape")
    pg.wait_for_function("!document.querySelector('.mask')")
    pg.click("#plus")
    pg.wait_for_selector(".mask .modal")
    pg.evaluate("location.hash = '#/settings'")
    wait_page(pg)
    assert pg.locator(".mask").count() == 0
    assert pg.page_errors == []


def test_create_project_and_publish_private_library_item(make_page, user):
    pg = errors_of(make_page())
    open_app(pg, user)
    pg.evaluate("location.hash = '#/projects'")
    wait_page(pg)
    pg.get_by_text("New project", exact=True).click()
    pg.locator('#project-create [name="name"]').fill("Engineering work")
    pg.get_by_role("button", name="Create in selected scope").click()
    pg.get_by_role("heading", name="Engineering work").wait_for()

    pg.evaluate("location.hash = '#/library'")
    wait_page(pg)
    pg.get_by_text("New library item", exact=True).click()
    pg.locator('#knowledge-create [name="title"]').fill("Synthetic runbook")
    pg.locator('#knowledge-create [name="content"]').fill("Review the plan and its warnings.")
    pg.get_by_role("button", name="Save draft in selected scope").click()
    pg.get_by_role("button", name="Submit for review").click()
    pg.get_by_role("button", name="Publish", exact=True).click()
    pg.locator("#knowledge-detail").get_by_text("Document · published · Revision 1").wait_for()
    assert pg.page_errors == []


def test_relationship_tree_expands_only_on_request_and_shows_evidence(make_page, user):
    pg = errors_of(make_page())
    url = user["base"] + "/static/console.html#/infrastructure"
    pg.goto(url)
    pg.get_by_text("The graph projection worker is disabled", exact=False).wait_for()
    root = {"key": "a", "identifier": "test-instance", "kind": "instance", "region": "test-region",
            "observed_at": "2026-01-01T00:00:00Z"}
    item = {**root, "key": "b", "identifier": "test-volume", "kind": "volume"}
    edge = {"from": "a", "to": "b", "type": "ATTACHED_TO", "observed_at": root["observed_at"],
            "freshness": "stale", "evidence": {"confidence": "confirmed", "source": "aws", "field": "volumeId"}}
    pg.route("**/api/dii/accounts", lambda route: route.fulfill(json={"enabled": True, "accounts": [
        {"id": 1, "name": "Synthetic graph", "provider": "aws", "region": "test-region"}]}))
    pg.route("**/api/dii/accounts/1/resources?*", lambda route: route.fulfill(json={"resources": [root], "next": None}))
    pg.route("**/api/dii/accounts/1/overview*", lambda route: route.fulfill(json={
        "resources": 1, "types": {"instance": 1}, "relationships": 1, "last_discovery": root["observed_at"],
        "worker_active": True, "can_discover": True, "coverage": {"instance": "bounded_observation"},
    }))
    requests = []

    def dependencies(route):
        requests.append(route.request.url)
        route.fulfill(json={"resource": root, "paths": [{"resource": item, "path": [edge]}], "freshness": "stale"})

    pg.route("**/api/dii/accounts/1/resources/a/dependencies?*", dependencies)
    pg.route("**/api/dii/accounts/1/resources/a/impact*", lambda route: route.fulfill(json={
        "resource": root, "paths": [{"resource": item, "path": [edge]}], "freshness": "stale", "direct": 1, "indirect": 0,
    }))
    pg.reload()
    pg.get_by_role("button", name="test-instance · instance").click()
    pg.locator(".dii-edge summary").click()
    pg.get_by_text("volumeId", exact=True).wait_for()
    assert len(requests) == 1 and "depth=1" in requests[0]
    pg.get_by_role("button", name="Expand one hop").click()
    pg.get_by_text("Showing up to 2 hops.").wait_for()
    assert len(requests) == 2 and "depth=2" in requests[1]
    pg.get_by_role("button", name="Assess change impact").click()
    pg.get_by_text("1 direct and 0 indirect dependents", exact=False).wait_for()
    assert pg.page_errors == []
