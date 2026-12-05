# Dora complete product experience (November 2026 specification)

Implements the attached product specification end to end on top of v5.3. New surface: `/console`; the existing
conversation app at `/` is unchanged apart from a console and Terms link in the user menu.

## Contexts and organizations
- Personal context and organizations as first-class contexts (`Org.is_personal`, `Membership`); the session token
  carries the active context and the API resolves it per request, so isolation needs no per-endpoint filter.
- Roles owner/admin/developer/viewer, workspace roles, teams, workspaces (production flagged), policy engine
  (organization baseline narrowed per workspace), invitations (expiry, resend, revoke, address match), audit log,
  billing without a fake integration, account deletion with a 30-day cancellable period.

## Cloud connections
- 15 fixed service categories per provider, 66 AWS managed policies, 46 GCP predefined roles, 34 Azure built-in
  roles, bundles, risk levels and elevated flags (`app/catalogs.py`).
- Fast / Secure / Organization methods with real per-provider setup payloads and verification (AWS STS + IAM,
  GCP service-account/testIamPermissions, Azure ARM). A connection is `connecting` until verification succeeds.
- Elevated selections require a Terms acceptance bound to the permission configuration hash (`app/terms.py`).
- Disconnect, revoke and account deletion are distinct; each states what remains in the cloud account.

## Cloud worlds and chat
- `/api/worlds*`: per-provider chat lists, explicit account/region switching, cross-cloud intent guard,
  approval-gated plans, attachments scoped to the context.
- Server-side AI provider chain with ordered fallback and an honest local helper when no key is configured
  (`app/ai_providers.py`, `app/cloud_chat.py`).

## Schema and tests
- Migration `0008_complete_product_experience` (additive).
- `tests/test_console.py` covers catalogs, summaries, Terms, contexts, invitation lifecycle, elevated permissions,
  world guards, the cross-cloud guard and policy enforcement.

## Conservative hardening, performance and benchmarks (November 27, 2026)
- **Workspace policy is enforced where connections are created and verified.** A workspace-level
  `allowed_providers` (or any workspace policy override) now applies to `/api/connections` and to verification, so a
  narrowing workspace policy cannot be bypassed by creating the draft under the organization baseline. Workspace
  viewers are refused by the existing role check.
- **Chat and account stay consistent across workspaces.** `bindings.resolve()` returns no account when a chat's bound
  account does not belong to its workspace (source `workspace_mismatch`) instead of silently falling back to another
  account; `switch`/`find_account` only consider accounts of the chat's workspace; moving a chat to another workspace
  without a compatible account is a 409; the context endpoint only offers accounts of that workspace; and planning
  (`deploy`) re-checks `use_cloud` in the workspace, so a workspace viewer can chat but cannot propose a plan.
- **AI provider failures are bounded and honest.** Each attempt has its own timeout (`DORA_AI_ATTEMPT_TIMEOUT`, 20 s
  by default) inside the turn budget, so one hung provider no longer consumes the whole request before fallback.
  Malformed JSON bodies, empty answers, missing candidates, invalid tool-argument JSON and non-object arguments are
  classified and either fall back or are reported - never executed as `{}`. The chat loop refuses a third identical
  tool call, never runs a tool whose arguments failed to parse, and says plainly when it stopped after the step limit.
- **Latency is measured where the work happens.** Chat turns record context, provider and per-tool durations (numbers
  only) in the audit log; Terraform jobs record `preflight`, `init`, `plan`, `plan_save`, `approval_wait`,
  `init_apply`, `apply`, `verify` and `job_total` on the plan. Approval waiting is reported separately from execution.
  The console shows the worker's real stage (Initializing, Planning, Awaiting approval, Applying, Verifying) instead
  of an invented percentage.
- **Deletion is complete.** The retention worker now also removes plans, jobs and Terraform artifacts (saved plans,
  generated files, outputs), resources, snapshots, channel codes and the S3 objects behind attachments, plans,
  generated files, outputs and snapshots; personal-context cloud connections are deleted, organization connections
  are retained but no longer attributed to the person, and audit rows are kept with the user id removed. Each account
  is purged in its own transaction, so one failure cannot block the others.
