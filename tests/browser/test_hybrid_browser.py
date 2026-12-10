"""Browser tests for the hybrid client. See conftest.py for what is real and what is simulated.

Run: DORA_BROWSER_TESTS=1 python -m pytest tests/browser -v
"""
import json
import os
import tempfile
import time
import urllib.request

import pytest

FAST, DEEP = "gemini-3.5-flash-lite", "gemini-3.8-flash"


# ---------- helpers ----------
def open_app(pg, user, lang=None):
    pg.goto(user["base"] + "/")
    if lang:
        pg.evaluate(f"localStorage.dora_lang = {json.dumps(lang)}")
        pg.reload()
    pg.wait_for_selector("#in", timeout=20000)
    pg.wait_for_function("window.DoraHybrid && DoraHybrid.diagnostics().aiReady", timeout=20000)


def send(pg, text, timeout=30000):
    n = pg.locator(".dora").count()
    pg.fill("#in", text)
    pg.click("#send")
    pg.wait_for_function(
        f"""() => {{ const d = document.querySelectorAll('.dora'); const s = document.querySelector('#send');
                     return d.length > {n} && !d[d.length-1].querySelector('.spin') && s && !s.classList.contains('stop'); }}""",
        timeout=timeout)
    return pg.locator(".dora").last.inner_text()


def nano(pg):
    return pg.evaluate("window.__nano")


def seed_chat(user):
    """Synthetic chat so the workspace has 'meaningful' state and a snapshot is stored."""
    req = urllib.request.Request(user["base"] + "/api/hybrid/offline/sync", method="POST",
                                 data=json.dumps({"conversation_id": None, "turns": [
                                     {"id": "seed-0001", "user_text": "what runs in project photo-site?",
                                      "reply": "photo-site web server is running", "source": "on_device"}]}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + user["token"]})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def api_get(user, path):
    req = urllib.request.Request(user["base"] + path, headers={"Authorization": "Bearer " + user["token"]})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def go_offline(pg):
    pg.context.set_offline(True)
    pg.wait_for_function("!DoraHybrid.isOnline()", timeout=5000)


def opts(lang):
    return {"expectedInputs": [{"type": "text", "languages": sorted({"en", lang}, key=lambda x: x != "en")}],
            "expectedOutputs": [{"type": "text", "languages": [lang]}]}


# ---------- Nano availability and language handling ----------
@pytest.mark.parametrize("lang,text", [
    ("en", "what is running in my project right now?"),
    ("es", "hola quiero ver los servidores para mi proyecto"),
    ("ja", "私のプロジェクトでは今何が動いていますか？"),
    ("de", "bitte zeige mir die server und das netzwerk"),
    ("fr", "bonjour je veux voir les serveurs dans mon projet"),
])
def test_nano_gets_exact_language_options(make_page, user, lang, text):
    pg = make_page(nano={"state": "available"})
    open_app(pg, user)
    go_offline(pg)
    reply = send(pg, text)
    assert f"[{lang}] web is running" in reply
    n = nano(pg)
    assert opts(lang) in n["availability"], n["availability"]  # availability() called with the SAME options...
    assert n["create"] and all({k: c[k] for k in ("expectedInputs", "expectedOutputs")} == opts(lang) for c in n["create"])  # ...as create()
    assert n["prompts"][-1]["lang"] == lang and n["prompts"][-1]["po"] is True  # JSON schema constraint passed
    assert pg.cloud_requests == []  # nothing goes to the cloud while offline


@pytest.mark.parametrize("ui,text,expect", [
    ("en", "habari nataka kuona seva yangu tafadhali", "isn't available in Swahili"),
    ("en", "ciao voglio vedere il server per questo progetto", "isn't available in Italian"),
    ("fr", "ciao voglio vedere il server per questo progetto", "n'est pas disponible en italien"),
])
def test_unsupported_language_is_never_sent_to_nano(make_page, user, ui, text, expect):
    pg = make_page(nano={"state": "available"})
    open_app(pg, user, lang=ui)
    go_offline(pg)
    reply = send(pg, text)
    assert expect in reply, reply
    assert "cloud Gemini" in reply or "Gemini" in reply  # offers cloud Gemini instead
    n = nano(pg)
    assert n["create"] == [] and n["prompts"] == []  # no silent English fallback
    assert pg.locator("[data-save-draft]").count() == 1
    assert pg.evaluate("DoraHybrid.Drafts.list()") == []
    assert pg.cloud_requests == []


