# Deploying Dora's web app to Firebase Hosting

Dora's web app (`app/static/`) can be served from Firebase Hosting (`https://dora-ai-6ccc9.web.app` and
`https://dora-ai-6ccc9.firebaseapp.com`) while the existing FastAPI backend keeps running where it runs today. The
backend, database, worker, S3 snapshot storage, OpenTofu runner and cloud providers are unchanged. Nothing in this
guide changes infrastructure; every step below is run by you.

## Architecture

```
Browser ──HTTPS──> Firebase Hosting (static files only: index.html, sw.js, manifest, /static/**)
   │
   ├──HTTPS──> Dora backend  {API origin}/api/**      (fetch, Authorization: Bearer <session JWT>, CORS)
   ├──HTTPS──> Dora backend  {API origin}/api/auth/{google,github}/start   (top-level navigation, OAuth)
   └──HTTPS──> Firebase AI Logic / App Check / Remote Config (Firebase JS SDK 13.4.0 from www.gstatic.com)
```

- There is one frontend source: `app/static/`. FastAPI keeps serving it (same origin, no CORS) for local
  development and self-hosted setups. `scripts/build_hosting.py` copies it into `hosting/public/` (generated,
  git-ignored) and writes the API origin into one marked tag, `<meta name="dora-api" content="">`.
- When the tag is empty (backend-served page) every request goes to the page's own origin, exactly as before.

### Why the API is called cross-origin instead of through a Hosting rewrite