- **Migration 0008 is safer.** Boolean defaults use dialect-correct `true`/`false` (the previous `"0"`/`"1"` text
  defaults are invalid on PostgreSQL), and `downgrade()` drops the indexes it created before dropping their columns,
  which previously failed on SQLite batch migrations.
- **Catalog corrections:** `AmazonEKSClusterPolicy` is described as a cluster-role policy (not EKS management), and
  GCP `roles/secretmanager.admin` / `roles/cloudkms.admin` are labelled `admin` because they can change IAM policy
  on secrets and keys.
- **Benchmarks:** `benchmarks/bench_chat.py` measures the real server chat pipeline (simulated model latency) and
  `benchmarks/bench_infra.py` drives the real plan -> approval -> apply -> verify pipeline with a local fake OpenTofu
  binary (no cloud credentials, no real infrastructure). Neither is part of CI.
- **Real OpenTofu timings (opt-in):** `python benchmarks/bench_infra.py --real-aws --aws-test-account <12-digit id>`
  uses the real `tofu` binary and AWS provider to create one disposable, `force_destroy` S3 bucket in a dedicated test
  account, records real init/plan/apply/verify stage timings, then destroys it. It refuses to run without the explicit
  test-account flag, a matching STS identity and explicitly configured environment credentials, and cleanup is
  attempted even when a measured phase fails.

## Authorization audit and verification honesty
- Fixed: workspace roles were normalized with the organization roles, so a workspace `lead` became `viewer` and lost
  `approve`, `use_cloud`, `connect_cloud`, `manage_files` and `manage_memory`. Workspace roles now use their own
  vocabulary (`norm_workspace_role`), and plan approval no longer requires an organization admin, so a workspace lead
  can actually approve.
- Endpoint enforcement (previously calculated but not applied everywhere): connection setup could be edited by any
  member, private connections could be verified/revoked by other members, templates were downloadable by any member,
  chat reads crossed contexts, `tf/propose` ignored account sharing, the legacy `/api/audit` skipped redaction, and
  job logs were readable by viewers. Each now checks the effective permission and account ownership.
- Workspace scoping: creating a connection in a workspace requires `connect_cloud` *in that workspace*, workspace
  viewers cannot create one, and chats/accounts cannot be mixed across workspaces.
- Context isolation: chat reads and lists (v3, hybrid and cloud worlds) require the active context, so changing
  context never exposes another organization's chats.
- Verification now reports identity and permissions separately: `permission_verification` carries `identity_verified`,
  `permissions_verified`, `level`, `checked`, `unverified`, `reason` and `note`. AWS reports whether role policies
  could be inspected, GCP reports which roles were probed and which have no probe, and Azure reports role-assignment
  presence without claiming the assignment targets this principal. The console shows the distinction on each card
  and in the permissions dialog instead of calling everything "Verified".

---

# Dora v5.3: sign-in hardening and Firebase Hosting

Same design, layout and features. Details: `docs/AUTHENTICATION.md`, `docs/DEPLOYMENT.md`.

## Sign-in
- Fixed: the sign-in screen showed FastAPI's raw validation JSON (`[{"type":"string_too_short",...,"input":"..."}]`),
  including the typed password. Validation now lives in `app/authcore.py` and returns clear, translated messages
  ("Please enter a valid email address.", "Your password must contain at least 10 characters.", ...). The browser
  and server now agree on 10-200 characters (the browser said 8).
- Wrong password and unknown email get the same answer and timing. Duplicate sign-up is a 409 that doesn't repeat
  the address. Sign-in attempts are rate limited (429, configurable).
- New confirm-password field on sign-up, required by the server too (422 `confirm_required`; compared, never stored
  or logged) and accessible show/hide buttons on both
  password fields. The workspace name is labelled optional.
- Expired sessions return to sign-in with "Your session has expired. Please sign in again." (structured 401 codes
  `not_authenticated` / `session_expired`).