def test_nano_unavailable_or_absent_is_reported_honestly(make_page, user):
    for cfg in ({"state": "unavailable"}, None):
        pg = make_page(nano=cfg)
        open_app(pg, user)
        go_offline(pg)
        reply = send(pg, "what is running in my project right now?")
        assert "isn't available on this device" in reply or "no saved snapshot" in reply, reply
        assert (nano(pg) or {}).get("create", []) == []
        assert pg.cloud_requests == []
        d = pg.evaluate("DoraHybrid.diagnostics()")
        assert d["promptApi"] is (cfg is not None)
        pg.context.close()


def test_diagnostics_reports_nano_availability_per_language(make_page, user):
    pg = make_page(nano={"langs": {"en": "available", "es": "downloadable", "ja": "available", "de": "downloading", "fr": "available"}})
    open_app(pg, user)
    res = pg.evaluate("DoraHybrid.deviceLanguages()")
    assert res == {"en": "available", "es": "downloadable", "ja": "available", "de": "downloading", "fr": "available"}
    assert pg.evaluate("DoraHybrid.nanoLang('it')") is None and pg.evaluate("DoraHybrid.nanoOptions('sw')") is None
    assert pg.evaluate("DoraHybrid.nanoLang('ja-JP')") == "ja"


# ---------- cloud: streaming, model choice, fallback, errors ----------
def test_cloud_reply_streams_in_chunks(make_page, user, fake_gemini):
    fake_gemini.set(FAST, ("text", ["Hel", "lo ", "there, ", "friend."]))
    pg = make_page(nano=None)
    open_app(pg, user)
    out = pg.evaluate("""async () => { const deltas = [];
        const r = await DoraHybrid.turn({ text: 'hello there', onDelta: (t) => deltas.push(t) });
        return { deltas, reply: r.reply, model: r.model, source: r.source, timing: r.timing }; }""")
    assert out["reply"] == "Hello there, friend."
    assert len(out["deltas"]) == 4 and all(out["deltas"][i] in out["deltas"][i + 1] for i in range(3))
    assert out["model"] == FAST and out["source"] == "in_cloud"
    assert out["timing"]["first_text_ms"] is not None and out["timing"]["total_ms"] >= out["timing"]["first_text_ms"]
    assert fake_gemini.models() == [FAST]
    # and through the real UI
    fake_gemini.set(FAST, ("text", ["Second ", "answer."]))
    assert "Second answer." in send(pg, "and again please")


def test_build_request_uses_capable_model_then_falls_back_once(make_page, user, fake_gemini):
    fake_gemini.set(DEEP, ("status", 429, "Resource has been exhausted (e.g. check quota). You exceeded your current quota, per day."))
    fake_gemini.set(FAST, ("text", ["Here is a plan for a private bucket."]))
    pg = make_page(nano=None)
    open_app(pg, user)
    assert "Here is a plan" in send(pg, "create an S3 bucket for my photos")
    assert fake_gemini.models() == [DEEP, FAST]
    ev = pg.evaluate("DoraHybrid.diagnostics().events")
    assert any(e["kind"] == "cloud.fallback" and e["from"] == DEEP and e["to"] == FAST for e in ev)
    # Unicode word boundaries for build verbs
    assert pg.evaluate("['Crée un serveur', 'bitte löschen', 'crea un bucket', 'tengeneza seva'].every(DoraHybrid.isBuildRequest)")
    assert pg.evaluate("!DoraHybrid.isBuildRequest('recreated nothing') && !DoraHybrid.isBuildRequest('what is hosted?x')") is True


@pytest.mark.parametrize("ui,expect", [("en", "The AI model Dora uses isn't available right now"),
                                       ("fr", None)])
