# Dora AI

Dora is an AI-assisted multi-cloud infrastructure engineering platform. Teams use it to discover and investigate cloud resources, prepare plans, and review proposed changes across AWS, Azure and Google Cloud. Infrastructure changes require explicit human approval.

Built by Teddy Macharia, Nyahururu, Kenya. Licensed under Apache 2.0.

## Neo4j Relate Hackathon entry

Cloud teams can list resources from provider consoles and still struggle to tell which dependent services could be affected by a change. Dora Infrastructure Intelligence (DII) collects bounded observations from connected cloud accounts and shows the dependency paths and provider evidence behind an impact assessment. Dora keeps its existing human approval requirement for infrastructure changes.

**What changed for Relate.** Work began December 6, 2026. The entry adds canonical observations and relationship evidence, a transactional outbox and retryable graph projection, tenant-local Relate storage, scoped dependency and impact queries, and the evidence, coverage, and Ask Dora experience in Infrastructure Intelligence. Dora already had its authentication, organizations and workspaces, cloud account connections, OpenTofu plans and approvals, AI chat and offline features, snapshots, and automations. The earlier Firebase work described below is reused product functionality. OpenAI Codex significantly assisted with implementation, review, troubleshooting, tests, and submission documentation.

### Judge quick start

The package includes a persistent Relate directory seeded exclusively from a four-resource simulated fixture. Use Python 3.11. No account, AWS access, model key, or database server is needed.

```sh
cd demo/dii-relate
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py --graph judge-graph --read-only --query inventory
.venv/bin/python demo.py --graph judge-graph --read-only --query dependencies --resource portal --direction upstream
.venv/bin/python demo.py --graph judge-graph --read-only --query impact --resource database
.venv/bin/python demo.py --graph demo-graph
.venv/bin/python -m unittest discover -v
```

The hypothetical database change shows a confirmed direct dependency, an inferred direct dependency, and a confirmed two-hop Storefront path. Every example result is labelled simulated and includes the evidence field, confidence, method, and example timestamp. [Standalone judge package](demo/dii-relate/README.md)

### Relate storage and graph model

Dora embeds `relate-db==1.4.0` for directed, bounded Cypher traversals. PostgreSQL retains canonical inventory, relationship evidence, and the outbox. The worker projects stable keys into Relate and acknowledges an event after graph commit, so projection can be retried or rebuilt from canonical data. Each organization has a private directory under `DORA_GRAPH_ROOT`. On the current EC2 deployment the host root is `/var/lib/dora-relate/graphs`, mounted as `/var/lib/dora/graphs`. The worker writes the store and the API opens read-only snapshots. Queries recheck canonical organization, account, workspace, and provider access.

The graph schema describes `Organization`, `Workspace`, `CloudAccount`, `CloudResource`, `InfrastructurePlan`, `Approval`, `Execution`, `Automation`, and `AutomationRun`, with schema and projection markers. Provider adapters currently emit `ATTACHED_TO` for allowlisted references such as a subnet or security group attachment or a cloud resource's parent grouping. The schema reserves types such as `DEPENDS_ON`, `CONTAINS`, `ROUTES_TO`, `READS_FROM`, `WRITES_TO`, and `AFFECTS` for other relationship semantics. The judge fixture uses `DEPENDS_ON` to illustrate application paths. Canonical edge evidence includes provenance, method, field, confidence, observation time and version. [Graph design, coverage and recovery](docs/INFRASTRUCTURE-INTELLIGENCE.md)

### Run discovery, dependency queries and impact in Dora