## Google / GitHub sign-in
- PKCE (S256), signed state bound to an HttpOnly cookie (login-CSRF protection), ID token audience/issuer/expiry
  checks, verified email required, email accounts linked instead of duplicated, clear messages for cancel, expired
  or stale attempts. Missing configuration hides the button and never affects email sign-in.

## Errors
- No raw errors anywhere: validation -> 422 `validation_failed` (field names only), database outage -> 503
  `service_unavailable`, unhandled -> 500 `server_error` with a request id (traceback in the server log only).

## Look
- The login screen's brown glow is now a subtle glow in Dora's accent colour.

## Firebase Hosting
- `firebase.json`, `.firebaserc` (`dora-ai-6ccc9`) and `scripts/build_hosting.py`, which builds `hosting/public/`
  from `app/static/` (the one frontend source) and points it at the existing HTTPS backend. Cache and security
  headers, per-release service worker cache, HTTPS-only API origin, nothing server-side or secret published.
- Backend: optional `FRONTEND_URL` and `CORS_ALLOWED_ORIGINS` (exact https origins parsed with `urlsplit`; http only
  for the exact hosts `localhost` / `127.0.0.1`; no wildcard, credentials, path, query or fragment; no CORS credentials).
  Unset = same-origin behaviour exactly as before. Not deployed: see `docs/DEPLOYMENT.md` for the commands.

## Tests
- `tests/test_auth.py`, `tests/test_hosting.py`, `tests/browser/test_auth_browser.py`. CI now runs the whole backend
  suite and checks the Hosting build.

# Dora v5.2: PR #6 integration fixes

Keeps PR #6's chat-first design (dark glass look, docked sidebar, single composer) and all of PR #5 (hybrid
Nano/cloud routing, App Check, offline drafts and recovery, snapshots, idempotent sync). Fixes the defects below.

## Workspace snapshots
- New `GET /api/hybrid/snapshots`: the user's stored snapshot (one per user, replaced in place) with stored/taken
  time, location (S3 or DB), size, reason, content hash and summary counts. The server reads the stored copy back
  to report whether it's readable. If it isn't, the response gives the specific code (`snapshot_download_failed`
  for S3 read errors, `snapshot_unreadable` for decrypt/parse errors) and the exception type. Nothing is deleted.
- `/snapshot/latest` returns those codes as a 502 and includes reason and size. Before, every failure was reported
  as `snapshot_download_failed`, and the browser swallowed restore errors.
- New Settings > Workspace snapshots page. It shows the server copy, this device's copy, the previous device copy
  and the sync state (matched by content hash: in sync, server newer, device newer, only on device, not downloaded,
  server unreadable). Actions: restore to this device (the replaced copy is kept as the previous copy), use the
  previous copy, and save a snapshot now (shows the real result). Offline and error states are shown as they are.
- A local cached copy no longer counts as synced. Sync state comes from comparing hashes with the server.
- Startup no longer waits for snapshot calls. Reconciliation runs in the background. A server copy is never
  replaced from a device copy, because new server snapshots are always built from live server data.
- A snapshot taken while a cloud account can't be read no longer replaces a complete one. The last-known resources
  for that account are carried forward and marked stale (`as_of`, `stale_targets`). If the previous copy can't be
  read, the store is refused with `snapshot_incomplete`.
- `startup`, `account_connected` and `restore` are now valid snapshot reasons. Before, `startup` was rejected.

## Navigation and layout
- One stylesheet replaces the base layout, the PR #6 "glass" layer (which forced dark mode and broke the theme
  switch), the persistent-nav patch and the `!important` override block.
- Root cause of the missing mobile menu: `@media(max-width:820px){body.chatmode #side{display:none}}`, plus a
  leftover block in the landing CSS that hid `#main` outside chat. Both are removed. Below 1024px the sidebar is a
  real drawer (scrim, Escape, `inert` when closed, closes on navigation). At 1024px and above it docks and can be
  collapsed, and the setting is remembered.