def test_unavailable_models_give_localized_error_not_an_answer(make_page, user, fake_gemini, ui, expect):
    fake_gemini.set("*", ("status", 404, "models/x is not found for API version v1beta"))
    pg = make_page(nano=None)
    open_app(pg, user, lang=ui)
    text = send(pg, "hello there friend")
    want = expect or pg.evaluate("DoraI18n.t('error.model_not_found', {}, 'fr')")
    assert want in text
    assert fake_gemini.models() == [FAST, DEEP]  # one switch between the two valid models, then stop
    assert pg.locator(".ecard").count() == 1


def test_server_errors_are_retried_once_then_reported(make_page, user, fake_gemini):
    fake_gemini.set("*", ("status", 500, "Internal error encountered."))
    pg = make_page(nano=None)
    open_app(pg, user)
    text = send(pg, "hello there friend", timeout=40000)
    assert "The AI service had a problem with that request" in text
    assert fake_gemini.models() == [FAST, FAST, DEEP, DEEP]  # bounded: never an endless loop


def test_stop_cancels_a_streaming_reply(make_page, user, fake_gemini):
    fake_gemini.set(FAST, ("hang",))
    pg = make_page(nano=None)
    open_app(pg, user)
    pg.fill("#in", "hello there friend")
    pg.click("#send")
    pg.wait_for_function("document.querySelector('#send').classList.contains('stop')")
    deadline = time.time() + 10
    while not fake_gemini.hung and time.time() < deadline:
        pg.wait_for_timeout(100)
    assert fake_gemini.hung, "the cloud request never started"
    pg.click("#send")  # Stop
    pg.wait_for_function("!document.querySelector('#send').classList.contains('stop')", timeout=5000)
    card = pg.locator(".ecard").last.inner_text()
    assert "Stopped." in card and "took too long" not in card
    # retry after cancelling works
    fake_gemini.set(FAST, ("text", ["Back again."]))
    pg.locator('.ecard [data-a="retry"]').last.click()
    pg.wait_for_function("document.querySelector('.dora:last-of-type .t') && document.body.innerText.includes('Back again.')", timeout=15000)


# ---------- offline drafts, reconnection, snapshots ----------
def test_offline_draft_then_reconnect_offers_it(make_page, user, fake_gemini):
    pg = make_page(nano={"state": "available", "reply": {"intent": "build_request", "answer": "Review this offline draft.",
                                                          "draft": {"title": "Backup bucket", "summary": "Add a backup bucket",
                                                                    "steps": ["Check accounts", "Plan bucket"]}}})
    open_app(pg, user)
    go_offline(pg)
    reply = send(pg, "please create a backup bucket for my photos")
    assert "Review this offline draft." in reply
    assert "Backup bucket" in pg.locator(".dcard").last.inner_text()
    assert pg.evaluate("DoraHybrid.Drafts.list()") == []
    pg.locator("[data-save-draft]").click()
    pg.wait_for_function("DoraHybrid.Drafts.list().then(l => l.length === 1)")
    pg.wait_for_function("DoraHybrid.OfflineTurns.keys().then(l => l.length > 0)")
    assert pg.cloud_requests == []  # zero cloud requests while offline
    pg.context.set_offline(False)
    pg.wait_for_selector("#rcm", timeout=30000)  # "You're back online" dialog
    assert "Backup bucket" in pg.locator("#rcm").inner_text()
    chats = api_get(user, "/api/chats")
    items = chats if isinstance(chats, list) else chats.get("items") or chats.get("chats") or []
    assert items, "offline turns were not synced to the server"


def test_concurrent_draft_writes_are_not_lost(make_page, user):
    pg = make_page(nano=None)
    open_app(pg, user)
    n = pg.evaluate("""async () => { await Promise.all([...Array(12)].map((_, i) => DoraHybrid.Drafts.add({ title: 'd' + i, request: 'r' + i })));
                                     return (await DoraHybrid.Drafts.list()).length; }""")
    assert n == 12


