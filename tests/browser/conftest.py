"""Reproducible browser tests for Dora's hybrid AI client (headless Chromium + Playwright).

Opt-in:  DORA_BROWSER_TESTS=1 python -m pytest tests/browser -v
Needs:   pip install -r requirements-dev.txt && python -m playwright install chromium
         (or DORA_CHROME=/path/to/chrome to use an existing Chromium/Chrome binary)

What is real and what is simulated
- REAL: Dora's FastAPI server (temporary SQLite database, fresh user), the app shell, hybrid.js, i18n.js, the
  Firebase JS SDK (Firebase AI Logic 13.4.0 from gstatic, cached under tests/browser/.cache after the first run),
  IndexedDB, WebCrypto, the service worker and the browser's offline mode.
- SIMULATED: cloud Gemini (requests to firebasevertexai.googleapis.com are answered by FakeGemini with SSE in the
  exact wire format), and Chrome's Prompt API (window.LanguageModel is replaced by a scripted fake with the same
  availability / create / promptStreaming shape the SDK calls). Remote Config, Installations and Analytics
  requests are answered locally or blocked so no test reaches a Google service.
- These tests therefore prove Dora's routing, language handling, error handling and offline logic, NOT that Gemini
  Nano runs on a given device. Real Gemini Nano needs desktop Chrome on compatible hardware: see TESTING.md, section
  "Tests that need a compatible physical Chrome device".

No real user data, real cloud accounts or real S3 objects are used. S3_BUCKET is empty, so snapshots go to the
temporary database.
"""
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CACHE = pathlib.Path(__file__).parent / ".cache"