- `renderNav` used `$` instead of `$$` (TypeError), so nav clicks did nothing after the first render.
- Every destination has an address (`#/settings/accounts`, `/integrations`, `/appearance`, `/snapshots`,
  `/diagnostics`, `/activity`, plus projects, library, memories, explore and plans). Back and Forward work. Old
  addresses (`#/accounts`, `#/channels`, `#/diagnostics`, ...) redirect with `replaceState`. A sequence guard stops
  a slow page from overwriting a newer one.
- Every page shows a loading state, then either content or an error card with Retry.
- Removed dead duplicates: the second scrim, the back button, the memory drawer, `#ct` and the separate paste
  button (`+` opens the attach dialog). Dialogs close on Escape and when you navigate away.

## Startup and placeholders
- PR #6 rendered before translations loaded, so raw keys such as `offline.no_snapshot` appeared (14 browser tests
  failed on f9eec81). The app now waits for `dora:i18n-ready` (at most 2.5 s) and loads translations in parallel
  with `/me`.
- The suggestion chips come from the real templates. Placeholders show only while they load, and the row is removed
  if loading fails. The name and avatar come from `/me`. The chat list shows a loading state and an error with Retry.

## Interaction styles
- No Android blue tap flash (`-webkit-tap-highlight-color: transparent`). Keyboard focus gets a `:focus-visible`
  ring. Hover effects apply only on devices that hover. A neutral press state replaces the blue flash. Controls
  can't be text-selected by accident.
- Dark (default), light and system themes all work. The theme-color meta follows the theme.
- On phones (600px and below), dialogs open as bottom sheets. Safe-area insets are respected. The file picker
  button matches the other buttons.

## Translations
- About 90 new strings (navigation, settings, snapshots, errors) in all seven locales (en, es, fr, de, it, pt, sw).

## Tests
- `tests/test_snapshot_lifecycle.py` (8 backend tests) and `tests/browser/test_ui_shell.py` (15 browser tests).
# Dora v5.1: PR #5 follow-up fixes

- `enableOfflineAI()` no longer falls back to English. An unsupported language returns `language_unsupported`, nothing is downloaded and Nano is not reported as enabled for that language. The on-device self-test does the same.
- Offline turns and the on-device self-test accept only responses the SDK labels `inferenceSource: "on_device"`. Responses labelled `in_cloud`, or with no label, are discarded unread (`device_unverified`). They are never shown as Nano answers, saved as drafts or counted as Nano latency. `nanoGenerate()` no longer assumes `on_device` when the label is missing.
- Billing-required models (`gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`) were removed from the allowlist, so neither env vars nor Remote Config can select them. Defaults stay `gemini-3.5-flash-lite` / `gemini-3.8-flash`.
- README, TESTING.md, SUBMISSION.md and `.env.example` now describe the actual demo setup: Firebase AI Logic App Check enforcement Unenforced, `APPCHECK_ENFORCEMENT=unenforced`, and no reCAPTCHA key or debug token. Enforcing App Check is documented as optional.

# Dora v5: PR #5 review fixes

## Languages
- Gemini Nano uses only the Prompt API's supported languages (en, es, ja, de, fr). `NANO_LANGS`, `nanoLang()`, `expectedInputs` and `expectedOutputs` now agree; the same options go to `availability()` and `create()`. Unsupported languages are never mapped to English: Dora explains that on-device AI does not support the language, saves a draft and offers cloud Gemini on reconnect. Availability is checked per language.
- Cloud replies follow the language of the latest message (`content_lang`). Language detection uses Chrome's LanguageDetector, then script detection, then a heuristic.

## App Check
- New `APPCHECK_ENFORCEMENT` declaration and diagnostics states (disabled, not_configured, active, enforced, misconfigured, unverified). Missing reCAPTCHA keys with enforcement declared off is reported as intentionally disabled, not as an error. One token probe records only ok or the error code; tokens are never stored or shown.

## Models
- Model IDs are validated against `SUPPORTED_CLOUD_MODELS` (checked against the Firebase AI Logic model list on 24 Nov 2026) on the server and for Remote Config values in the browser. Fallback only goes to a distinct valid model. `model_not_found` is classified before overload and shown as a clear localized error.