def test_snapshot_recovered_from_server_on_a_new_device(make_page, user, browser):
    seed_chat(user)
    pg = make_page(nano=None)
    open_app(pg, user)
    pg.wait_for_function("DoraHybrid.Snapshots.state().uploaded_at", timeout=30000)  # first snapshot stored server-side
    pg.context.close()
    # "new device": fresh browser storage, and taking a new snapshot is blocked so only restore() can fill the cache
    ctx = browser.new_context(service_workers="block")
    ctx.route("**/api/hybrid/snapshot", lambda r: r.abort())
    pg2 = make_page(nano={"state": "available"}, context=ctx)
    open_app(pg2, user)
    pg2.wait_for_function("DoraHybrid.Snapshots.state().available_offline", timeout=20000)
    assert any(e["kind"] == "snapshot.restored" for e in pg2.evaluate("DoraHybrid.diagnostics().events"))
    go_offline(pg2)
    send(pg2, "what is running in project photo-site?")
    prompt = json.dumps(nano(pg2)["prompts"][-1]["msgs"])
    assert "Snapshot taken" in prompt and "NO SNAPSHOT" not in prompt and "photo-site" in prompt


def test_browser_restart_while_offline_uses_cached_snapshot(make_page, user, browser):
    seed_chat(user)
    profile = tempfile.mkdtemp(prefix="dora-profile-")
    bt = browser.browser_type
    kw = {"executable_path": os.environ["DORA_CHROME"]} if os.getenv("DORA_CHROME") else {}
    ctx = bt.launch_persistent_context(profile, service_workers="allow", **kw)
    pg = make_page(nano={"state": "available"}, context=ctx)
    open_app(pg, user)
    pg.wait_for_function("DoraHybrid.Snapshots.state().available_offline", timeout=30000)
    pg.wait_for_function("navigator.serviceWorker && navigator.serviceWorker.controller", timeout=20000)
    pg.wait_for_timeout(1500)  # let the service worker finish caching the shell
    ctx.close()
    ctx2 = bt.launch_persistent_context(profile, service_workers="allow", offline=True, **kw)
    pg2 = make_page(nano={"state": "available"}, context=ctx2)
    pg2.goto(user["base"] + "/")
    pg2.wait_for_selector("#in", timeout=20000)
    pg2.wait_for_function("window.DoraHybrid && !DoraHybrid.isOnline() && DoraHybrid.Snapshots.state().available_offline", timeout=20000)
    reply = send(pg2, "what is running in project photo-site?")
    assert "web is running" in reply
    assert pg2.cloud_requests == []


# ---------- App Check diagnostics ----------
def test_appcheck_intentionally_disabled_is_not_an_error(make_page, user, fake_gemini):
    pg = make_page(nano=None)
    open_app(pg, user)
    st = pg.evaluate("DoraHybrid.appCheckState()")
    assert st["state"] == "disabled" and st["provider"] == "none" and st["declared_enforcement"] == "unenforced"
    send(pg, "hello there friend")
    st = pg.evaluate("DoraHybrid.appCheckState()")
    assert st["state"] == "disabled" and st["observed"] == "accepted_without_token"


@pytest.mark.parametrize("decl,expect", [("enforced", "misconfigured"), ("unknown", "not_configured")])
def test_appcheck_declared_states(make_page, user, decl, expect):
    pg = make_page(nano=None, config_patch={"appcheck": {"enforcement": decl}})
    open_app(pg, user)
    assert pg.evaluate("DoraHybrid.appCheckState().state") == expect


def test_appcheck_rejection_is_reported_and_debug_token_never_exposed(make_page, user, fake_gemini):
    fake_gemini.set("*", ("status", 401, "Firebase App Check token is invalid."))
    pg = make_page(nano=None, config_patch={"appcheck": {"v3_key": "6LeTestSiteKeyNotReal", "enforcement": "enforced"}})
    pg.add_init_script("localStorage.dora_appcheck_debug_token = 'SECRET-DEBUG-TOKEN-123'")
    open_app(pg, user)
    text = send(pg, "hello there friend")
    assert "couldn't verify itself" in text
    st = pg.evaluate("DoraHybrid.appCheckState()")
    assert st["state"] == "misconfigured" and st["debug_token_set"] is True
    dump = pg.evaluate("JSON.stringify(DoraHybrid.diagnostics())")
    assert "SECRET-DEBUG-TOKEN-123" not in dump
    pg.goto(user["base"] + "/#/diagnostics")
    pg.wait_for_selector("text=App Check")
    assert "SECRET-DEBUG-TOKEN-123" not in pg.content()