Firebase Hosting rewrites can serve a local file, a Cloud Function, a Cloud Run service or Dynamic Links
([Firebase: Configure Hosting behavior](https://firebase.google.com/docs/hosting/full-config)). They cannot proxy to
an arbitrary external backend URL. Dora's backend is not a Cloud Function or Cloud Run service (and moving it is out
of scope), so `firebase.json` has no rewrites and the browser calls the backend's own HTTPS origin with CORS.

### API request audit

Every backend call in the browser goes through one of these, all prefixed with the API origin:

| Where | What | Notes |
|---|---|---|
| `index.html` `api()` | every `/api/...` JSON call (auth, chats, plans, accounts, channels, settings, ...) | `fetch(API + "/api" + path)`, Bearer header |
| `index.html` file uploads | pasted/dropped files are sent as JSON (base64) through `api()` | same `API` prefix |
| `i18n.js`, icons, manifest | `/static/...`, `/manifest.webmanifest` | served by Hosting itself (same origin) |
| `index.html` `oauthGo()` | `/api/auth/{provider}/start` | top-level navigation, not fetch |
| `hybrid.js` | `/api/hybrid/config`, `/api/hybrid/*`, `/health` | `API` exported from the same meta tag |
| `sw.js` | never handles `/api/`, `/health`, `/__/` or any other origin except the Firebase SDK | API responses are never cached |
| landing "Documentation" link | `{API}/docs` | FastAPI docs live on the backend |

The build refuses an `http://` API origin (an HTTPS page cannot call an HTTP API: mixed content), except
`http://localhost` with `--allow-localhost` for local testing.

## Backend settings for a Hosting frontend

Set on the backend (not in the frontend; nothing secret ever goes into `hosting/public/`):

| Variable | Value | Why |
|---|---|---|
| `PUBLIC_URL` | the backend's public HTTPS origin, e.g. `https://api.your-domain.example` | OAuth callback base and webhook URLs |
| `FRONTEND_URL` | `https://dora-ai-6ccc9.web.app` | where Google/GitHub sign-in returns the browser; also allowed for CORS |
| `CORS_ALLOWED_ORIGINS` | `https://dora-ai-6ccc9.firebaseapp.com` | extra exact origins (comma separated) |

Rules enforced at startup (`Settings.validate`, parsed with `urllib.parse.urlsplit`): each origin must be exactly
`https://host[:port]` in lower case, with no wildcard, credentials, path, query or fragment. `http://` is accepted only
when the hostname is exactly `localhost` or `127.0.0.1` (so `http://localhost.attacker.com` is rejected). CORS is sent only to those origins, with
`allow_credentials=False` (the API uses an `Authorization` header, not cookies) and only the `Authorization` and
`Content-Type` request headers. With neither variable set, no CORS headers are sent at all.

The backend's address is not in this repository (`PUBLIC_URL` is empty in `.env.example`), so you must supply it.
If the backend runs behind a reverse proxy or load balancer, start uvicorn with
`--proxy-headers --forwarded-allow-ips=<proxy IPs>` so sign-in rate limits see real client addresses rather than
the proxy's.

### Google sign-in with a Hosting frontend

In Google Cloud Console > APIs & Services > Credentials > your OAuth 2.0 Client ID (type: Web application):

- Authorized redirect URI: `{PUBLIC_URL}/api/auth/google/callback` (the backend, exactly as `PUBLIC_URL` is set).
- Authorized JavaScript origins are not used by this server-side flow; adding `https://dora-ai-6ccc9.web.app` is
  harmless but not required.
- OAuth consent screen: scopes `openid`, `email`, `profile`; add test users while the app is in Testing mode.

Then set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` on the backend only. See `docs/AUTHENTICATION.md`.

The short-lived OAuth state cookie (`dora_oauth`, path `/api/auth`, HttpOnly, SameSite=Lax, Secure on HTTPS) is set
and read on the backend origin during the top-level redirect, so it works when the frontend is on another origin.
The session token returns in the URL fragment of `FRONTEND_URL`, which is never sent to any server.

## Build

```bash
python scripts/build_hosting.py --api-origin https://api.your-domain.example
# or: DORA_API_ORIGIN=https://api.your-domain.example python scripts/build_hosting.py
```

Output: `hosting/public/` with `index.html`, `sw.js` (cache name stamped with a release id), `manifest.webmanifest`,
`static/**` and `release.json` (release id, API origin, file count, SHA-256 of the bundle). The script refuses to copy
`.py`, `.env`, keys, databases, Terraform state and dotfiles.

## Deploy (run these yourself)

The Firebase CLI was not authenticated in the environment that prepared this change, so nothing was deployed.

```bash
npm install -g firebase-tools          # or: npx firebase-tools@latest <command>
firebase login                         # opens a browser; never paste tokens into chat or commit them
firebase projects:list                 # confirm dora-ai-6ccc9 is listed
firebase use dora-ai-6ccc9             # .firebaserc already sets this as the default
python scripts/build_hosting.py --api-origin https://api.your-domain.example
firebase hosting:channel:deploy preview --expires 7d   # optional: test on a temporary preview URL first
firebase deploy --only hosting --project dora-ai-6ccc9
```

Before the first real deploy, add the preview channel URL (if used) to `CORS_ALLOWED_ORIGINS` or test against
`FRONTEND_URL` only. Roll back from the Firebase console (Hosting > Release history > Rollback) if needed.

Local test with the Hosting emulator (no login needed):

```bash
python scripts/build_hosting.py --api-origin http://localhost:8000 --allow-localhost
CORS_ALLOWED_ORIGINS=http://localhost:5000 FRONTEND_URL=http://localhost:5000 uvicorn app.main:app --port 8000
firebase emulators:start --only hosting --project dora-ai-6ccc9      # http://localhost:5000
```

## Caching and offline

`firebase.json` headers:

| Path | Cache-Control | Why |
|---|---|---|
| `/`, `*.html` | `no-cache` | always revalidate, so a deploy is picked up on the next load |
| `/sw.js` | `no-cache, no-store, must-revalidate` + `Service-Worker-Allowed: /` | browsers must see new workers promptly |
| `/manifest.webmanifest` | `no-cache`, `Content-Type: application/manifest+json` | |
| `/static/**/*.js,json,css` | `no-cache` | file names are not hashed, so they must revalidate (ETag makes this cheap) |
| `/static/**` images and fonts | `public, max-age=86400` | rarely change |
| `/release.json` | `no-store` | diagnostics |

The service worker stays at `/sw.js` with scope `/`; it caches only the public app shell and the Firebase SDK, is
network-first (fresh code when online, cache when offline), and each build gets a new cache name so old shells are
deleted on activation. Encrypted local storage and offline drafts are unchanged.

## Security headers

All paths: `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
`X-Frame-Options: DENY`, `Cross-Origin-Opener-Policy: same-origin`, a `Permissions-Policy` that turns off camera,
microphone, geolocation, payment and USB, and a Content-Security-Policy limited to `frame-ancestors 'none';
base-uri 'self'; object-src 'none'; form-action 'self'`. The CSP deliberately has no `script-src`/`connect-src`:
the app loads the Firebase SDK from `www.gstatic.com` and talks to Firebase AI Logic, App Check, reCAPTCHA and the
Dora API, and the app uses inline scripts; a stricter CSP needs those origins and nonces planned and tested first.

## App Check (action needed)

Firebase's documentation states that on November 2, 2026 App Check was automatically enforced for Firebase AI Logic
in all projects, that a project which delayed or unenforced it can do so only until January 21, 2027, and that it is
then re-enforced permanently ([Firebase: App Check for Firebase AI Logic](https://firebase.google.com/docs/ai-logic/app-check)).
Dora's demo configuration assumes **Unenforced**. Nothing here changes console settings; please check
Firebase console > Security > App Check > APIs > Firebase AI Logic for project `dora-ai-6ccc9`.

Dora already supports App Check: when `APPCHECK_RECAPTCHA_ENTERPRISE_KEY` (or `APPCHECK_RECAPTCHA_V3_KEY`) is set on
the backend, the browser calls `initializeAppCheck` with that provider. To be ready before enforcement:

1. Create a reCAPTCHA Enterprise key (recommended for web by the page above) for `dora-ai-6ccc9.web.app`,
   `dora-ai-6ccc9.firebaseapp.com` and any custom domain; register it under App Check > Apps for the web app
   `1:522506758567:web:88c62ea4a4b255ed7a6e82`.
2. Set `APPCHECK_RECAPTCHA_ENTERPRISE_KEY` on the backend, reload, and confirm Diagnostics shows `active`.
3. When the console shows Enforced, set `APPCHECK_ENFORCEMENT=enforced`.
4. Optional replay protection: `getAI(app, {backend, useLimitedUseAppCheckTokens: true})` needs Web SDK 12.14.0+
   (Dora uses 13.4.0); not enabled in this change.
5. Restrict the browser API key in Google Cloud Console (HTTP referrers: the Hosting domains) as defence in depth.

Debug tokens are only for `localhost` development, read from the developer's own browser storage, never returned by
the server, and must never be committed.

## Operator v1 settings and operations

New environment variables (all optional, safe defaults):

| Variable | Default | Effect |
|---|---|---|
| `DORA_DEMO_DATA` | `false` | When `true`, admins can load a fixture demo account (no credentials, never executable). Keep off in production |
| `DISCOVERY_INTERVAL_MINUTES` | `0` (off) | When > 0, the worker runs read-only discovery for connected accounts on this interval |
| `LOG_FORMAT` | `text` | `json` for one JSON object per log line with request ids |
| `TOKEN_RATE_PER_MINUTE` | `120` | Per API token request limit (in memory, per process) |

Probes: `/health` is liveness (process up). `/ready` is readiness and returns
`{"ready": bool, "checks": {"database", "schema", "operator_schema", "config"}}`; point load balancer health checks
at `/ready` after migrating.

Migration: run `alembic upgrade head` to apply `0008_operator_v1` (additive). Until it runs, `/api/op/*` returns 503
`operator_store_unavailable` and everything else works. See `docs/ROLLOUT_PLAN.md`.

Backup and restore: take `pg_dump` before migrating and daily after. Restoring an old backup rolls the audit chain
back too, so keep the exported audit JSON Lines (`GET /api/op/audit/export`) and the latest `head_hash` outside the
database to show what happened after the backup. Not rehearsed by us.

Retention: nothing is purged automatically in v1 (see `docs/DATA_MODEL.md` for suggested periods).

Secret rotation: `JWT_SECRET` rotation signs everyone out. `FERNET_KEY` rotation requires re-encrypting stored
credentials and state (not automated; data encrypted with the old key cannot be read afterwards, so plan to re-connect accounts). API tokens: create a new token,
switch the sender, revoke the old one.

Reverse proxy: set a request body limit (for example 1 MB) on `/api/op/alerts/*`; the app itself does not enforce
one.