if os.getenv("DORA_BROWSER_TESTS") != "1":
    collect_ignore_glob = ["test_*.py"]  # plain `pytest` stays fast and needs no browser


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _post(url, body, token=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


@pytest.fixture(scope="session")
def server():
    tmp = tempfile.mkdtemp(prefix="dora-browser-")
    port = _free_port()
    env = {**os.environ,
           "DATABASE_URL": f"sqlite:///{tmp}/dora.db",
           "JWT_SECRET": "b" * 48,
           "FERNET_KEY": "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=",
           "S3_BUCKET": "", "S3_ENDPOINT_URL": "",
           "SMTP_HOST": "", "SMTP_PORT": "587", "SMTP_USER": "", "SMTP_PASSWORD": "",
           "SMTP_FROM": "", "SMTP_TLS": "starttls", "DORA_DEV_EMAIL_LINKS": "false",
           "DORA_GRAPH_ROOT": "",
           "APPCHECK_ENFORCEMENT": "unenforced",
           "APPCHECK_RECAPTCHA_ENTERPRISE_KEY": "", "APPCHECK_RECAPTCHA_V3_KEY": "",
           "FIREBASE_CLOUD_MODEL": "", "FIREBASE_CLOUD_MODEL_DEEP": "",
           # every test registers its own user from 127.0.0.1; keep the per-email limit, lift the per-address one
           "AUTH_RATE_LIMIT_PER_IP": "0"}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True, capture_output=True)
    log = open(os.path.join(tmp, "server.log"), "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://localhost:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/health", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("server did not start: " + open(os.path.join(tmp, "server.log")).read()[-2000:])
    yield {"base": base, "tmp": tmp}
    proc.terminate()
    proc.wait(10)


_n = [0]


@pytest.fixture
def user(server):
    """A fresh org and user per test (synthetic data only)."""
    _n[0] += 1
    email = f"t{_n[0]}-{int(time.time() * 1000)}@example.test"
    tok = _post(server["base"] + "/api/auth/register", {"email": email, "password": "Passw0rd!long-enough",
                                                         "password_confirm": "Passw0rd!long-enough", "org_name": "Test org"})["token"]
    return {"email": email, "token": tok, "base": server["base"]}


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        kw = {"executable_path": os.environ["DORA_CHROME"]} if os.getenv("DORA_CHROME") else {}
        b = p.chromium.launch(**kw)
        yield b
        b.close()


class FakeGemini:
    """Answers Firebase AI Logic cloud requests. Script per model: a list of steps consumed in order; the last step
    repeats. Steps: ("text", [chunks...]) | ("status", code, message) | ("hang",) | ("call", name, args)."""

    def __init__(self):
        self.script = {}
        self.requests = []  # (model, body)
        self.hung = []

    def set(self, model, *steps):
        self.script[model] = list(steps)

    def handle(self, route):
        m = re.search(r"models/([^:/?]+):(\w+)", route.request.url)
        model = m.group(1) if m else "?"
        try:
            body = json.loads(route.request.post_data or "{}")
        except Exception:
            body = {}
        self.requests.append((model, body))
        steps = self.script.get(model) or self.script.get("*") or [("text", ["OK"])]
        step = steps.pop(0) if len(steps) > 1 else steps[0]
        if step[0] == "hang":
            self.hung.append(route)  # never answered: the client must cancel or time out
            return
        if step[0] == "status":
            route.fulfill(status=step[1], content_type="application/json",
                          body=json.dumps({"error": {"code": step[1], "message": step[2], "status": "ERROR"}}))
            return
        if step[0] == "call":
            parts = [{"functionCall": {"name": step[1], "args": step[2]}}]
            chunks = [{"candidates": [{"content": {"role": "model", "parts": parts}, "index": 0}]}]
        else:
            chunks = [{"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}, "index": 0}]} for t in step[1]]
            chunks[-1]["candidates"][0]["finishReason"] = "STOP"
        route.fulfill(status=200, content_type="text/event-stream",
                      body="".join(f"data: {json.dumps(c)}\r\n\r\n" for c in chunks))

    def models(self):
        return [m for m, _ in self.requests]


NANO_FAKE = """
(() => {
  const cfg = %s;
  const rec = { availability: [], create: [], prompts: [] };
  window.__nano = rec;
  if (cfg === null) {
    Object.defineProperty(window, "LanguageModel", { value: undefined, configurable: true });
    return;
  }
  const langOf = (o) => ((o && o.expectedOutputs && o.expectedOutputs[0] && o.expectedOutputs[0].languages) || ["en"])[0];
  const supported = ["en", "es", "ja", "de", "fr"];
  const check = (o) => {
    const ins = (o && o.expectedInputs || []).flatMap((x) => x.languages || []);
    const outs = (o && o.expectedOutputs || []).flatMap((x) => x.languages || []);
    if ([...ins, ...outs].some((l) => !supported.includes(l))) throw new DOMException("Unsupported language", "NotSupportedError");
  };
  window.LanguageModel = {
    async availability(o) { rec.availability.push(JSON.parse(JSON.stringify(o || {}))); check(o); return (cfg.langs || {})[langOf(o)] || cfg.state || "available"; },
    async params() { return { defaultTopK: 3, maxTopK: 8, defaultTemperature: 1, maxTemperature: 2 }; },
    async create(o) {
      rec.create.push(JSON.parse(JSON.stringify({ ...(o || {}), monitor: undefined })));
      check(o);
      const lang = langOf(o);
      return {
        destroy() {},
        async prompt(msgs, po) { rec.prompts.push({ lang, msgs, po: !!po }); return reply(lang); },
        promptStreaming(msgs, po) {
          rec.prompts.push({ lang, msgs, po: !!(po && po.responseConstraint) });
          const text = reply(lang);
          const parts = text.match(/.{1,12}/gs) || [""];
          return new ReadableStream({ async start(c) { for (const p of parts) { await new Promise((r) => setTimeout(r, cfg.chunkDelay || 5)); c.enqueue(p); } c.close(); } });
        },
      };
    },
  };
  function reply(lang) {
    if (cfg.raw) return cfg.raw;
    const r = (cfg.replies || {})[lang] || cfg.reply || { intent: "question", answer: "[" + lang + "] web is running" };
    return JSON.stringify(r);
  }
})();
"""


@pytest.fixture
def fake_gemini():
    return FakeGemini()


@pytest.fixture
def make_page(browser, user, fake_gemini):
    """make_page(nano=..., config_patch=..., service_workers='block', locale='en-US', remote_config=None)"""
    made = []

    def _make(nano=None, config_patch=None, service_workers="block", locale="en-US", remote_config=None, context=None,
              sdk_patch=None):
        ctx = context or browser.new_context(service_workers=service_workers, locale=locale)
        made.append(ctx)
        ctx.add_init_script(NANO_FAKE % json.dumps(nano))
        ctx.add_init_script(f"localStorage.t = {json.dumps(user['token'])}; localStorage.dora_lang = localStorage.dora_lang || 'auto';")
        _route_google(ctx, fake_gemini, remote_config, sdk_patch)
        if config_patch:
            def patch(route):
                r = route.fetch()
                d = r.json()
                for k, v in config_patch.items():
                    if isinstance(v, dict):
                        d.setdefault(k, {}).update(v)
                    else:
                        d[k] = v
                route.fulfill(response=r, body=json.dumps(d), content_type="application/json")
            ctx.route("**/api/hybrid/config", patch)
        pg = ctx.new_page()
        pg.cloud_requests = []
        pg.on("request", lambda r: pg.cloud_requests.append(r.url) if "firebasevertexai.googleapis.com" in r.url else None)
        pg.console_log = []
        pg.on("console", lambda m: pg.console_log.append(m.text))
        return pg

    yield _make
    for c in made:
        try:
            c.close()
        except Exception:
            pass


def _route_google(ctx, fake, remote_config, sdk_patch=None):
    CACHE.mkdir(exist_ok=True)

    def gstatic(route):
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", route.request.url.split("gstatic.com/")[-1])
        f = CACHE / name
        if not f.exists():
            r = route.fetch()
            if not r.ok:
                route.fulfill(response=r)
                return
            f.write_bytes(r.body())
        body = f.read_bytes()
        # sdk_patch=(file_suffix, old, new): rewrite one exact string in the real SDK to simulate SDK behaviour that
        # can't be produced otherwise (e.g. a mislabelled inferenceSource). Fails loudly if the string isn't there.
        if sdk_patch and name.endswith(sdk_patch[0]):
            old, new = sdk_patch[1].encode(), sdk_patch[2].encode()
            assert body.count(old) == 1, f"sdk_patch target not found exactly once in {name}"
            body = body.replace(old, new)
        route.fulfill(status=200, body=body, headers={"content-type": "text/javascript", "access-control-allow-origin": "*"})

    ctx.route("https://www.gstatic.com/firebasejs/**", gstatic)
    ctx.route("https://firebasevertexai.googleapis.com/**", fake.handle)

    cors = {"access-control-allow-origin": "*", "access-control-allow-headers": "*",
            "access-control-allow-methods": "GET, POST, OPTIONS", "content-type": "application/json"}

    def installations(route):
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=cors)
            return
        route.fulfill(status=200, headers=cors, body=json.dumps({
            "name": "projects/x/installations/fid", "fid": "cTestFid0000000000000", "refreshToken": "r",
            "authToken": {"token": "fake-installation-token", "expiresIn": "604800s"}}))

    def rc(route):
        if route.request.method == "OPTIONS":
            route.fulfill(status=204, headers=cors)
        elif remote_config is None:
            route.fulfill(status=200, headers=cors, body=json.dumps({"state": "NO_TEMPLATE"}))
        else:
            # The SDK only activates a fetched template that carries an ETag.
            route.fulfill(status=200, headers={**cors, "etag": "etag-test-1", "access-control-expose-headers": "ETag"},
                          body=json.dumps({"state": "UPDATE", "entries": remote_config, "templateVersion": "1"}))

    ctx.route("https://firebaseinstallations.googleapis.com/**", installations)
    ctx.route("https://firebaseremoteconfig.googleapis.com/**", rc)
    for pat in ("https://www.googletagmanager.com/**", "https://www.google-analytics.com/**", "https://*.google-analytics.com/**",
                "https://firebase.googleapis.com/**", "https://content-firebaseappcheck.googleapis.com/**"):
        ctx.route(pat, lambda route: route.abort())