Use the isolated local setup in the operations guide if you have access to the full product source. Run `alembic upgrade head`, then start the Dora API and `python -m app.graph.worker` with the same `DATABASE_URL` and `DORA_GRAPH_ROOT`. In the browser, sign in with an authorized user, choose the correct organization and workspace, and open **Infrastructure Intelligence**. Select your verified cloud connection and a supported region, then choose **Discover**. Wait for projection, select a resource, switch between **Upstream** and **Downstream**, and expand a relationship to inspect the evidence. **Assess change impact** returns bounded downstream paths and **Ask Dora** prepares an editable, context-bound question for the normal chat. Cloud scan coverage, stale observations and unavailable paths are reported as limits. [Hosted Infrastructure Intelligence](https://dora-ai-6ccc9.web.app/infrastructure) · [Local setup and API paths](docs/INFRASTRUCTURE-INTELLIGENCE.md)

The hosted application and worker are live. The ordinary-user hosted navigation and no-connected-account states were verified. End-to-end discovery in a hosted customer's account has not been verified. The independent AWS and Relate verification used an isolated environment and supplies no customer records to the judge package. [Submission and recording checklist](docs/DII-SUBMISSION.md)

### AI configuration for judges

No model is needed for discovery, projection, dependencies, or impact results. For the optional full-product chat, enable the Gemini Developer API through Firebase AI Logic in your own Firebase project and set `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN`, `FIREBASE_PROJECT_ID`, and `FIREBASE_APP_ID` to your Firebase web app configuration in the local Dora environment. Match App Check to your Firebase project. `FIREBASE_CLOUD_MODEL` defaults to `gemini-3.5-flash-lite` and `FIREBASE_CLOUD_MODEL_DEEP` defaults to `gemini-3.8-flash`. Online chat can call the scoped graph tools. Offline Gemini Nano uses cached context and cannot query a live graph. The Firebase web-chat path needs no direct Gemini provider secret. If you use separate server-side model integrations, supply your own supported provider key through the backend environment only. [Firebase AI Logic setup](https://firebase.google.com/docs/ai-logic/get-started) · [Dora environment variables](.env.example)

## Why hybrid

Cloud engineers lose connectivity all the time: on a matatu, during a power cut, on a flight, on an expensive mobile data plan. Dora splits the work between a cloud model and a local model so the project keeps moving:

| | Online | Offline |
|---|---|---|
| Conversation | `gemini-3.5-flash-lite` (fast) through Firebase AI Logic, `InferenceMode.ONLY_IN_CLOUD`, streamed, with function calling to Dora's tools | Gemini Nano through Firebase AI Logic, `InferenceMode.ONLY_ON_DEVICE`, single turn with a JSON `responseConstraint` |
| Build requests and attachments | `gemini-3.8-flash` (more capable), falls back to the fast model once on quota, overload or server errors | Saved as a draft. Nothing is created, and no cloud call is attempted |
| Chat summaries | `InferenceMode.PREFER_ON_DEVICE`: Nano when installed, otherwise the fast cloud model | Not needed |
| Project state | Automatic snapshots: first one as soon as the project has meaningful state, then every 5 minutes and after plans and deployments | Read from the encrypted local copy of the latest snapshot |
| Reconnect | Dora detects it, refreshes the snapshot, shows what changed and asks whether to send each draft to cloud Gemini | |

Nano does not do multi-turn chat or function calling, so Dora never uses it for those. Every request logs its real `inferenceSource` (`in_cloud` or `on_device`) on the internal **Diagnostics** page for allowlisted operators, which also has self-tests for the cloud model, the on-device model and hybrid routing. The chat itself does not advertise the architecture; it just says "Dora is ready", "Offline" or "Reconnecting".

## How the offline flow works

1. **Automatic snapshots.** `POST /api/hybrid/snapshot {reason}` builds a compact working context: connected accounts and regions, resources from a read-only inspection, projects, recent plans with their status and outputs, recent chats with their summaries and last messages, and saved preferences. Secrets, access tokens and credentials are never included (`app/snapshots.py`).
2. **One snapshot per user workspace, replaced safely.** The server hashes the content and skips the upload when nothing changed. It uploads the new copy to a stable object key in the existing S3 storage (`org/{org}/snapshots/user-{uid}.json`) and only then replaces the database pointer, so a failed upload never destroys the previous good snapshot.
3. **Cached on the device.** The browser keeps the latest copy (and the previous one, for the reconnect diff) in IndexedDB, encrypted with AES-GCM using a non-extractable WebCrypto key, separated per user and wiped on sign-out. The status panel shows four states: created, uploaded, cached locally and available offline, plus "Saved 3 min ago".
4. **Offline.** Gemini Nano receives the relevant snapshot rows plus the request and returns `{intent, answer, draft}`. Build requests become drafts. If Nano is not available on the device, Dora says so honestly in the user's language, shows only facts copied from the snapshot and saves the request as a draft. It never invents an answer.
5. **Back online.** A health probe with hysteresis plus browser online events detect the reconnect. Offline turns are synced to the server (idempotently), a fresh snapshot is taken and diffed, and a "You're back online" dialog offers **Send**, **Delete** or **Later** for each draft. Send continues the draft in its original chat with an instruction to check the current cloud first. You still approve any plan as normal.

## Errors and languages

Errors are structured codes (`network`, `timeout`, `rate_limited`, `quota_exhausted`, `overloaded`, `server_error`, `model_not_found`, `app_check`, `api_not_enabled`, `offline`, ...), not canned assistant replies. Each one is shown as a short explanation with Retry, Answer from snapshot and Save as draft, in the user's language. Translations live in `app/static/locales/*.json` (English, French, Italian, Swahili, Spanish, German, Portuguese); the language comes from the user's choice in the user menu, then the language they are writing in, then the browser. Cloud replies follow the language of the user's latest message (the client sends `content_lang`, and the system prompt requires it). Gemini Nano is used only for the languages the Chrome Prompt API officially supports: English, Spanish, Japanese, German and French. Dora passes exactly that language in `expectedInputs`/`expectedOutputs` and checks availability per language. For any other language Dora never falls back to English silently. It says on-device AI does not support that language, saves the request as a draft, and offers to send it to cloud Gemini when back online. Cloud calls use timeouts, one retry for transient faults and at most one model fallback. They never retry indefinitely.

## Firebase services used

- **Firebase AI Logic hybrid SDK** (`firebase/ai`, `getGenerativeModel` with `mode`), Gemini Developer API backend, called from the browser at runtime
- **App Check**: the demo runs Firebase AI Logic with App Check enforcement **Unenforced**, so no reCAPTCHA key or debug token is required. Optional reCAPTCHA support (`initializeAppCheck` in `app/static/hybrid.js`) is there for deployments that enforce it. See [App Check](#app-check)
- **Remote Config** for `cloud_model`, `cloud_model_deep` and `snapshot_minutes`. Model values must be on the server's allowlist (`SUPPORTED_CLOUD_MODELS` in `app/config.py`, checked against the [Firebase AI Logic model list](https://firebase.google.com/docs/ai-logic/models)); anything else is ignored and logged as `model.rejected`. The same check applies to `CLOUD_MODEL`/`CLOUD_MODEL_DEEP` env values. Fallback only ever goes from the capable model to a different valid model.
- **Google Analytics for Firebase** events for cloud turns, offline turns and snapshots
- PWA: the service worker caches the app shell, locales and Firebase modules so Dora opens with no network

In the Firebase web-chat path, Gemini runs through Firebase AI Logic. FastAPI runs the authorized tools, stores snapshots and enforces the approval rules.

## Hybrid AI setup

1. Firebase console > your project > **AI Logic** > Get started > Gemini Developer API.
2. **App Check:** keep Firebase AI Logic's App Check enforcement on **Unenforced** and set `APPCHECK_ENFORCEMENT=unenforced`. No reCAPTCHA key or debug token is needed. See [App Check](#app-check).
3. No Gemini API key goes in `.env`: the browser talks to Firebase AI Logic directly.
4. Offline AI: desktop Chrome 148+ on Windows 10/11, macOS 13+, Linux or ChromeOS Plus (Chrome 139-147 needs `chrome://flags/#prompt-api-for-gemini-nano-multimodal-input`), at least 22 GB free disk and a GPU with more than 4 GB VRAM or a CPU with 16 GB RAM and 4 cores. Open Diagnostics and click **Download Gemini Nano**. Chrome on Android does not run it.
5. Using your own Firebase project? Set the `FIREBASE_*` values in `.env` (web config values are public identifiers, not secrets).

Try it: chat online, open DevTools > Network > Offline, ask "what's running in my AWS?" and "create a portfolio website", then go back online. See [TESTING.md](TESTING.md) for the full acceptance tests.

## App Check

> **Check your console:** Firebase states that App Check was automatically enforced for Firebase AI Logic in all
> projects on November 2, 2026, and that delayed or unenforced projects are re-enforced permanently on January 21,
> 2027 ([Firebase docs](https://firebase.google.com/docs/ai-logic/app-check)). If the console now shows Enforced,
> configure a reCAPTCHA key as described below. Details: `docs/DEPLOYMENT.md` > App Check.

**Demo configuration (what this repo ships):** Firebase AI Logic's App Check enforcement is set to **Unenforced**
(Firebase console > Security > App Check > APIs > Firebase AI Logic). In this configuration:

- No reCAPTCHA key and no debug token are needed. Leave `APPCHECK_RECAPTCHA_ENTERPRISE_KEY` and
  `APPCHECK_RECAPTCHA_V3_KEY` empty.
- Set `APPCHECK_ENFORCEMENT=unenforced` (the `.env.example` default). The server can't read the console setting, so
  this declares it.
- Dora doesn't call `initializeAppCheck`, and Firebase AI Logic accepts requests without an App Check token.
- Diagnostics shows App Check as `disabled`: intentional, not an error.

Diagnostics states:

| State | Meaning |
|---|---|
| `disabled` | No provider and enforcement declared Unenforced. The demo configuration; not an error |
| `not_configured` | No provider and `APPCHECK_ENFORCEMENT` not set |
| `active` | Provider configured and a token was obtained; enforcement is controlled in the console |
| `enforced` | Token obtained and enforcement declared on |
| `misconfigured` | Enforcement declared on without a provider, or the provider could not obtain a token |
| `unverified` | Provider configured, token not checked yet |

Diagnostics also records whether Firebase accepted a request with or without a token, or rejected it. Token values
are never shown or logged.

### Optional: turning enforcement on later

The demo doesn't need this. To enforce App Check in your own deployment:

1. Create a reCAPTCHA site key for your domain and set `APPCHECK_RECAPTCHA_ENTERPRISE_KEY` (Enterprise needs a
   billing-enabled Google Cloud project) or `APPCHECK_RECAPTCHA_V3_KEY`. Register the key under App Check > Apps.
2. Reload Dora and check that Diagnostics shows `active` (a token was obtained).
3. In the Firebase console, set Firebase AI Logic to **Enforced**, then set `APPCHECK_ENFORCEMENT=enforced`.
   Diagnostics should show `enforced`.
4. For local development against an enforced project only, you can register a debug token (App Check > Apps >
   Manage debug tokens) and run `localStorage.setItem('dora_appcheck_debug_token', '<token>')` on `localhost`. A
   site key from step 1 is still required. Dora ignores this setting on any other host, and the server never stores
   or returns debug tokens. Never commit a debug token.

## Earlier Firebase hybrid implementation

- Moved web chat to Firebase AI Logic with cloud Gemini streaming and function calling and offline Gemini Nano
- Automatic, deduplicated, upload-then-replace project snapshots in S3 with an encrypted IndexedDB copy
- Offline drafts, offline turn sync, reconnect diff and resume in the original chat
- Structured, localized errors; translations in `app/static/locales`
- Diagnostics page with `inferenceSource`, measured latency (cloud: start, first chunk, first text, model time and total; Nano: availability, first chunk and total; UI: first visible text and done; initialisation steps and Nano download), last/median/p95, and per-language Nano availability. Configured timeouts are listed separately as limits, not measurements
- Fixes: login only on an explicit Sign in click (no auto-submit, no duplicate requests), immediate message display with streaming, distinct Chat / Projects / Library / Memories / Cloud accounts destinations, Memories as a drawer
- App Check, Remote Config and Analytics integration; tests in `tests/test_hybrid.py` and `tests/test_locales.py`
- Telegram, Slack and WhatsApp channels now handle plan commands and notifications only; chatting with Dora happens in the web app

## Platform status

- Web: hybrid (cloud + on-device). Chat channels: cloud only.
- Future work: Firestore sync of drafts across devices (needs Firebase Auth), Android with on-device Gemini.

---
# Engineering details (slices 1 to 5)

What is **real** in this build:
- Auth, organizations, admin/member roles, per-org isolation of every query
- AWS account connect (validated with STS), credentials **Fernet-encrypted at rest**, revoke destroys them
- AI agent with tools: list accounts, read-only inspection (`cloud_inspect`), `propose_plan`
- Agent **cannot execute**. Execution only happens when an **admin approves** a plan:
  - approval bound to a SHA-256 hash of (account + actions); executor re-checks the hash before running
  - atomic proposed->approved transition (no double execution), 24h plan expiry
  - high-impact actions (stop/terminate) need typing `APPROVE <plan id>`
  - allowlisted actions only: private S3 bucket, EC2 launch (IMDSv2, idempotent ClientToken), stop, terminate (only `ManagedBy=Dora` tagged by default)
- Executor verifies each action against the real AWS API; a plan is `completed` only if every action verified, otherwise `partial`/`failed` with a per-action report
- Audit log, job log, cancel between actions
- **Slice 2: durable queue + migrations**
  - Approving a plan only *enqueues* a job; a separate `worker` process executes it (no Redis needed, the DB is the queue)
  - Atomic claim with a lease + heartbeat; multiple workers are safe
  - If a worker dies mid-job, the lease expires and another worker **resumes** it: already-verified actions are skipped,
    the in-flight one is re-run (all catalog actions are idempotent). After 3 interruptions the job is failed for human review
  - Schema managed by Alembic (`0001` initial, `0002` job leases); the API refuses to start on an unmigrated DB

What is **NOT** built yet (the UI/agent say so honestly): WhatsApp/Telegram/Slack/GitHub, Terraform/IaC, monitoring, cost analytics, scheduled jobs, billing, MFA/SSO.

- **Slice 3: Azure and GCP providers** (same approval, queue, execute, verify flow)
  - Azure (service principal): inspect resource groups, storage accounts (public access/TLS), VMs (power state), NSGs open to the internet.
    Actions: create resource group, create secure storage account, deallocate VM, delete resource group (Dora-tagged only)
  - GCP (service-account key): inspect buckets (PAP/uniform access), VMs (external IP), firewalls open to 0.0.0.0/0.
    Actions: create private bucket, create VM (no external IP, shielded), stop VM, delete VM (label `managed-by=dora` only)
  - Plans are bound to one account; an action of another provider is rejected at proposal time and again at execution
  - **Honest status:** the AWS path is the most mature. Azure and GCP code is written against current SDK docs but has not
    been run against real clouds yet, so expect SDK-level debugging on first contact. Send me the job log/traceback.

- **Slice 4: Terraform engine** (AWS, Azure, GCP accounts)
  - Chat ("build me a VPC + ...") or the **Terraform tab**: HCL is policy-checked, then `terraform init/plan -out` runs in the **worker**
    in a throwaway directory with a minimal environment (the app's secrets are never passed to Terraform)
  - You approve a plan whose digest binds config + the exact saved binary plan + state serial; apply runs **that saved plan file**
    (so what you reviewed is what runs; Terraform also rejects stale plans). Destroy/replace needs `APPROVE <id>`
  - State is stored **encrypted** in the DB and snapshotted every few seconds during apply; one job per workspace at a time
  - Verification: re-plan must be empty (apply) or state must be empty (destroy). Otherwise the plan ends `partial`, never "completed"
  - Interrupted applies are **not** auto-resumed (half-applied plans cannot be replayed safely); state snapshot is kept
  - Policy (`app/tfpolicy.py`, parses a real token stream, fail-closed): only the account's provider + `random`; no modules, provisioners,
    backends, `import`, `external`/`http`/`local` data sources, `file()`/`templatefile()`, provider credentials or project/subscription overrides
  - **Honest status:** the policy scanner is unit-tested (17 attack patterns rejected). The runner (init/plan/apply/verify) has NOT been run
    against real clouds yet. Expect debugging on first contact. Needs outbound internet from the worker (provider downloads).
  - **License note:** Terraform >=1.6 is BSL, which restricts building products that compete with HashiCorp's. OpenTofu (MPL) is a drop-in:
    install `tofu` instead and set `TERRAFORM_BIN=tofu`. Check with a lawyer before commercializing.
  - Terraform needs wider cloud permissions than the allowlisted actions (per resource type). Grant only what your configs need.

- **Slice 5: chat channels** (Telegram, Slack DMs, WhatsApp Cloud API)
  - **Linking:** web app > Channels > generate a one-time code (10 min, hashed, single use), send `link CODE` to the bot. Role and org come
    from the linked user; unlinked chats get nothing but instructions
  - **Webhooks are verified:** Telegram secret-token header, Slack HMAC signature with 5-minute replay window, WhatsApp HMAC + verify token.
    Events are de-duplicated, rate-limited (30 msgs / 10 min per identity) and queued in the DB; the worker processes them (survives restarts)
  - **Slack: DMs only** (answers in shared channels would leak infrastructure info). Telegram: private chats only
  - **Notifications:** plan ready for approval (to admins), and job results (completed / partial / failed / cancelled) to the requester/approver.
    Claimed atomically so multiple workers never double-send
  - **Approvals in chat are OFF by default.** An admin enables them per org; even then only admin users, only non-destructive plans, and the
    user must echo the plan digest they were shown (`approve 12 ab12cd34`). Destroy/replace/stop/terminate always need the web app
  - Commands: `plans`, `status <id>`, `approve <id> <digest>`, `reject <id>`, `new`, `unlink`, `help`; anything else goes to the AI
  - **Not built:** GitHub integration (PR review / plan-on-PR), Slack channels/threads/buttons, voice, WhatsApp templates.
    **WhatsApp limit:** free-form messages only work within 24h of the user's last message; later notifications need approved templates
  - **Honest status:** signature checks, code hashing, text splitting and command parsing are unit-tested. The webhook/sender code has not been
    run against real Telegram/Slack/WhatsApp yet. Expect debugging on first contact.

## Run
```bash
cp .env.example .env
python3 -c "import secrets;print('JWT_SECRET='+secrets.token_urlsafe(48))"        # paste into .env
python3 -c "from cryptography.fernet import Fernet;print('FERNET_KEY='+Fernet.generate_key().decode())"  # paste
# Firebase web config defaults are built in. App Check: APPCHECK_ENFORCEMENT=unenforced, no keys (see App Check). No model API keys are needed.
docker compose up --build   # runs: db -> migrate -> api + worker
# open http://localhost:8000
docker compose run --rm api pytest -q      # unit tests
```
Without Docker, use the [isolated local setup](docs/INFRASTRUCTURE-INTELLIGENCE.md#isolated-full-product-setup).

### Sign-in and Firebase Hosting
- Sign-in rules, error codes and Google sign-in setup: `docs/AUTHENTICATION.md`.
- Serving the web app from Firebase Hosting (`dora-ai-6ccc9.web.app`) with this backend kept as is:
  `python scripts/build_hosting.py --api-origin https://<backend>` then `firebase deploy --only hosting`
  (full steps, CORS and callback settings: `docs/DEPLOYMENT.md`).

### Upgrading from slice 1
Your slice-1 database was created without migrations. Either wipe the test DB (`docker compose down -v`) or adopt it:
`docker compose run --rm migrate alembic stamp 0001` then `docker compose up --build` (applies 0002).

### Test crash recovery
Approve an EC2 launch plan, and while the job log shows it running: `docker compose kill worker` then `docker compose up -d worker`.
Within ~60s (lease expiry) the job log shows "Attempt 2: resuming after interruption" and finishes with real verification.
Run `docker compose run --rm api pytest -q` for the queue tests. New migration: `alembic revision --autogenerate -m "msg"`.
Env knobs: `JOB_LEASE_SECONDS` (60), `JOB_HEARTBEAT_SECONDS` (15), `JOB_POLL_SECONDS` (2), `JOB_MAX_ATTEMPTS` (3).

## Use a throwaway AWS account first
Create an IAM user for Dora. Read-only policy:
```json
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["sts:GetCallerIdentity","s3:ListAllMyBuckets","s3:GetBucketPublicAccessBlock","s3:GetEncryptionConfiguration","ec2:Describe*"],"Resource":"*"}]}
```
Add this only if you want Dora to execute plans:
```json
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:CreateBucket","s3:ListBucket","s3:PutBucketPublicAccessBlock","s3:PutEncryptionConfiguration","s3:PutBucketVersioning","s3:GetBucketVersioning","ec2:RunInstances","ec2:CreateTags","ec2:StopInstances","ec2:TerminateInstances"],"Resource":"*"}]}
```
(`ec2:RunInstances` needs you to scope resources/conditions further for production.)

## Azure setup (throwaway subscription)
```bash
az ad sp create-for-rbac --name dora-sp --role Reader --scopes /subscriptions/<SUB_ID>   # read-only; prints tenant, appId, password
```
To allow execution, create a custom role (not Contributor) and assign it to the same service principal:
```json
{"Name":"Dora Operator","IsCustom":true,"Description":"Dora allowlisted actions","AssignableScopes":["/subscriptions/<SUB_ID>"],
 "Actions":["Microsoft.Resources/subscriptions/read","Microsoft.Resources/subscriptions/resourceGroups/*","Microsoft.Storage/storageAccounts/read","Microsoft.Storage/storageAccounts/write","Microsoft.Compute/virtualMachines/read","Microsoft.Compute/virtualMachines/instanceView/read","Microsoft.Compute/virtualMachines/deallocate/action","Microsoft.Network/networkSecurityGroups/read"]}
```
## GCP setup (throwaway project)
```bash
gcloud iam service-accounts create dora --project <PROJECT>
gcloud projects add-iam-policy-binding <PROJECT> --member serviceAccount:dora@<PROJECT>.iam.gserviceaccount.com --role roles/viewer
# to allow execution also grant: roles/storage.admin and roles/compute.instanceAdmin.v1 (scope down for production)
gcloud iam service-accounts keys create key.json --iam-account dora@<PROJECT>.iam.gserviceaccount.com
```
Paste the contents of `key.json` into the Accounts tab, then delete the file. Enable the Compute Engine and Cloud Storage APIs on the project.

## Test script
1. Register, connect AWS (Accounts tab).
2. Chat: "Check whether my S3 buckets and security groups are secure." -> expect real inspection findings.
3. Chat: "Create a private S3 bucket called <unique-name>." -> plan card; Approve; watch job log; check PASS verification in AWS console.
4. Try approving twice, rejecting, and a stop/terminate plan (needs the typed phrase).
5. Create a second user via `POST /api/team/members` as member: confirm they cannot approve.
6. Connect an Azure and a GCP account, ask "audit my storage and network exposure", then approve a create-bucket / storage-account plan and check the PASS verification in each console.
7. Try a GCP plan on the AWS account (ask Dora to force it): it must be rejected.

### Terraform quick test
`docker compose up --build` (migrate applies 0003), connect an account, open **Terraform**, keep the sample (change the bucket name),
workspace `demo`, **Run terraform plan**. When the card shows the plan (+2 to add), approve it and watch the log. Then plan again with the
same files: expect "No changes". Finally mode **destroy**, approve with `APPROVE <id>`, expect "state is empty". Run `docker compose run --rm api pytest -q`.

## Channel setup
You need a public HTTPS URL (production host, or `cloudflared tunnel --url http://localhost:8000` / ngrok for testing). Put the vars from `.env.example`
in `.env`, restart, then:
- **Telegram:** create a bot with @BotFather; set `TELEGRAM_BOT_TOKEN`, a random `TELEGRAM_WEBHOOK_SECRET` (A-Z a-z 0-9 _ -), optional `TELEGRAM_BOT_USERNAME`. Register:
  `curl "https://api.telegram.org/bot<TOKEN>/setWebhook" -d url=https://<HOST>/api/channels/telegram/webhook -d secret_token=<SECRET>`
- **Slack:** create an app; Bot scopes `chat:write`, `im:history`; enable App Home > Messages tab; Event Subscriptions request URL
  `https://<HOST>/api/channels/slack/events`, subscribe to bot event `message.im`; install, set `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET`
- **WhatsApp (Meta Cloud API):** set `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` (any string you choose);
  webhook callback `https://<HOST>/api/channels/whatsapp/webhook` with that verify token, subscribe to `messages`
Then Channels tab > Generate link code > send `link CODE` to the bot. Try: "audit my S3 buckets", then ask for a bucket plan, then `approve <id> <digest>`
after enabling chat approvals.

## Layout
`app/agent.py` agent tools + prompts · `app/hybrid_api.py` hybrid endpoints · `app/static/hybrid.js` Firebase AI Logic client · `app/actions.py` allowlisted actions + verify · `app/executor.py` gated runner
`app/channels.py` + `channels_api.py` chat channels · `app/approvals.py` shared approval path · `app/terraform.py` runner · `app/tfpolicy.py` HCL policy · `app/tfservice.py` plan creation · `app/worker.py` durable queue worker · `migrations/` Alembic · `app/api.py` REST · `app/aws.py` / `azure_cloud.py` / `gcp_cloud.py` providers · `app/security.py` auth/encryption · `app/static/index.html` UI

## Next slices (suggested order)
MFA/SSO -> cost/monitoring -> GitHub -> scheduled jobs.

---
# v3 additions (generic OpenTofu backend, persistent memory, files, new UI)
See **CHANGES.md** (exactly what changed), **infra/README.md** (what to create: RDS, S3, KMS) and **TESTING.md**.
- Engine is **OpenTofu** (`TERRAFORM_BIN=tofu`), never Terraform (BSL). Users never see HCL.
- Any resource on AWS/Azure/GCP; one plan = one user + org + provider + account + region (approval hash v2).
- Chats persist (last 10 messages in full + rolling summary + long-term memories), searchable from the sidebar.
- Files/code/user-data become sandboxed `assets/` embedded in the config; secrets are scanned and block deploys.
- Link codes for WhatsApp/Telegram/Slack are generated in the website (Channels).

---

# Product experience (console, contexts, connected clouds, cloud worlds)

The console at **`/console`** (signed in) is the product surface described by the November 2026 specification.
`/terms` renders the Terms & Conditions from the server; `index.html` stays the conversation app and links to both.

**Contexts.** Every person always has a personal context and may belong to organizations. Personal and
organization data (chats, connections, files, memory, audit) are separate; the session token carries the context,
so no query can leak across it. Roles are owner, admin, developer and viewer, plus workspace roles.

**Organizations.** Members and invitations (expire, resend, revoke; the invited address must match), teams,
workspaces (production flagged), a policy engine whose organization baseline can only be narrowed per workspace,
an honest billing page (no payment integration is invented), an audit log with role-based detail, and account
deletion with a 30-day cancellable period.

**Connected cloud accounts.** AWS, Google Cloud and Azure each have their own 15-category permission catalog
(66 AWS managed policies, 46 GCP predefined roles, 34 Azure built-in roles), bundles, three connection methods
(Fast, Secure, Organization) and per-provider setup: CloudFormation template, gcloud/az commands and trust JSON.
A connection is only usable after `verify` succeeds against the provider; organization connections materialize a
child account per discovered account and the parent is a group, never usable for chat. Elevated selections
(administrator / full access) require a recorded Terms acceptance bound to a hash of the permission configuration.
Disconnect, revoke and delete-account are separate operations with distinct effects, and Dora never claims to have
deleted cloud-side resources it cannot delete.

**Cloud worlds.** `/console#/world/aws`, `#/world/gcp` and `#/world/azure` are separate chat environments. A chat is
bound to one account and region, switching is explicit, cross-cloud requests are refused rather than silently
re-routed, and every change is a plan that needs approval before the worker runs it. Attachments stay in the
context they were uploaded to; secrets are scanned and blocked.

**AI.** Cloud chat uses a server-side provider chain (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`,
`OPENAI_API_KEY`, in `DORA_AI_ORDER`). If no key is configured the answer comes from a deterministic local helper
and the UI says so — it is never presented as a model answer. `GET /api/ai/status` reports what is active.

Key endpoints: `/api/catalogs/{provider}`, `/api/connections*`, `/api/connected-clouds`, `/api/worlds*`,
`/api/contexts*`, `/api/terms*`, `/api/orgs/{id}/*` (members, invitations, teams, workspaces, policies, billing,
audit), `/api/me/*`, `/api/files`, `/api/invitations`.

## Automation

**Automation** in the console lets you assign Dora an ongoing responsibility: a health check every morning, a weekly
cost review, backup verification, public-exposure monitoring, or an automation you describe in your own words. Each one
is a stored, typed workflow with a schedule, one cloud account, a permission level (read-only by default) and a
lifecycle. It runs on Dora's own scheduler and worker — not in your browser — and a run keeps going after you close the
page. Anything that would change infrastructure becomes an ordinary plan with the same approval, cost and permission
checks as a chat request; there is no automation that applies changes by itself. Requires `alembic upgrade head` and a
running worker (`python -m app.worker`). Architecture, safety model, API and limitations: [docs/AUTOMATION.md](docs/AUTOMATION.md).

## Infrastructure intelligence

Dora can collect bounded cloud observations, explore dependency evidence and review the possible impact of saved infrastructure changes. See [DII deployment and operations](docs/INFRASTRUCTURE-INTELLIGENCE.md) and the [standalone synthetic demo](demo/dii-relate/README.md).
