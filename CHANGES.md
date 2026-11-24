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
| `docker-compose.yml` | + MinIO (dev S3) and its bucket init; S3/tofu env. `docker compose up --build -d` unchanged. |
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