# ---------- models from Remote Config ----------
def test_remote_config_model_outside_allowlist_is_ignored(make_page, user, fake_gemini):
    pg = make_page(nano=None, remote_config={"cloud_model": "gemini-bogus-9"})
    open_app(pg, user)
    pg.wait_for_function("DoraHybrid.diagnostics().events.some(e => e.kind === 'model.rejected')", timeout=15000)
    send(pg, "hello there friend")
    assert fake_gemini.models() == [FAST]


def test_remote_config_valid_model_is_used(make_page, user, fake_gemini):
    pg = make_page(nano=None, remote_config={"cloud_model": "gemini-4-hydrogen"})
    open_app(pg, user)
    pg.wait_for_function("DoraHybrid.diagnostics().models.fast === 'gemini-4-hydrogen'", timeout=15000)
    send(pg, "hello there friend")
    assert fake_gemini.models() == ["gemini-4-hydrogen"]


def test_remote_config_cannot_select_billing_models(make_page, user, fake_gemini):
    for m in ("gemini-4-neon", "gemini-4-carbon", "gemini-4-argon"):
        pg = make_page(nano=None, remote_config={"cloud_model": m, "cloud_model_deep": m})
        open_app(pg, user)
        pg.wait_for_function("DoraHybrid.diagnostics().events.some(e => e.kind === 'model.rejected')", timeout=15000)
        d = pg.evaluate("DoraHybrid.diagnostics().models")
        assert d["fast"] == FAST and d["deep"] == DEEP and m not in d["allowed"]
        before = len(fake_gemini.models())
        send(pg, "hello there friend")
        assert fake_gemini.models()[before:] == [FAST]
        pg.context.close()


# ---------- v5.1: no English fallback when enabling Nano ----------
@pytest.mark.parametrize("ui", ["sw", "it", "pt"])
def test_enable_offline_ai_in_unsupported_language_is_explicit(make_page, user, ui):
    pg = make_page(nano={"state": "downloadable"})
    open_app(pg, user, lang=ui)
    before = nano(pg)  # the app's own startup probe may already have checked English availability
    res = pg.evaluate(f"DoraHybrid.enableOfflineAI({json.dumps(ui)})")
    assert res == "language_unsupported"
    n = nano(pg)
    # enableOfflineAI made no Nano call at all: no English availability check, no session, no download
    assert n["availability"] == before["availability"] and n["create"] == [] == before["create"]
    d = pg.evaluate("DoraHybrid.diagnostics()")
    assert d["device"]["langs"][ui] == "language_unsupported"
    assert not any(e["kind"] == "device.enabled" for e in d["events"])
    assert any(e["kind"] == "device.language_unsupported" and e["lang"] == ui for e in d["events"])
    st = pg.evaluate(f"DoraHybrid.selfTest('device', {{ lang: {json.dumps(ui)} }})")
    assert st["ok"] is False and st["code"] == "device_language_unsupported" and st["lang"] == ui


def test_enable_offline_ai_uses_the_requested_supported_language(make_page, user):
    pg = make_page(nano={"state": "available"})
    open_app(pg, user, lang="es")
    k = len(nano(pg)["availability"])
    assert pg.evaluate("DoraHybrid.enableOfflineAI('es')") == "available"
    n = nano(pg)
    during = n["availability"][k:]
    assert during and during[0] == opts("es")  # checked for Spanish itself, not swapped for English
    assert all(c["expectedOutputs"] == opts("es")["expectedOutputs"] for c in n["create"])
    assert pg.evaluate("DoraHybrid.diagnostics().device.langs.es") == "available"


