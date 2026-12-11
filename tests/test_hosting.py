"""Firebase Hosting bundle: layout, API origin injection, cache/security headers and what must never be published."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_hosting as bh  # noqa: E402

API = "https://api.dora.example"


@pytest.fixture()
def out(tmp_path):
    d = tmp_path / "public"
    bh.build(API, out=d, release="test-1")
    return d


def test_bundle_layout(out):
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    for f in ("index.html", "sw.js", "manifest.webmanifest", "release.json", "static/hybrid.js", "static/i18n.js",
              "static/dora-icon.png", "static/locales/en.json"):
        assert f in files, f
    src = {p.relative_to(ROOT / "app/static").as_posix() for p in (ROOT / "app/static").rglob("*") if p.is_file()}
    # every frontend file comes from app/static (single source of truth), nothing else is added
    expected = {"static/" + s for s in src if s not in ("index.html", "sw.js", "manifest.webmanifest")}
    assert files - {"index.html", "sw.js", "manifest.webmanifest", "release.json"} == expected


def test_no_backend_code_or_secrets_published(out):
    for p in out.rglob("*"):
        assert not re.search(r"\.(py|pyc|env|pem|key|db|sqlite3?|tf|tfstate)$|(^|/)\.", p.name), p
        if p.suffix in (".html", ".js", ".json"):
            t = p.read_text(encoding="utf-8", errors="ignore")
            for needle in ("JWT_SECRET=", "FERNET_KEY=", "GOOGLE_CLIENT_SECRET", "client_secret=", "BEGIN PRIVATE KEY",
                           "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="):
                assert needle not in t, (p, needle)


def test_api_origin_injected_once(out):
    html = (out / "index.html").read_text()
    assert html.count(f'<meta name="dora-api" content="{API}">') == 1
    assert f'<link rel="preconnect" href="{API}">' in html
    src = (ROOT / "app/static/index.html").read_text()
    assert '<meta name="dora-api" content="">' in src, "the backend-served page must stay same-origin"


def test_public_pages_and_console_ship_with_hosting_bundle(out):
    landing = (out / "index.html").read_text()
    for page in ("platform", "solutions", "resources"):
        assert f'href="/static/{page}.html"' in landing
        assert (out / f"static/{page}.html").is_file()
    console = (out / "static/console.html").read_text()
    assert console.count(f'<meta name="dora-api" content="{API}">') == 1
    assert '<meta name="dora-api" content="">' in (ROOT / "app/static/console.html").read_text()


def test_brand_assets_ship_on_public_and_product_pages(out):
    brand = out / "static" / "brand"
    for name in ("dora-lockup.png", "dora-lockup-compact.webp", "dora-mascot.png", "dora-wordmark.png",
                 "dora-favicon.ico", "dora-icon-512.png"):
        assert (brand / name).is_file()
    manifest = json.loads((out / "manifest.webmanifest").read_text())
    for icon in manifest["icons"]:
        assert (out / icon["src"].lstrip("/")).is_file()
    assert "/static/brand/dora-lockup-compact.webp" in (out / "index.html").read_text()
    assert "/static/brand/dora-mascot.png" in (out / "static" / "console.html").read_text()
    assert not (out / "static" / "dora-hero.png").exists()


def test_service_worker_versioned_per_release(out, tmp_path):
    sw = (out / "sw.js").read_text()
    assert 'const CACHE = "dora-shell-v4-test-1";' in sw
    other = tmp_path / "b"
    bh.build(API, out=other, release="test-2")
    assert 'const CACHE = "dora-shell-v4-test-2";' in (other / "sw.js").read_text()
    info = json.loads((out / "release.json").read_text())
    assert info["release"] == "test-1" and info["api_origin"] == API and len(info["sha256"]) == 64


def test_service_worker_never_caches_api():
    sw = (ROOT / "app/static/sw.js").read_text()
    assert 'url.pathname.startsWith("/api/")' in sw and 'url.pathname.startsWith("/__/")' in sw
    # cross-origin API requests fall through because only same-origin shell files and the Firebase SDK are handled
    assert "if (!sameShell && !firebase) return;" in sw
    assert 'req.method !== "GET"' in sw


@pytest.mark.parametrize("origin", ["http://api.dora.example", "ftp://x.example", "https://api.dora.example/path",
                                    "", "https://*.example", 'https://example.com:"onclick="test',
                                    "https://example.com:65536", "https://example.com:0"])
def test_rejects_insecure_or_malformed_origins(origin, tmp_path):
    with pytest.raises(bh.BuildError):
        bh.build(origin, out=tmp_path / "x")


def test_localhost_http_needs_explicit_flag(tmp_path):
    with pytest.raises(bh.BuildError):
        bh.build("http://localhost:8000", out=tmp_path / "x")
    bh.build("http://localhost:8000", out=tmp_path / "y", allow_localhost=True)


def test_refuses_forbidden_files(tmp_path, monkeypatch):
    src = tmp_path / "static"
    import shutil
    shutil.copytree(ROOT / "app/static", src)
    (src / "leak.env").write_text("SECRET=1")
    monkeypatch.setattr(bh, "SRC", src)
    with pytest.raises(bh.BuildError):
        bh.build(API, out=tmp_path / "x")


def test_refuses_symlink_without_removing_previous_bundle(tmp_path, monkeypatch):
    import shutil

    src = tmp_path / "static"
    shutil.copytree(ROOT / "app/static", src)
    output = tmp_path / "public"
    bh.build(API, out=output, release="previous")
    outside = tmp_path / "data.txt"
    outside.write_text("not a browser asset")
    (src / "image.png").symlink_to(outside)
    monkeypatch.setattr(bh, "SRC", src)
    with pytest.raises(bh.BuildError, match="non-public file"):
        bh.build(API, out=output, release="new")
    assert json.loads((output / "release.json").read_text())["release"] == "previous"


def test_cli_exit_codes(tmp_path):
    ok = subprocess.run([sys.executable, "scripts/build_hosting.py", "--api-origin", API, "--out", str(tmp_path / "o")],
                        cwd=ROOT, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    bad = subprocess.run([sys.executable, "scripts/build_hosting.py", "--api-origin", "http://x.example",
                          "--out", str(tmp_path / "p")], cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode != 0 and "https" in (bad.stderr + bad.stdout)


# ---------- firebase.json / .firebaserc ----------

def _headers(cfg, path):
    """Very small matcher for the glob patterns used in firebase.json."""
    out = {}
    for h in cfg["hosting"]["headers"]:
        pat = h["source"]
        rx = re.escape(pat).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
        rx = re.sub(r"@\\\((.*?)\\\)", lambda m: "(" + m.group(1).replace(r"\|", "|") + ")", rx)
        if re.fullmatch(rx, path):
            out.update({x["key"]: x["value"] for x in h["headers"]})
    return out


def test_firebase_project_and_public_dir():
    rc = json.loads((ROOT / ".firebaserc").read_text())
    assert rc["projects"]["default"] == "dora-ai-6ccc9"
    cfg = json.loads((ROOT / "firebase.json").read_text())
    assert cfg["hosting"]["public"] == "hosting/public"
    assert {item["source"]: item["destination"] for item in cfg["hosting"]["rewrites"]} == {
        **{f"/{name}": f"/static/{name}.html" for name in ("console", "terms", "platform", "solutions", "resources")},
        "/infrastructure": "/static/console.html",
    }
    assert "hosting/public/" in (ROOT / ".gitignore").read_text()


def test_cache_and_security_headers():
    cfg = json.loads((ROOT / "firebase.json").read_text())
    for path in ("/", "/index.html", "/console", "/terms", "/sw.js", "/static/hybrid.js", "/static/locales/en.json"):
        h = _headers(cfg, path)
        assert "no-cache" in h.get("Cache-Control", ""), path
        assert h["X-Content-Type-Options"] == "nosniff" and h["X-Frame-Options"] == "DENY"
    assert "no-store" in _headers(cfg, "/sw.js")["Cache-Control"]
    assert _headers(cfg, "/sw.js")["Service-Worker-Allowed"] == "/"
    assert _headers(cfg, "/manifest.webmanifest")["Content-Type"] == "application/manifest+json"
    assert "max-age=86400" in _headers(cfg, "/static/dora-icon.png")["Cache-Control"]
    csp = _headers(cfg, "/")["Content-Security-Policy"]
    # The CSP must not restrict script/connect sources: the app loads the Firebase SDK from gstatic and calls
    # Firebase AI Logic, App Check and the Dora API on other origins.
    assert "frame-ancestors 'none'" in csp and "script-src" not in csp and "connect-src" not in csp
    assert "default-src" not in csp
