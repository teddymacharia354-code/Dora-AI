#!/usr/bin/env python3
"""Build the Firebase Hosting bundle for Dora's web app.

There is ONE frontend: app/static/ (served by FastAPI in development and self-hosted deployments). This script copies
it into hosting/public/ (git-ignored, generated) with the layout the app expects, and points the app at the
separately hosted HTTPS backend. Nothing is rewritten except two marked values:

  * index.html  <meta name="dora-api" content="">   -> the backend origin (e.g. https://api.example.com)
  * sw.js       const CACHE = "dora-shell-v4";       -> "dora-shell-v4-<release>" so each deploy refreshes the cache

Layout produced (identical URLs to the FastAPI server, so every absolute path in the app keeps working):

  hosting/public/index.html            <- app/static/index.html
  hosting/public/sw.js                 <- app/static/sw.js            (root scope "/")
  hosting/public/manifest.webmanifest  <- app/static/manifest.webmanifest
  hosting/public/static/...            <- everything else in app/static/
  hosting/public/release.json          <- {"release": ..., "api_origin": ...} for support/diagnostics

Only public browser assets are copied. No backend code, .env, credentials or database files exist under
app/static/, and the script refuses to copy anything that looks like one.

Usage:
  python scripts/build_hosting.py --api-origin https://api.your-domain.example
  DORA_API_ORIGIN=https://api.your-domain.example python scripts/build_hosting.py
  # local testing against a backend on this machine (never for a real deploy):
  python scripts/build_hosting.py --api-origin http://localhost:8000 --allow-localhost
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "app" / "static"
OUT = ROOT / "hosting" / "public"
ROOT_FILES = ("index.html", "sw.js", "manifest.webmanifest")
META_RE = re.compile(r'<meta name="dora-api" content="[^"]*">')
CACHE_RE = re.compile(r'const CACHE = "dora-shell-v4[^"]*";')
FORBIDDEN = re.compile(r"(^|/)(\.env.*|.*\.env|.*\.pem|.*\.key|.*\.p12|.*\.db|.*\.sqlite3?|.*\.py|.*\.pyc|.*\.tf|"
                       r".*\.tfstate.*|.*\.tfvars|__pycache__|\.git.*|\.DS_Store)$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$")
ORIGIN_RE = re.compile(r"https?://[A-Za-z0-9.-]+(?::[0-9]+)?")


class BuildError(Exception):
    pass


def check_origin(origin: str, allow_localhost: bool) -> str:
    origin = (origin or "").strip().rstrip("/")
    if not origin:
        raise BuildError("An API origin is required (--api-origin or DORA_API_ORIGIN): the HTTPS address of the "
                         "existing Dora backend, e.g. https://api.your-domain.example")
    if not ORIGIN_RE.fullmatch(origin):
        raise BuildError("API origin must be an https://host[:port] origin with no credentials, path, query or fragment")
    u = urlsplit(origin)
    try:
        port = u.port
    except ValueError:
        raise BuildError("API origin port must be between 1 and 65535") from None
    if port == 0:
        raise BuildError("API origin port must be between 1 and 65535")
    local = u.hostname in ("localhost", "127.0.0.1")
    if not u.hostname or not HOST_RE.match(u.hostname):
        raise BuildError("API origin must be a single exact host with no wildcards")
    if u.scheme == "https":
        return origin
    if u.scheme == "http" and local and allow_localhost:
        return origin
    raise BuildError("API origin must use https:// (an HTTPS page cannot call an http:// API)")


def release_id() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
    except Exception:
        sha = "nogit"
    return f"{sha}-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}"


def build(api_origin: str, out: pathlib.Path = OUT, release: str | None = None, allow_localhost: bool = False) -> dict:
    api_origin = check_origin(api_origin, allow_localhost)
    release = release or release_id()
    for f in ROOT_FILES:
        if not (SRC / f).is_file():
            raise BuildError(f"missing {SRC / f}")
    assets = []
    for p in sorted(SRC.rglob("*")):
        rel = p.relative_to(SRC).as_posix()
        if p.is_symlink() or FORBIDDEN.search(rel):
            raise BuildError(f"refusing to publish non-public file app/static/{rel}")
        if p.is_file() and rel not in ROOT_FILES:
            assets.append((p, rel))

    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)

    copied = []
    for p, rel in assets:
        dst = out / "static" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        copied.append("static/" + rel)

    for name, target in (("index.html", out / "index.html"), ("console.html", out / "static" / "console.html")):
        html = (SRC / name).read_text(encoding="utf-8")
        if len(META_RE.findall(html)) != 1:
            raise BuildError(f'{name} must contain exactly one <meta name="dora-api" content="">')
        html = META_RE.sub(f'<meta name="dora-api" content="{api_origin}">', html)
        html = html.replace('<meta name="dora-api"', f'<link rel="preconnect" href="{api_origin}">\n<meta name="dora-api"', 1)
        target.write_text(html, encoding="utf-8")

    sw = (SRC / "sw.js").read_text(encoding="utf-8")
    if len(CACHE_RE.findall(sw)) != 1:
        raise BuildError('sw.js must contain exactly one `const CACHE = "dora-shell-v4";`')
    tag = re.sub(r"[^A-Za-z0-9-]", "", release)[:40]
    (out / "sw.js").write_text(CACHE_RE.sub(f'const CACHE = "dora-shell-v4-{tag}";', sw), encoding="utf-8")
    shutil.copy2(SRC / "manifest.webmanifest", out / "manifest.webmanifest")

    digest = hashlib.sha256()
    for f in sorted(out.rglob("*")):
        if f.is_file():
            digest.update(f.relative_to(out).as_posix().encode() + b"\0" + f.read_bytes())
    info = {"release": release, "api_origin": api_origin, "files": len(copied) + len(ROOT_FILES),
            "sha256": digest.hexdigest()}
    (out / "release.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-origin", default=os.getenv("DORA_API_ORIGIN", ""))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--allow-localhost", action="store_true", help="allow http://localhost API (local testing only)")
    a = ap.parse_args(argv)
    try:
        info = build(a.api_origin, pathlib.Path(a.out), allow_localhost=a.allow_localhost)
    except BuildError as e:
        print(f"build_hosting: {e}", file=sys.stderr)
        return 2
    print(f"Built {info['files']} files into {a.out} (release {info['release']}, API {info['api_origin']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