def test_unsupported_language_toast_in_ui(make_page, user):
    pg = make_page(nano={"state": "downloadable"})
    open_app(pg, user, lang="sw")
    pg.goto(user["base"] + "/#/diagnostics")
    pg.wait_for_selector("#dgdl", timeout=10000)
    pg.click("#dgdl")
    pg.wait_for_function("document.body.innerText.includes('AI ya kwenye kifaa haipatikani')", timeout=10000)
    assert nano(pg)["create"] == []


# ---------- v5.1: only verified on-device output is used ----------
ONLY_ON_DEVICE_SRC = "case b.ONLY_ON_DEVICE:if(await t.isAvailable(e))return{response:await n(),inferenceSource:L.ON_DEVICE}"


@pytest.mark.parametrize("label", ["L.IN_CLOUD", "void 0"], ids=["in_cloud", "missing"])
def test_unverified_inference_source_is_never_shown_as_nano(make_page, user, label):
    patch = ("firebase-ai.js", ONLY_ON_DEVICE_SRC, ONLY_ON_DEVICE_SRC.replace("L.ON_DEVICE", label))
    pg = make_page(nano={"state": "available", "reply": {"intent": "question", "answer": "UNVERIFIED-ANSWER-XYZ"}}, sdk_patch=patch)
    open_app(pg, user)
    go_offline(pg)
    reply = send(pg, "what is running in my project right now?")
    assert nano(pg)["prompts"], "the (fake) model was called, so the label check is what rejected it"
    assert "UNVERIFIED-ANSWER-XYZ" not in reply and "UNVERIFIED-ANSWER-XYZ" not in pg.content()
    assert "isn't available on this device" in reply or "no saved snapshot" in reply, reply
    d = pg.evaluate("DoraHybrid.diagnostics()")
    turns = [e for e in d["events"] if e["kind"] == "turn.offline"]
    assert turns and turns[0]["source"] == "none" and turns[0]["failure"] == "device_unverified"
    assert any(e["kind"] == "device.error" and e["code"] == "device_unverified" for e in d["events"])
    assert not d["latency"]["nano"].get("first_chunk_ms")  # no Nano success metric recorded
    assert pg.evaluate("DoraHybrid.Drafts.list()") == []
    pg.locator("[data-discard-draft]").click()
    assert pg.evaluate("DoraHybrid.Drafts.list()") == []
    assert pg.cloud_requests == []
    st = pg.evaluate("DoraHybrid.selfTest('device', { lang: 'en' })")
    assert st["ok"] is False and st["code"] == "device_unverified"


def test_verified_on_device_answer_is_shown(make_page, user):
    pg = make_page(nano={"state": "available", "reply": {"intent": "question", "answer": "VERIFIED-ANSWER-OK"}})
    open_app(pg, user)
    go_offline(pg)
    assert "VERIFIED-ANSWER-OK" in send(pg, "what is running in my project right now?")
    turns = [e for e in pg.evaluate("DoraHybrid.diagnostics().events") if e["kind"] == "turn.offline"]
    assert turns[0]["source"] == "on_device"


# ---------- latency ----------
def test_latency_is_measured_not_configured(make_page, user, fake_gemini):
    fake_gemini.set(FAST, ("text", ["one ", "two"]))
    pg = make_page(nano={"state": "available", "chunkDelay": 20})
    open_app(pg, user)
    send(pg, "hello there friend")
    go_offline(pg)
    send(pg, "what is running in my project right now?")
    L = pg.evaluate("DoraHybrid.latency()")
    for k in ("start_api_ms", "first_chunk_ms", "first_text_ms", "model_ms", "total_ms"):
        assert L["cloud"][k] and L["cloud"][k]["n"] == 1, k
    for k in ("availability_ms", "first_chunk_ms", "total_ms"):
        assert L["nano"][k] and L["nano"][k]["n"] == 1, k
    assert L["ui"]["first_visible_ms"]["n"] == 1 and L["ui"]["done_ms"]["n"] == 2
    assert L["nano"]["total_ms"]["last"] >= L["nano"]["first_chunk_ms"]["last"]
    assert {"config_ms", "sdk_import_ms", "get_ai_ms", "total_ms"} <= set(L["init"])
    assert L["limits"]["firstByte"] == 30000  # limits are reported separately from measurements