## Latency
- Real measurements for cloud (start, first chunk, first text, model, total), Nano (availability, first chunk, total), UI (first visible, done), initialisation steps and Nano download, with last/median/p95. Timeouts are reported separately as limits.

## Reliability and security
- Per-key locks for drafts, offline turns and the chat cache; single-flight reconnect; sync drops only the synced turn ids; uid re-checked after awaits in snapshot take/restore; sign-out clears key cache and timers. Stop produces a "cancelled" result with the partial text and a retry. Diagnostics event names can no longer be overwritten by event data.
- S3 snapshot objects are Fernet-encrypted before upload (legacy plaintext still restores). docker-compose no longer defaults to a bucket name or fake credentials.

## Tests and docs
- 9 new backend tests (botocore Stubber S3 tests, App Check declaration, model allowlist, content language). New opt-in Playwright suite `tests/browser` (27 tests, simulated Nano and Gemini). TESTING.md rewritten without MinIO; device-only tests listed separately.

# Dora v4: genuine hybrid AI

## AI routing
- All of Dora's AI now runs through Firebase AI Logic in the browser. `/api/chat` and the server-side model loop are retired (`410 endpoint_retired`); the third-party model key and dependency are removed.
- Fast cloud model `gemini-3.5-flash-lite` for conversation, `gemini-3.8-flash` only for build requests and attachments, Gemini Nano (`ONLY_ON_DEVICE`) for offline single-turn work, `PREFER_ON_DEVICE` for summaries.
- Cloud model initialised once; Nano is not touched during online chat. Streaming, idle timeouts, one retry for transient faults, at most one model fallback, a 12-step tool budget. Quota, rate limit, overload, server error, timeout and network failures are classified separately.
- Chat channels (Telegram, Slack, WhatsApp) handle plan commands and notifications; free-text chat points to the web app.

## Snapshots and offline
- `app/snapshots.py`, `WorkspaceSnapshot` model, migration `0007`: build, content hash, meaningful-state check, stable S3 key per user, upload-then-replace, structured upload errors.
- `POST /api/hybrid/snapshot`, `GET /api/hybrid/snapshot/latest`, `POST /api/hybrid/offline/sync` (idempotent), `POST /api/hybrid/summary`.
- Browser: automatic first snapshot, 5-minute refresh, refresh after plans, deployments, account changes and reconnect; encrypted IndexedDB copy; four snapshot states and "Saved X ago". Fixed a race where concurrent first use could create two local keys and leave the cached snapshot unreadable.
- Offline turns and drafts are kept locally and synced on reconnect; the reconnect dialog continues drafts in their original chat.

## Product
- Structured error codes with localized explanations and Retry / Answer from snapshot / Save as draft. Translations in `app/static/locales/` (en, fr, it, sw, es, de, pt) with a language picker; `app/static/i18n.js`.
- The chat no longer advertises its architecture: no source badges or model names; status pill says Dora is ready / Offline / Reconnecting. A Diagnostics page (user menu) shows `inferenceSource`, models, App Check, device model state, snapshot states, events and self-tests.
- Login only on an explicit Sign in click; Enter does not submit; duplicate requests are blocked.
- User messages appear immediately, replies stream, a Stop button cancels.
- Hash router with distinct Chat, Projects, Library, Memories, Cloud accounts and Diagnostics destinations; Memories is a drawer.
- Dark theme fix for cards and forms on the Projects, Accounts and Diagnostics pages.
- Tests: `tests/test_hybrid.py` (snapshot, sync, errors), `tests/test_locales.py` (key and placeholder parity).

# Dora v3: exactly what changed

## Untouched (byte for byte)
`aws.py`, `azure_cloud.py`, `gcp_cloud.py`, `actions.py`, `approvals.py`, `executor.py`, `security.py`, `chanutil.py`,
`db.py`, `worker.py`, `channels_api.py` (link codes, unlink and the approvals toggle already existed), migrations
0001-0004, all v2 tests, `requirements.txt`. Auth, orgs, roles, encrypted keys, 24h expiry, audit log, durable
queue/worker, destroy/replace/stop/terminate web-only, chat approvals OFF by default (admin-only, non-destructive,
digest required) all behave as before. GitHub repo integration is still NOT built.

