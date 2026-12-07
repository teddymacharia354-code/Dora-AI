# Test script (the 10 scenarios)

Setup: `cp .env.example .env`, fill `JWT_SECRET` and `FERNET_KEY`. Keep `APPCHECK_ENFORCEMENT=unenforced` with no
reCAPTCHA key or debug token (the demo's Firebase AI Logic App Check enforcement is Unenforced), then
`docker compose up --build -d` and `curl localhost:8000/health` -> `{"ok":true}`. Open http://localhost:8000.
Automated: `docker compose run --rm api pytest -q` (see "Automated backend tests" below).

1. **Web login** - Continue with Email, Create workspace (Google/GitHub buttons show only if configured). Try a
   9-character password ("Your password must contain at least 10 characters."), a mismatched confirmation ("Your
   passwords don't match. Please try again.") and the eye button; then sign in with a wrong password.
2. **Connect AWS** - Cloud Accounts, Validate and connect (region us-east-1). Sidebar shows "AWS - us-east-1".
3. **Static portfolio** - New Chat: "build a static portfolio website". Approval card appears; Approve; wait for
   "Done", with the CloudFront URL and the line "re-checked against the cloud API".
4. **User-data EC2** - "+ Paste your files", paste a user-data script, "launch a web server with this user-data".
   Check the card lists the instance and the file; approve; open the output IP/URL.
5. **Lambda from description** - "create a lambda that returns the current time as JSON". Dora writes the code,
   the card shows handler.py under files; approve; ask "invoke it" (inspect) or open the function in the console.
6. **Azure on AWS account** - "create a storage account on Azure". With only AWS connected: "Connect Azure first in
   Cloud Accounts." No plan appears. (If a plan with azurerm resources is forced onto an AWS chat, the server rejects
   it at proposal and again at execution.)
7. **Missing permission** - remove `s3:CreateBucket` from the test user, build a bucket. Card: "Missing
   s3:CreateBucket", steps, exact policy JSON, Copy, Retry. Fix IAM, press Retry, approve the new plan.
8. **Memory** - open an old chat from the sidebar, ask "what happened?". Dora answers from the last 10 messages in
   full, the rolling summary of older ones and the live plan list (names, URLs, status).
9. **Telegram** - Channels, Generate link code, send `link CODE` to the bot, ask "what's my account?" then a build.
   You get the approval request and result in Telegram; chat approvals stay off unless an admin enables them.
10. **Per-chat switching** - connect a second account "AWS prod". In chat A: "switch to AWS prod eu-west-1".
    Header shows "AWS prod - eu-west-1"; the next plan card says AWS prod / eu-west-1. Chat B still shows the
    old account/region. Tick "Make this my default" in the switcher to change new chats.

Secret scanning: paste a file containing `AKIA...` or `password = "..."`: the chip turns red, the file is not stored,
and nothing deploys. Pasting a secret in the message text is redacted before it is saved or sent to the model.


# Hybrid acceptance tests (v5)

## Automated backend tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

These use a temporary SQLite database and never contact AWS, Firebase or Gemini. They cover snapshot dedup,
upload-then-replace, failed uploads, offline sync idempotency, the retired `/api/chat` endpoint, structured error
codes, locale key parity, App Check enforcement declarations, the model allowlist and the reply-language rule.

`tests/test_auth.py` covers sign-up/sign-in validation messages, the same answer for wrong passwords and unknown
emails, duplicate accounts, rate limits, expired sessions, the clean 422/500 error shapes (no input values, no
tracebacks), Google sign-in (state + PKCE + cookie, cancel, forged state, expired code, unverified email, ID token
audience, linking without duplicates, missing configuration not breaking email sign-in) and CORS (exact origins
only, no wildcard, no credentials). `tests/test_hosting.py` covers the Firebase Hosting bundle (layout, API origin
injection, HTTPS-only, nothing secret or server-side published, per-release service worker cache) and the
`firebase.json` cache and security headers.

Browser tests (`DORA_BROWSER_TESTS=1 python -m pytest tests/browser`), `tests/browser/test_auth_browser.py`: password
eye toggle (keyboard, ARIA, never submits), every sign-up message, server errors never shown as JSON, sign-up then
sign-in, wrong password, existing account, expired session notice, OAuth error fragments and the mobile layout.

### S3 snapshot storage (no real bucket, nothing deleted)

Snapshots go to `org/<org_id>/snapshots/user-<user_id>.json` with a single `PutObject` per change. The body is
Fernet-encrypted before upload (on top of bucket SSE). Because S3 replaces an object atomically, a failed PUT leaves
the previous snapshot in place. Dora never calls `DeleteObject` on snapshots.

| Test (tests/test_hybrid.py) | What it proves |
|---|---|
| `test_s3_snapshot_uses_stable_key` | One stable key per user; later snapshots overwrite it |
| `test_s3_put_uses_stable_key_and_sse_with_stubbed_boto3` | A real boto3 client with a botocore `Stubber` gets exactly one `PutObject` with the expected bucket, key, content type and `ServerSideEncryption` |
| `test_s3_access_denied_keeps_previous_snapshot_with_stubbed_boto3` | `AccessDenied` from S3 returns `snapshot_upload_failed`, and the latest stored snapshot is still the previous one |
| `test_s3_snapshot_is_encrypted_and_legacy_plaintext_still_loads` | Uploaded bytes are not readable JSON, and older plaintext objects still restore |
| `test_failed_upload_keeps_previous_snapshot` | A storage error never replaces the last good snapshot |
| `test_snapshot_code_never_deletes_objects` | The snapshot code path has no delete call |

### Manual S3 check (optional)

Use a dedicated throwaway bucket, or a prefix that holds no user data, and an IAM user limited to
`s3:PutObject`/`s3:GetObject` on that bucket. Never point tests at a production bucket, never use real user accounts,
and never delete objects as part of a test (let a lifecycle rule expire the test bucket).

1. Set `S3_BUCKET=<throwaway-bucket>`, `S3_REGION`, and credentials for the test IAM user. Register a new test user,
   connect a test cloud account and wait for "Saved just now". Then
   `aws s3api head-object --bucket <throwaway-bucket> --key org/<org>/snapshots/user-<id>.json` shows
   `ContentType: application/octet-stream` and the SSE header.
2. **Failed upload.** Restart the API with `S3_ENDPOINT_URL=http://127.0.0.1:9` (nothing listens there), or attach an
   IAM policy that denies `s3:PutObject`. Trigger a snapshot (deploy something or wait 5 minutes). The status panel
   shows the upload error, the previous snapshot is still listed as uploaded, and the local IndexedDB copy still works
   offline. Remove the override or deny; the next snapshot uploads and replaces the object.

## Automated browser tests (simulated Nano and Gemini)

```bash
pip install -r requirements-dev.txt && python -m playwright install chromium
DORA_BROWSER_TESTS=1 python -m pytest tests/browser -q
# optional: DORA_CHROME=/path/to/chrome
```

The suite starts the real app (uvicorn + temporary SQLite + `alembic upgrade head`), registers a fresh test user for
each test, and loads the real Firebase JS SDK from gstatic (cached in `tests/browser/.cache/`). What is simulated:

- **Gemini (cloud):** `firebasevertexai.googleapis.com` is answered by a local fake that streams SSE chunks, returns
  HTTP errors such as 404 model-not-found or 500, or hangs. No real Gemini call is made and no quota is used.
- **Gemini Nano:** an init script installs a fake `LanguageModel` (availability, create, prompt, promptStreaming) and
  records every options object the SDK passes. This proves Dora's language options, routing and error handling. It
  does not prove that Nano runs on any device.
- **Firebase Installations / Remote Config:** mocked. App Check and Analytics network calls are blocked.

Covered: Nano language options for en/es/ja/de/fr, unsupported languages never sent to Nano, Nano
unavailable/absent, per-language diagnostics, streaming, build request to the capable model with one fallback,
model-not-found errors (en/fr), bounded retries on 500, Stop/cancel with retry, offline drafts and the reconnect
dialog, concurrent draft writes, snapshot recovery on a new device, browser restart while offline (service worker),
App Check disabled/declared/rejected states with no token leak, Remote Config model allowlist, and latency metrics.

### UI shell and snapshot page (tests/browser/test_ui_shell.py)

| Test | What it proves |
|---|---|
| `test_every_destination_renders_its_page` | Every route (including all settings subpages) renders its own heading, no raw translation keys and no page errors |
| `test_sidebar_items_navigate_and_mark_active` | Each sidebar item opens its page and is the only one marked `aria-current` |
| `test_back_forward_and_alias_redirects` | Back/Forward across pages and subpages; old addresses redirect in place |
| `test_mobile_drawer` | 360x740 touch: drawer opens, closes with Escape, the scrim and navigation; `inert` when closed; no horizontal overflow |
| `test_desktop_sidebar_collapse_persists` | 1366x768: the collapse setting is saved and restored after reload |
| `test_interaction_styles_no_tap_glow_but_keyboard_focus` | Tap highlight is transparent; keyboard focus shows a ring |
| `test_theme_control` | Light/dark switch works and persists |
| `test_snapshots_page_shows_the_real_server_copy_and_restores_it` | A new device sees the server's real snapshot (hash, location), restores it, and becomes "in sync" |
| `test_snapshots_page_reports_an_unreadable_server_copy` | An unreadable S3 copy shows its metadata and error, with no restore button |
| `test_no_horizontal_overflow[...]` | 360, 412, 768, 1366 and 1920 px wide: chat, settings, snapshots, accounts and explore fit without horizontal scrolling |
| `test_dialogs_close_on_escape_and_navigation` | Dialogs don't stay open on top of another page |

Backend: `tests/test_snapshot_lifecycle.py` covers the listing endpoint (no snapshot, readable with counts, S3
GetObject failure, Fernet key mismatch), the `startup` reason, and carrying forward stale resources instead of
replacing a complete snapshot with a degraded one (or refusing the store if the previous copy can't be read).

### Checking a real deployment's snapshot (read-only)

Signed in as the affected user, open Settings > Workspace snapshots, or call `GET /api/hybrid/snapshots`. If the
copy is unreadable, `error` is `snapshot_download_failed` (the instance can't read the S3 object: check
`s3:GetObject`, and `kms:Decrypt` if the bucket uses a KMS key) or `snapshot_unreadable` (the object was read but
couldn't be decrypted: check that `FERNET_KEY` matches the one used when it was written). `detail` gives the
exception type. These checks read only; they never write or delete.

## Tests that need a compatible physical Chrome device

These cannot be automated here and have **not** been run as part of this PR. They need real hardware:

- Desktop Chrome 148+ (Prompt API on by default). Chrome 139-147 needs `chrome://flags/#prompt-api-for-gemini-nano-multimodal-input`
  (renamed `#prompt-api-multimodal-input`; the old name redirects).
- Windows 10/11, macOS 13+, Linux, or ChromeOS on Chromebook Plus. **Not Android, iOS or other mobile.**
- At least 22 GB free on the Chrome profile volume; GPU with more than 4 GB VRAM, or CPU with 16 GB RAM and 4+ cores.
- An unmetered connection for the first model download.

| Check | How | Expected |
|---|---|---|
| Nano availability and download | Diagnostics > Check all Nano languages, then Download Gemini Nano | Each of en/es/ja/de/fr shows `available` after download; progress is shown |
| Enable in an unsupported UI language | Language > Kiswahili, then Download Gemini Nano | Message that on-device AI is not available in Swahili; nothing downloads; Nano is not shown as enabled |
| Only verified on-device output | On-device self-test and an offline question | Results come only from responses labelled `on_device` |
| On-device answers per language | Offline, ask a question in each supported language | Reply in the same language, event `inferenceSource: on_device` |
| Unsupported language offline | Offline, ask in Swahili or Italian | Clear message naming the language and the supported ones; the request is saved as a draft and offered for cloud Gemini on reconnect; no Nano call |
| Nano latency | Diagnostics > Latency | `nano.first_chunk_ms` and `nano.total_ms` have real values; `init.nano_download_ms` after a download |
| On-device summaries | Long chat online with Nano available | `summary` events show `on_device` (PREFER_ON_DEVICE); unsupported languages use the fast cloud model |

## Manual tests

0. **Diagnostics self-test.** User menu > Diagnostics. Test cloud model (expect `inferenceSource: in_cloud`), Test
   on-device model (expect `on_device` on a compatible device, otherwise a clear "not available" or "language not
   supported"; a reply not labelled `on_device` is reported as `device_unverified`, never as a pass), Test hybrid
   routing. **App Check (demo configuration):** with `APPCHECK_ENFORCEMENT=unenforced` and no reCAPTCHA key, the App
   Check card shows `disabled` (intentional, not an error) and Test cloud model succeeds with observed
   `accepted_without_token`. No reCAPTCHA key or debug token is needed. Other states (`active`, `enforced`,
   `misconfigured`) only apply if you enforce App Check yourself (README > App Check). The card never shows a token
   value.
1. **Login.** Continue with Email, type the email and password, press Enter: nothing is sent. Click **Sign in** once:
   exactly one `/api/auth/login` request (DevTools > Network). Double-clicking does not send a second one.
2. **Immediate chat.** Send a message: it appears at once, a thinking line shows progress, the reply streams in. Stop
   cancels it, shows "Stopped." with what had arrived, and Retry works.
3. **Internet outage mid-project.** Connect an account, have a plan in a chat, wait for "Saved just now". DevTools >
   Network > Offline. The pill shows Offline within a few seconds. Ask "what's running?" (answered from the snapshot by
   Nano on a compatible device, or honestly "offline assistance unavailable" plus facts copied from the snapshot) and
   "add a second bucket for backups" (saved as a draft). The Network tab shows no request to
   `firebasevertexai.googleapis.com` while offline.
4. **Model outage.** Set Remote Config `cloud_model_deep` to a non-existent model: Dora ignores it (it is not on the
   allowlist) and logs `model.rejected`. To simulate an outage, block `firebasevertexai.googleapis.com` in DevTools >
   Network request blocking and send a build request. Dora shows a localized explanation with Retry / Answer from
   snapshot / Save as draft and never an invented answer. Diagnostics > Latency shows measured values (time to first
   chunk, total, model time); "Configured limits" lists timeouts separately and they are not measurements.
5. **Snapshot upload failure.** See "Manual S3 check" above (no MinIO; local compose leaves S3 off by default).
6. **Browser restart while offline.** Go offline, close Chrome completely, reopen Dora. The app opens from the service
   worker, the sidebar shows cached chats, the pill says Offline with the last snapshot time, and offline questions
   still use the cached snapshot.
7. **Reconnect with a queued draft.** From test 3 or 6, go back online. The pill shows Reconnecting, then Dora is
   ready. Offline turns are saved to their chats, a fresh snapshot is taken and the "You're back online" dialog lists
   the draft with Send / Delete / Later. Send continues it in the original chat against live cloud state.
8. **Languages.** User menu > Language > Français (or Italiano, Kiswahili). Navigation, status, errors, offline notices
   and the reconnect dialog switch language. Cloud replies follow the language of your latest message. On-device AI is
   used only for English, Spanish, Japanese, German and French (the Prompt API's supported languages). Other languages
   are never silently answered in English.

## Console and product-experience tests

`python -m pytest -q tests/test_console.py` covers the new surface without any cloud credentials:

- provider catalogs have 15 categories each, the documented policy counts and correct elevated flags;
- permission summaries are derived from the selected entries, not from the click path;
- Terms acceptance is recorded and reported by version; the doc and console pages are served;
- personal and organization contexts are listed, entered with a new token and stay isolated;
- an invitation can be previewed, refuses an unverified or wrong account, and produces exactly the invited member;
- an elevated AWS selection without acceptance is refused, and with acceptance records the hash-bound acceptance
  while the connection stays `connecting` until verification;
- worlds report `not_connected` and refuse to create a chat without a verified connection; unknown providers 404;
- cross-cloud requests are detected instead of silently switching; organization policies narrow effective
  permissions and reject invalid values.

Not covered automatically (needs real cloud credentials): STS/ARM/Google API verification. Those paths fail closed
and report `verification_unavailable` when Dora's own verification identity is not configured, which is tested.

## Hardening and migration tests

```bash
python -m pytest -q tests/test_hardening.py tests/test_migrations.py
```

- workspace policies narrow `allowed_providers` for connection creation and verification;
- a chat never resolves, switches to or keeps an account from another workspace; a workspace viewer cannot deploy;
- provider fallback on empty/malformed answers, per-attempt timeout, invalid tool arguments, repeated tool calls and
  loop exhaustion;
- account deletion removes chats, plans, artifacts, resources, snapshots and files, and anonymizes audit rows;
- Alembic 0007 -> 0008 -> 0007 runs against a legacy database with real rows and keeps them intact.

## Benchmarks (not part of CI)

```bash
python benchmarks/bench_chat.py     # server chat pipeline, simulated model latency
python benchmarks/bench_infra.py    # plan -> approval -> apply -> verify, local fake OpenTofu
```

Both print p50/p95 or stage timings and exit non-zero if the pipeline breaks. They use no cloud credentials and never
create real infrastructure, so their provider timings are simulated; server, database, tool and subprocess timings are
real. Set `BENCH_REPEATS` to change the number of chat repetitions.

### Real OpenTofu timings against a disposable AWS test account

The infrastructure benchmark can measure real OpenTofu stages instead of the fake binary. It is opt-in and refuses to
run unless a disposable test account is named explicitly and verified:

```bash
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...   # AWS_SESSION_TOKEN for temporary credentials
python benchmarks/bench_infra.py --real-aws --aws-test-account 123456789012 --aws-region us-east-1
```

- `--aws-test-account` is mandatory with `--real-aws`; the script exits non-zero if it is missing, is not a 12-digit
  account id, or if the credentials do not belong to exactly that account (checked with STS before anything runs).
- Credentials must be set explicitly in the environment; profiles and instance roles are not used, and nothing is
  printed.
- It creates one `dora-bench-<account>-<timestamp>` S3 bucket with `force_destroy = true`, records the real
  init/plan/apply/verify timings, then plans and applies a destroy. Cleanup runs even if a measured phase fails, with a
  direct bucket deletion as a fallback.
- Point it only at a dedicated, disposable AWS account: the account you name is the account that gets modified.
- Run it with the real `tofu` binary installed (or set `TERRAFORM_BIN`). The first run also downloads the AWS provider
  unless `TF_PLUGIN_CACHE_DIR` points at an existing cache.

`python -m pytest -q tests/test_benchmarks.py` covers the guards without any credentials: missing test-account flag,
invalid account id, missing explicit credentials, and the default simulated mode.

## Automation and trust layer

`python -m pytest -q tests/test_automation.py tests/test_trust.py` runs 55 tests on a real SQLite database. The only
simulated pieces are provider inspection and the AI functions (monkeypatched); scheduling, leases, execution,
approvals and HTTP authorization are production code. No test creates cloud resources or calls a real AI provider.

Manual end-to-end check (needs a worker and a configured AI provider for the AI parts):

1. `alembic upgrade head`, then `python -m app.worker` in one terminal and the API in another.
2. Console → Automation → New automation: pick **Weekly resource inventory** (no AI needed), choose the AWS account
   and activate. The card shows the next run time computed in its timezone.
3. **Run now**. Open the run: steps move from queued to running to completed, and the report lists the buckets,
   instances and databases that were actually read. Nothing is changed.
4. Try **Prepare a remediation plan** (level 2). The run ends `waiting_approval`; the plan appears in Plans with the
   run recorded as its origin, and applying it still needs a normal approval.
5. Try **Create with Dora**, review the generated steps, edit the name or schedule, then activate. With no AI provider
   configured the endpoint answers "No AI provider is configured…" and templates still work.
6. Pause the automation: `next_run_at` becomes empty and no new run starts. Resume restores the schedule.
7. A second user in another organization cannot open the automation (404), and a workspace viewer cannot create or run
   one (403).

Trust layer: open a Terraform plan and check **Review details** — the change list, the dated cost estimate with its
source, and the derived cloud actions. A plan above the workspace budget requires the exact over-budget phrase; a
production plan obeys the change window and the required number of approvers. Project state can be downloaded and a
backup restored from the project's backups endpoint (`GET /api/projects/{id}/backups`).

## Infrastructure intelligence (DII) and Relate

```sh
python -m pytest -q tests/test_dii_*.py tests/test_migrations.py tests/test_hosting.py
node --check app/static/dii.js
```

`tests/test_dii_relate.py` opens a real per-organization Relate directory when the native wheel is installed and is
skipped otherwise. The other DII tests use SQLite and a stubbed or in-memory store. Provider inventory tests use
synthetic API payloads; no test reads a real cloud account.

Manual end-to-end check (needs `DORA_GRAPH_ROOT`, migrations through `0013`, the API and `python -m app.graph.worker`):

1. Console → Infrastructure. Choose a connected account, enter the region and **Discover**. The list shows bounded
   observations and names any provider category that was partial or unavailable.
2. Open a resource. The map shows dependents or dependencies with evidence, confidence and observation time. A stale
   observation is labelled; the note box saves a private note for this user only.
3. Open a saved Terraform plan → **Review details** → **Observed change impact**. Resolved changes show dependent and
   dependency paths; unresolved or ambiguous changes say so instead of guessing.
4. A workspace-scoped connection is not offered outside its workspace, an organization-wide connection follows the
   workspaces the member can see, and another organization's resource keys return 404.