## Edited (minimal, additive)
| File | Change |
|---|---|
| `Dockerfile` | OpenTofu binary instead of Terraform 1.9.8 (BSL). `TERRAFORM_BIN=tofu`. |
| `docker-compose.yml` | S3/tofu env (MinIO was removed in v5; S3 is off by default locally). `docker compose up --build -d` unchanged. |
| `.env.example` | + S3, agent, OAuth settings. |
| `config.py` | + S3, memory, OAuth, agent settings. |
| `models.py` | + columns (user name/defaults, account owner/shared, chat title/pin/binding/summary, plan provider/region/hash_v, artifact assets/S3 keys, workspace region); + tables attachments, memories, resources, templates. |
| `migrations/0005` | All of the above + pg_trgm search indexes + Explore templates seed. Not reversible by design. |
| `planning.py` | `plan_digest` supports hash **v2** (user+org+provider+account+region+config+assets+plan+state+generated files). v1 plans verify exactly as before. |
| `tfpolicy.py` | Loosened as approved: `archive` provider; `file()`/`templatefile()`/`filebase64*()`/`filemd5()` only on literal `assets/` paths (no absolute, no `..`, no other folder, templates are re-checked); `archive_file` confined to assets/ with a relative output path; region binding. Still banned: provisioners, `external`, `http`/`local` data, backends, import, modules, credentials, dynamic paths, fileset/abspath. |
| `terraform.py` | OpenTofu; per-plan region env; assets restored and hash-verified; generated build files saved and verified; plan blobs/outputs in S3; execution-time binding re-check; friendly permission blocks; preflight; resources, outputs and "past deploy" memory recorded. |
| `tfservice.py` | `propose_bound` (account/region come from the chat binding, never from the model), assets, secret scan, `retry_plan`. |
| `agent.py` | Persona text kept; the catalog/HCL paragraphs were replaced to describe the generic `deploy` flow. New tools: get/switch context, deploy, read_attachment, remember, search_memory, web search. The 12-action `propose_plan` tool is no longer offered to the model (code and API remain). |
| `api.py` | Accounts: per-user visibility + sharing; chat: attachments, secret redaction, memory save; plan JSON gets provider/region. |
| `channels.py` | Uses the shared memory save, redacts secrets, friendly permission text, "blocked" notifications, help text. |
| `main.py` | New routers, /static, migration check. |
| `static/index.html` | New UI (screenshots). Terraform tab removed from the UI. Channels, Accounts, Plans, Audit kept (Plans/Audit/Channels under the avatar menu). |

## New
`storage.py` (S3+KMS), `secretscan.py`, `bindings.py`, `permissions.py`, `memory.py`, `memwindow.py`, `regions.py`,
`oauth.py`, `v3_api.py`, `static/dora-icon.png`, `static/dora-hero.png`, `infra/README.md`, `TESTING.md`, tests `test_v3_*.py`.

## Behaviour you should know
- **Accounts are private by default.** Existing accounts stay org-wide (migration sets shared=true). New accounts belong to
  the admin who connects them and are shared only if ticked. A plan can only run on an account its creator may use.
- **Permission check:** exact pre-apply checks are impossible for arbitrary resources. Dora (a) simulates the permissions
  the AI declares (AWS IAM simulation, GCP testIamPermissions; Azure is reactive), and (b) converts any AccessDenied
  during plan/apply into the fix card (policy JSON + steps + Retry). Retry creates a fresh plan for a new approval.
- **Verification** = a fresh refresh+plan against the real cloud APIs must show no differences.
- **Azure/GCP region:** their accounts have no region, so the chat needs one (ask "use westeurope").
- One exception to "one region": an aliased AWS provider in us-east-1 (CloudFront certificates).
- Secrets: pasted files with secrets are blocked and never stored; secrets typed in chat are redacted before storage.

# Automation and trust foundation (November 28, 2026)

Additive on top of the product experience. Migration `0009_automation_and_trust`; nothing existing is removed.

## Plan comprehension, grounded cost and least privilege
- The saved plan now carries a per-resource diff (`tf.changes`): create/update/replace/delete, destroy-then-create
  downtime, likely data loss, sensitive attribute names (never values) and a plain-language summary. Approval cards and
  the plan detail view render it instead of prose alone.
- Cost is derived from the plan with a dated us-east-1 list-price table (`app/pricing.py`), not typed by the model.
  Usage-based services produce a range; unknown resource types are listed as unpriced instead of free; Azure/GCP get an
  explicit "no bundled price table" answer.
- Least privilege is derived from the configuration and the saved plan (`app/leastprivilege.py`), stored on the plan,
  shown in review with a ready-to-paste IAM policy, and enforced against the organization's `allowed_actions`
  allowlist at proposal time and again at apply time.
- Approval controls: a monthly `cost_budget_usd` per plan (with an explicit over-budget phrase), a production
  `change_window` (days/hours/timezone), `production_approvals_required` (distinct approvers, recorded in
  `plan_approvals`), and optional `segregation_of_duties` (the proposer cannot approve). Every decision is audited.
- Terraform state durability: rolling encrypted state backups (`tf_state_backups`, object storage when configured,
  database fallback otherwise), download of the real `terraform.tfstate`, restore and validated import. A restore is
  refused while the workspace is busy.

## Automation
- New persisted product area: `automation_templates`, `automations`, `automation_versions`, `automation_runs`,
  `automation_steps`, `notifications`; scheduler and run worker in `app/automation_engine.py`; typed definition
  validation in `app/automation_spec.py`; AI design/investigation in `app/automation_ai.py`; API in
  `app/automation_api.py`; console surface in `app/static/automation.js`.
- Levels 1 (read-only), 2 (plan-only) and 3 (approval-gated, needs the `approve` permission). No level can apply a
  change itself: plan steps create an ordinary plan through `tfservice.propose_bound` and go through the existing
  approval, executor and verification path.
- Durable scheduling inside the existing worker (DB-backed claims + leases, no in-memory timers), bounded retries and
  timeouts, one active run per automation, per-workspace automation cap and per-automation daily run cap.
- **Lease recovery and fencing** (migration `0010`): a run left `running` by a crashed worker is reclaimed atomically
  once its lease expires (`recovered` counter, audited), the in-flight step is retried while completed steps are kept,
  long steps renew the lease from a heartbeat thread (a failed renewal is logged once per step and two consecutive
  failures count as ownership loss, so the step is discarded rather than silently outliving the lease), and every
  worker write is fenced by a conditional ownership update that also requires the lease to still be valid, so neither
  a worker that lost its lease nor a late heartbeat can overwrite the replacement's work or revive an expired lease. Runs abandoned more than five times
  fail instead of looping, and the scheduler repairs `active_run_id` references that point at deleted or finished
  runs, so an automation is never blocked by a stale reference.
- Ten backend-executable templates (health, security, exposure, inventory, cost, backups, idle resources, weekly
  report, configuration review, remediation plan). Descriptions state what is not available (billing API, cloud event
  streams, metrics) instead of implying it.
- In-app notifications, full run history with per-step outputs and reports, and automation plans linked back to the
  run that produced them. A cancelled run shows an earlier attempt's error in a separate, labelled box instead of
  presenting it as the cancellation reason.
- The automation list endpoint applies workspace visibility to automations, recent runs and failure statistics, and
  refuses an explicitly requested workspace the member cannot see, so a developer's dashboard cannot expose another
  workspace's automations or run errors.
- New AWS read-only inspection targets: `rds` and `backups` (backup retention, latest restorable time, AWS Backup
  vaults and recovery points).
- `alembic upgrade head` is required; the worker (`python -m app.worker`) now also runs the automation
  scheduler/worker thread. See `docs/AUTOMATION.md`.
