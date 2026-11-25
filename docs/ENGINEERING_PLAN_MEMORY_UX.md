# Dora AI: memory, deployment UX, operational transparency and reliability

Engineering investigation and plan, written against the repository at commit `0e1527d` ("Harden sign-in...", after PR #8).
Every file, function and field named below exists in that commit or is added by this PR (marked **new**). Findings are
split into **confirmed** (read in the code, reproduced in a test, or both) and **hypotheses** (plausible, but they need
production measurements before anyone acts on them).

The PR that goes with this document implements Phases 1 and 2 of section G. It needs **no database migration**.

---

## A. Current architecture (as implemented)

### Stack, verified

| Layer | Where | Notes |
|---|---|---|
| API | FastAPI, `app/main.py` (one uvicorn process), routers `app/api.py`, `app/v3_api.py`, `app/hybrid_api.py`, `app/channels_api.py` | `/health` returns `{"ok": true}` (`main.py`) |
| Web client | Static SPA `app/static/index.html` + `app/static/hybrid.js` + `app/static/i18n.js`, served by Firebase Hosting (`firebase.json`) | 7 locales in `app/static/locales/*.json`, parity enforced by `tests/test_locales.py` |
| Model | **Firebase AI Logic in the browser**. `hybrid.js cloudTurn()` streams Gemini and runs Dora's tools by POSTing `/api/hybrid/tool`. Fast model `gemini-3.5-flash-lite`, deep model `gemini-3.8-flash` (`config.py DEFAULT_CLOUD_MODEL(_DEEP)`); on-device Gemini Nano when offline (`offlineTurn`) | The server never calls the model for chat turns. It builds the prompt (`/hybrid/turn/start`), executes tools and saves the turn (`/hybrid/turn/finish`). |
| DB | SQLAlchemy models in `app/models.py`, Alembic in `migrations/` | Postgres in Docker Compose, SQLite in tests |
| IaC | OpenTofu worker: `app/worker.py`, `app/terraform.py run_tf_job()` (`_plan_phase`, `_apply_phase`), policy in `app/tfpolicy.py` | Workspace state is Fernet-encrypted in `TfWorkspace.state_enc` |
| Storage | `app/storage.py` (S3) for outputs, assets, saved plans; `app/snapshots.py` for project snapshots | |

### Chat turn, end to end

```
browser send()                          index.html
  └─ DoraHybrid.turn()                  hybrid.js
       ├─ POST /api/hybrid/turn/start   hybrid_api.turn_start -> agent prompt + memory.build_context()
       ├─ cloudTurn() loop (≤12 model steps, tools run one after another)
       │    ├─ Gemini step (fast or deep; deep = isBuildRequest(text) || attachments)
       │    └─ for each function call: POST /api/hybrid/tool -> hybrid_api.tool -> agent.run_tool()
       └─ POST /api/hybrid/turn/finish  saves Message rows (final reply text only)
```

### Memory, as it stands

* **Working memory (chat).** `memory.build_context()` takes the newest `settings.recent_messages` messages in full,
  older unsummarised messages trimmed, and `Conversation.summary` (folded by `maybe_summarize` via
  `memwindow.fold_range`). Before this PR it also added `plan_ledger()`: one line per plan in the chat with title,
  status, outputs and the last log line at level `error`.
* **Long-term memory.** `models.Memory` (`kind` = `pref` | `note` | `deploy`, `key`, `value`, `plan_id`,
  `conversation_id`), written by `memory.remember()` (the `remember` tool and `POST /v3/memories`) and by
  `terraform._record_success()` (`kind="deploy"`, `key=f"plan-{plan.id}"`). Read by `memories_text()` (newest 24 of
  any kind).
* **Historical search.** `memory.search()`: `ILIKE` over conversation titles, summaries, **all message content**,
  `Resource` rows and memories. It is exposed as the `search_memory` tool.

### Operations data that already exists (reused, no new tables)

| Model | Fields that matter here |
|---|---|
| `Plan` | `id`, `title`, `status` (`planning`, `proposed`, `approved`, `executing`, `completed`, `partial`, `failed`, `blocked`, `cancelled`, `rejected`, `expired`), `provider`, `account_id`, `region`, `actions` (JSON), `tf` (JSON: mode, counts, outputs...), `conversation_id`, `created_by`, `retry_of`, `created` |
| `Job` | `phase` (`tf_plan` / `tf_apply`), `status`, `log` (JSON list of `{level,msg}`), `verification` (JSON), `attempts`, `started`, `finished` |
| `Resource` | `type`, `name`, `identifier`, `provider`, `region`, `account_id`, `workspace_id`, `plan_id`, `conversation_id` |
| `TfWorkspace` | `name`, `state_enc`, `state_serial`, `files`, `region` |
| `Message`, `Conversation` | final reply text, `summary`, `summary_through` |

Every field the request asks to preserve (plan ID/title, operation type, status, provider, account, region, real
names, created/updated/deleted, security configuration, verification, errors, timestamps, outputs) can be derived from
these rows. A new table would duplicate `Plan` + `Job`.

### Existing designs that are good and are kept

* **Approval binding** (`planning.compute_hash_v2`, `plan_digest`): the approved digest covers user, account, region,
  config hash, plan hash and state serial. Nothing in this PR touches it. The new keys in `plan.tf` (`resources`,
  `not_created`, `errors`, `no_changes`) are outside the digest inputs (`mode`, `config_hash`, `plan_sha256`,
  `state_serial`, `gen_sha256`).
* **Secret handling at ingress** (`secretscan.scan/redact` on messages and memories) and minimal provider env with
  redaction in `terraform._run`.
* **Worker leases and no auto-resume of applies.** An interrupted apply is never re-run blindly.
* **Turn tool budget** (`max_tool_calls`, 12 model steps, `T.turn` deadline) and bounded model fallback in `cloudTurn`.
* **Verification is real**: `terraform._verify` re-plans against the cloud (`-detailed-exitcode`), and a non-empty
  diff becomes `partial`, not success.

---

## B. Problems

### Confirmed

| # | Problem | Evidence |
|---|---|---|
| B1 | **"What did you just create?" goes to the slow model and usually to search.** `BUILD_RE` (`hybrid.js`) matches `create` inside the question, so `deep = true` and the turn runs on `gemini-3.8-flash` instead of the lite model. The prompt has no resource names (B3), so the model calls `search_memory`. That costs a second model step, plus an `ILIKE '%…%'` scan over every message of the user. | `hybrid.js` `const deep = isBuildRequest(text) || …`; `agent.py` SYSTEM "Remember:" bullet; `memory.search` |
| B2 | **"Checking past chats…" is the literal tool label.** `STEP.search_memory = "past chats"` inside `status.step` = "Checking {tool}…". Other tool steps show the same kind of internal wording, and non-English users get only "Working…". | `index.html` `const STEP`, `onStep` |
| B3 | **Working memory had no resource names.** `Message` stores only the final reply. Deploy tool args/results (the HCL containing `bucket = "moses-demo-12"`) are not in history, and the old `plan_ledger` had title, status, outputs and an error line only. | old `memory.plan_ledger` |
| B4 | **The IaC label was shown and stored as the name.** `resLine` used `a.address.split(".").pop()` → `demo`. `terraform._resource_rows` stored `r["name"]` (the label) into `Resource.name`, so the Library and `search_memory` also said "demo". `tfpolicy.summarize_plan` keeps only address/type/actions. | `index.html resLine`, old `terraform._resource_rows`, `tfpolicy.summarize_plan` |
| B5 | **Partial and failed applies left no resource record.** `_record_success` ran only when verification passed. After `partial` or `failed` with changed state, `Resource` rows were stale or missing, so Dora could not say what exists. | old `terraform._apply_phase` |
| B6 | **The real failure reason was not recorded.** OpenTofu prints `│ Error: …` on stdout, which `_run` logs at level `info`. The ledger only looked at `level == "error"`, so it reported generic text such as "apply failed". | `terraform._run`, old `plan_ledger` |
| B7 | **"No changes" looked like a deploy.** When the plan phase finds nothing to do (`rc == 0`), the plan becomes `completed` with no apply job, and the card said "Done". | `terraform._plan_phase`, `drawPlan` |
| B8 | **Long-term memory filled up with duplicate and stale deploy rows.** Each success added `deploy` / `plan-{id}`, so 10 redeploys made 10 rows. `memories_text` took the newest 24 rows of any kind, so deploy rows pushed preferences out. Rows for destroyed projects stayed. | old `_record_success`, old `memories_text` |
| B9 | **Contradictory preferences.** `remember()` deduplicated only on exact `(kind, key)`. "default region" (pref) and "Default Region" (note) became two facts. | old `memory.remember` |
| B10 | **Outputs were filtered only by the `sensitive` flag.** An unmarked output holding a key was stored, shown and put in the deploy memory. | old `_outputs_dict` |
| B11 | **The plan card showed raw executor lines** ("tofu init (…)", "tofu apply (saved plan)", "Plan ready for approval: {counts}") as the progress text. | `drawPlan` uses `job.log_tail[-1]` |
| B12 | **Health hysteresis is too tight, and failures are silent.** `probe()` aborts after `T.health = 4000` ms. nginx logs a client abort as **499**, which matches the observed 499s. `tick()` goes offline after 2 failures, `catch {}` drops the reason, and no difference is made between the browser being offline and the API not answering. | `hybrid.js probe/tick` |
| B13 | **A false "offline" changes behaviour, not only a badge.** `turn()` sends every message to `offlineTurn` (on-device Nano, snapshot only) when `!isOnline()`. So a slow `/health` turns a working session into a degraded one. | `hybrid.js turn()` |
| B14 | **`/health` was a sync endpoint.** In a single uvicorn process it waits for a threadpool slot behind sync endpoints such as snapshot builds, cloud inspection and tool calls. | `main.py` |
| B15 | **Snapshot builds run at the busiest moment.** `event("plan_proposed"/"plan_completed")` forces `Snapshots.take` immediately, and `snapshots.build` inspects every connected account live. That happens exactly while the plan card polls and the worker runs tofu. | `hybrid.js event`, `snapshots.build` |
| B16 | **Approval messages in Telegram/Slack/WhatsApp showed raw addresses** (`create aws_s3_bucket.demo`). | `channels.format_plan` |

### Hypotheses (measure before acting)

* **H1. Host contention.** The worker running `tofu` (provider plugins, plus `show -json` and the re-plan for
  verification) on the same small EC2 host as the API pushes p99 latency above 4 s. That would explain 499s on a
  healthy `/health`. To check: add `$request_time $upstream_response_time` to the nginx `log_format`, and compare
  `/health` latency during and outside apply windows.
* **H2. Throttled background tabs.** Hidden tabs throttle timers and fetches, so a probe from a background tab can
  exceed 4 s. The probe was counting those misses.
* **H3. Where the "1 minute" goes.** The code allows up to roughly: deep model step with thinking (B1), then
  `search_memory` (ILIKE scan), then a second deep step, plus `sleep(1200)` on a retryable fault, plus
  `turn/finish`. The exact split is not measurable from the repo. This PR adds per-tool timing (`tools: [{name, ms,
  server_ms}]` and `deep`) to the `turn.cloud` diagnostics log so it can be measured. The database is **not** the
  primary suspect: plans and memories are small indexed queries. The only expensive query is the `Message.content ILIKE`
  in `search()`, and the fix is to avoid calling it, not to optimise it.

### Isolation review

| Check | Result |
|---|---|
| Memories | Scoped by `org_id` **and** `user_id` everywhere (`memories_text`, `remember`, `search`). Good. |
| Chat search | `Conversation.user_id == user.id`. Good. |
| Resource search | `org_id` + `account_ids` (usable accounts). Members of an org who share an account can see each other's resources. This is a **design choice** that matches shared accounts; document it. |
| Plan view/approve | Org-scoped (existing design, needed so admins can approve members' plans). |
| **new** `operation_history` | `org_id` + `created_by == user` + accounts the user can still use. Tested against another user in the same org and a user in another org. |
| Secrets in outputs/logs | Logs were already redacted in `_run`. Outputs now go through `secretscan.redact` (B10). Error lines are redacted. |
| Accurate failure recording | B5/B6/B7 fixed. A savepoint keeps bookkeeping failures from rolling back a recorded `partial` or `failed` status (see D3). |

---

## C. Proposed architecture

Keep the three layers that already exist, give each a clear job, and route questions to the cheapest layer that has
the answer.

```mermaid
flowchart TD
  Q[Customer question] --> P{In the prompt already?}
  P -- "just created / changed / Plan #N in this chat" --> A[Layer A: Operations in this chat\nstructured records from Plan+Job+tf]
  P -- "preferences, defaults" --> B[Layer B: Long-term memory\npref/note + one deploy row per project]
  P -- no --> T{Which tool?}
  T -- "other plan id, last week/month" --> OH[operation_history\nindexed Plan query, creator-scoped]
  T -- "what exists right now" --> CI[cloud_inspect\nlive, read-only]
  T -- "what did we discuss 5 days ago" --> SM[search_memory\nlast resort, text search]
```

### Layer A: working memory (fastest, no tool call)

`memory.plan_ledger()` now emits one **operation record** per plan in the chat, newest first, built by
**new** `opsrecord.record()` / `record_text()` from data Dora already stores:

```
- Plan #8 "Private S3 bucket" (apply): SUCCESSFUL on AWS test (aws, us-east-1), finished 2026-11-25 09:14 UTC
  resources (after apply (state)):
    * S3 bucket "moses-demo-12" [arn:aws:s3:::moses-demo-12]
    * Public access block for moses-demo-12 | settings: public access blocked (all 4 settings on)
    * Server side encryption configuration for moses-demo-12 | settings: default encryption AES256
  verification: PASSED - re-checked against the cloud API: everything exists and matches the plan
  outputs: {"bucket": "moses-demo-12"}
```

A partial apply reads `PARTIALLY SUCCESSFUL`, followed by `NOT created: …` and `failure reason: …`. A plan with nothing
to change reads `NO CHANGES NEEDED` with no verification claim. A failed apply gives the real `Error:` line. This
section comes first in the prompt, and the system prompt tells the model to answer from it without tools.

### Layer B: long-term memory

* `pref` / `note`: `remember()` upserts on a case- and space-insensitive key across both kinds, and returns
  `replaced_previous_value` so the model can say "updated your default region from us-east-1 to eu-west-1".
* `deploy`: **one row per project** (`key = deploy:{workspace}`), updated in place on every redeploy and on destroy.
  `memories_text` gives preferences and notes their own budget, deduplicates legacy `plan-N` rows by workspace, and
  leaves out the current chat's deploys because Layer A already has them.

### Layer C: history, structured first

* **new** `operation_history` tool: an indexed `Plan` query by `plan_id`, `days` or `status`, returning the same
  records as Layer A. It covers "Plan #8", "deployed last month" and "what failed last week" without text search.
* `search_memory` stays for conversation content only. Its description and the system prompt say it is a last resort,
  and the UI says "Searching previous conversations…" only when it actually runs.

### Deployment progress (truthful stages)

The worker writes stage markers as log entries with `level: "stage"` (**new** `terraform._stage`) at the moment each
stage starts. **new** `opsrecord.stage()` maps plan status, job phase/status and the last marker to a customer stage.

```
planning:  understanding ─► access ─► preparing ─► approval (proposed)
apply:     queued ─► building ─► verifying ─► ready | no_changes | partial | failed | blocked | cancelled
```

A stage is shown only after the worker has reached it. "Verifying your setup" appears only after `_verify` has started.
An approved plan whose apply job has not started is "Starting your deployment", not "Building".

---

## D. Exact code changes (in this PR)

| # | File / function | Before | After | Migration | Regression risk |
|---|---|---|---|---|---|
| D1 | **new** `app/opsrecord.py` | n/a | Pure functions: `friendly_type`, `own_name` (provider-agnostic `NAME_KEYS`: bucket, name, function_name, …, tags.Name), `plan_resources(plan_json)`, `state_resources(show_json)`, `_attach_parents` (child grouped by config reference to a prefix type, or by same name), `security_facts` (S3 PAB/SSE/versioning, `azurerm_storage_account`, `google_storage_bucket`, generic `encrypted`/`publicly_accessible`), `error_lines` (`│ Error:` lines, redacted), `scrub_outputs`, `stage`, `record`, `record_text` | None | New module; covered by `tests/test_opsrecord.py` |
| D2 | `terraform._plan_phase` | `plan.actions` = address/type/actions only; no-op indistinguishable | `_name_changes()` adds `name`, `friendly_type`, `parent`, `label`, `security`, `action` to each change; `plan.tf.no_changes = True` when plan rc==0; stage markers `access`, `preparing` | None (JSON) | `summarize_plan` unchanged (`test_tfpolicy::test_summary` passes); digest inputs unchanged |
| D3 | `terraform._apply_phase` | Resources recorded only on full success; errors not stored | On failure: `tf.errors = error_lines(log)`, and `_record_resources` when state changed. On failed verification: `_record_resources`. Stage markers `building`, `verifying` | None | `_record_resources` writes in a **SAVEPOINT** (`db.begin_nested`), so a bookkeeping error can never roll back the plan/job status that records what really happened |
| D4 | **new** `terraform._record_resources` | n/a | Reads `tofu show -json`; writes `tf.resources`, `tf.not_created`; replaces the workspace's `Resource` rows with **real names** (`opsrecord.resource_name`). For destroy, records what was removed or not removed | None | Old `Resource` rows keep label names until the project's next apply |
| D5 | `terraform._record_success`, `_outputs_dict`, `_resource_rows` | New `plan-{id}` deploy memory per success; outputs unredacted; names = labels | Outcome committed first; outputs scrubbed; **one** `deploy:{workspace}` memory upserted (destroy overwrites it) | None | Legacy `plan-N` rows deduplicated on read |
| D6 | `memory.plan_ledger`, `build_context` | One line per plan, no names, misleading on partial/no-op | Structured records (D1), newest first, placed first in the prompt with an instruction to answer from it | None | Longer prompt: max 12 plans × 20 resources; records are compact |
| D7 | `memory.memories_text`, **new** `_deploy_rows` | 24 newest of any kind | pref/note budget 24 + deploy budget 8, deduped by workspace, excluding the current chat | None | |
| D8 | `memory.remember` | Exact (kind,key) | Case/space-insensitive key across pref/note, upsert, `replaced_previous_value` | None | Two keys that differed only in case now merge (intended) |
| D9 | **new** `memory.operation_history` + `agent` tool `operation_history`; `hybrid_api.normalize_args` coerces `plan_id`, `days` | n/a | Creator- and account-scoped Plan query | None | Tool list grows by one |
| D10 | `agent.SYSTEM` | "Remember: … answer from the chat summary…" | Retrieval-routing rules (table in E); "report operations exactly as recorded"; IaC label ≠ name; success/verification only if recorded; partial means partial; no `search_memory` for this chat | None | Prompt-only; still validate on real traffic |
| D11 | `v3_api.plan_view` | `log_tail` of raw lines | Adds `stage`, `stage_label`, `customer_status`, `resources`, `not_created`, `verified`, `errors`, `technical` {log, addresses, verification, job phase/status, attempts, counts}. Stage markers excluded from the log | None | Additive response fields |
| D12 | `index.html` plan card (`resTree`, `resLine`, `stepper`, `techDetails`, `drawPlan`) | `nice(type) — demo`; raw log line as progress; "Done" for everything | Real name or friendly type, children under parent ("↳ Public access block"); truthful stepper; "Infrastructure ready" with resources and verification text, or an explicit "did not run a separate verification"; "Nothing needed to change"; "Partly finished" with **What exists now / Not created / Reason**; collapsible **Technical details** with errors, verification, addresses, log | None | Covered by the existing browser suite + rendered states (screenshot check) |
| D13 | `index.html STEP`, `onStep`; locales ×7 | `Checking past chats…`, English only | i18n keys `step.access`, `step.inspect`, `step.projects`, `step.design`, `step.file`, `step.remember`, `step.search` ("Searching previous conversations…", only for `search_memory`), `step.history`; plus `status.server_unreachable` | None | `test_locales` parity passes |
| D14 | `hybrid.js probe/tick` | 4 s timeout, offline after 2, reason swallowed | 10 s timeout; `probe()` returns `{ok, reason, ms}` (`browser_offline`/`timeout`/`network`/`http_N`), logged as `health.fail` / `health.miss`; offline after **3** consecutive failures; a 1st miss is silent with a re-probe in 3 s; any API response <500 in the last 30 s counts as reachable (`H.lastApiOk`); misses while `document.hidden` are not counted; `status().netReason` lets the banner say "Can't reach Dora's server. Your internet looks fine; retrying…" | None | The browser's own `offline` event still switches to offline immediately (browser offline tests pass) |
| D15 | `hybrid.js isBuildRequest` | Any build verb → deep model | **new** `RECALL_RE`: questions that start with what/which/did/… (and fr/it/sw/es/de/pt equivalents) and end with `?` are recall questions and use the fast model. All existing browser expectations hold ('Crée un serveur', 'bitte löschen', 'crea un bucket', 'tengeneza seva' are build requests; 'recreated nothing', 'what is hosted?x' are not) | None | Trade-off: "How do I deploy a site?" now uses the fast model. Tools are still available, and the deep model is still chosen for imperative requests |
| D16 | `hybrid.js cloudTurn`, `hybrid_api.tool` | Total tool ms only | `turn.cloud` log has `deep` and `tools: [{name, ms, server_ms}]`; `/hybrid/tool` returns `server_ms` | None | Additive |
| D17 | `hybrid.js event` | Forced snapshot immediately on plan events | Deferred 8 s, then on idle | None | Snapshots are still taken; dedupe on the server is unchanged |
| D18 | `main.py /health` | `def` | `async def` (event loop, no threadpool slot) | None | Liveness only, as before |
| D19 | `channels.format_plan` | `create aws_s3_bucket.demo` | `create S3 bucket "moses-demo-12"`, `create Public access block for moses-demo-12` | None | |

Not changed on purpose: approval flow, typed confirmation, the digest, retry semantics, permission-fix flow, the
`search()` implementation, and the 12-step / tool-call budget.

---

## E. Customer-facing UX

### Chat progress (tool steps)

| Tool | Before | After |
|---|---|---|
| `search_memory` | Checking past chats… | Searching previous conversations… (only when it really runs) |
| `operation_history` | n/a | Looking up your deployment history… |
| `get_context`, `switch_context`, `list_cloud_accounts` | Checking this chat's account… | Checking cloud access… |
| `cloud_inspect` | Checking your cloud (read-only)… | Looking at your cloud (read-only)… |
| `deploy` | Checking a plan for your approval… | Designing your infrastructure… |

All labels are translated in the 7 UI languages. Before this PR, non-English users saw only "Working…".

### Plan card

* **Proposed:** `S3 bucket — moses-demo-12`, then `↳ Public access block`, `↳ Server side encryption configuration`.
  Cost and approval are unchanged.
* **Running:** a stepper (✓ Starting your deployment, ◌ Building your infrastructure, ○ Verifying your setup) driven
  by the stages the worker reached. No raw tofu lines.
* **Completed:** "Infrastructure ready", the resource tree, the real verification sentence, outputs.
* **No changes:** "Nothing needed to change", with no claim that anything was deployed or verified.
* **Partial:** "Partly finished". What exists now, Not created, Reason (the real `Error:` line), Retry.
* **Failed / blocked / cancelled:** unchanged flows, plus the real reason.
* **Technical details** (collapsed, on every state): errors, verification PASS/FAIL lines, resource addresses, job
  phase/status/attempt, counts, the last 80 log lines. No debugging information was removed. It moved one click away.

### Recall routing the model is told to follow

| Question | Source |
|---|---|
| "What did you just create?" | Operations in this chat (no tool) |
| "What did you change?" | Operations in this chat, newest first |
| "What happened to Plan #8?" | Operations in this chat, else `operation_history(plan_id=8)` |
| "What did we discuss five days ago?" | `search_memory` |
| "What are my preferences?" | Long-term memory (no tool) |
| "List my S3 buckets" | `cloud_inspect` (live) |
| "What did we deploy last month?" | `operation_history(days=31)` |

### Connectivity

* Browser offline → "Offline" right away (unchanged).
* API not answering while the internet works → "Can't reach Dora's server. Your internet looks fine; retrying…"
  after 2 consecutive misses, and offline mode only after 3.
* A single failed request → the existing error card for that request. Deployment failures are shown on the plan card
  with their real reason and are never turned into a connectivity message.

---

## F. Performance plan and metrics

| Metric | Where it is now measured | Target |
|---|---|---|
| `first_visible_ms`, `done_ms` per turn | `metric("ui")` (existing) | Recall questions: first text < 3 s, done < 6 s (p50) |
| Model vs tool time, which tools, deep or fast | `turn.cloud` log: `model_ms`, `tool_ms`, `steps`, **`deep`, `tools[{name, ms, server_ms}]`** | ≥ 90 % of "what did you just…" turns with `steps == 1` and no `search_memory` |
| Server tool time | `/hybrid/tool` → `server_ms` | `operation_history` p95 < 50 ms; `search_memory` p95 < 300 ms |
| Health | `health.fail` / `health.miss` logs with reason and ms; nginx `$request_time` (to add) | Zero `went_offline` events while `navigator.onLine` and the API is serving |
| False offline | `track("went_offline")` vs `health.fail` reasons | < 0.1 % of sessions |

Expected effect of this PR on the reported "about 1 minute" recall: the question now goes to the fast model (D15),
the answer is in the prompt (D6), and the model is told not to call a tool (D10). That is one fast model step instead
of deep model + search + deep model. This is an expectation; the new metrics will show whether it holds in production.

Next, if measurements support it:

1. Move the OpenTofu worker off the API host, or cap its CPU with cgroups/`nice` (H1).
2. Add `$request_time $upstream_response_time` to nginx and alert on `/health` p99 > 1 s.
3. If `search_memory` is still used often, add a Postgres `pg_trgm` GIN index on `messages.content`. This is the only
   migration on the list, and it waits until the tool-usage data shows the need.
4. Set explicit `pool_size`/`max_overflow`/`pool_pre_ping` in `db.py` if pool waits show up.

---

## G. Implementation order

1. **Phase 1 (this PR). Correctness and trust:** D1–D8, D11–D13, D19. Real names, truthful statuses, partial/failed
   recording, no-op detection, output scrubbing, memory dedupe.
2. **Phase 2 (this PR). Speed and reliability:** D9, D10, D14–D18. Retrieval routing, the fast model for recall,
   health hysteresis, per-tool metrics, deferred snapshots, async `/health`.
3. **Phase 3 (after deploying, with data):** nginx timing, worker isolation (H1), optional `pg_trgm` index, and a
   one-off backfill job that rebuilds `Resource.name` from each workspace's current state, for projects nobody
   redeploys.
4. **Phase 4:** server-side stage events (SSE) to replace the plan card's 2.5 s polling, only if the polling shows up
   in load.

Rollback: every change is additive and stored in JSON columns. Reverting the PR leaves the extra `tf` keys and
`level: "stage"` log entries unread and harmless.

---

## H. Testing plan

Automated in this PR (`tests/test_opsrecord.py`, 18 tests). The full suite gives **237 passed** (219 before this PR) (`pytest tests
--ignore=tests/browser`), and the browser suite gives **65 passed** (`DORA_BROWSER_TESTS=1 pytest tests/browser`). The
one browser test that fails, `test_nano_unavailable_or_absent_is_reported_honestly`, also fails on unmodified `main`
with the current Chromium (159), which ships its own `window.LanguageModel`. It is unrelated to this PR.

| Scenario | How it is tested |
|---|---|
| Immediate recall of an S3 bucket | `test_ledger_completed_and_verified`, `test_build_context_puts_operations_first`: the prompt contains `S3 bucket "moses-demo-12"` and never `demo` / `aws_s3_bucket.demo` |
| Failed deploy recall | `test_ledger_failed_shows_error_from_log` (the real `BucketAlreadyExists` reason; never "SUCCESSFUL") |
| Partial failure | `test_ledger_partial_lists_what_was_not_created` (PARTIALLY SUCCESSFUL, NOT created, reason, no PASSED) |
| No-op plan | `test_ledger_no_changes_is_not_a_deploy` |
| Specific plan / last month | `test_operation_history_scoping_and_filters` (plan_id, days, status) |
| Multi-user and multi-org isolation | same test: user b in the same org and user c in another org get nothing; an account the user can no longer use hides its plans |
| Preferences, no contradictions | `test_remember_updates_case_insensitively`, `test_memories_text_separate_budgets_and_deploy_dedupe` |
| Names for AWS, Azure, GCP; child grouping | `test_plan_resources_use_real_names_and_group_children`, `test_state_resources_azure_and_gcp` |
| Security facts | `test_security_facts_reports_weak_settings` |
| Secrets | `test_scrub_outputs_redacts_unmarked_secrets`, `test_error_lines_redact_secrets`, remember rejects keys |
| Progress indicators are truthful | `test_stage_is_truthful` (never "verifying" before the marker, "queued" before the apply starts) |
| Tool wiring, channel messages | `test_operation_history_tool_is_wired`, `test_channel_plan_text_uses_real_names` |
| Build-vs-recall routing | existing browser test `isBuildRequest` expectations still pass |

Manual checks before merging (staging, with a real AWS test account):

1. "Create a private S3 bucket called <name>". Approve. Then ask "What did you just create?". Expect the real name,
   the public access block and encryption under it, and "verified" only if the card says so. The diagnostics
   `turn.cloud` entry should show `deep: false`, `steps: 1`, `tools: []`.
2. Make an apply fail halfway (for example, deny `s3:PutBucketPublicAccessBlock`). Expect "Partly finished", what
   exists, what was not created, and the AccessDenied reason. Then ask "did it work?" and expect the same answer.
3. "What happened to Plan #<old id>?" from a new chat. Expect `operation_history`, not `search_memory`.
4. "What did we discuss five days ago?" Expect "Searching previous conversations…".
5. "List my S3 buckets." Expect `cloud_inspect` ("Looking at your cloud (read-only)…").
6. Repeat 1 on Azure (storage account) and GCP (storage bucket).
7. Network: throttle to "Slow 3G" in DevTools and run an apply. Expect no false "Offline". Block `/health` only
   (DevTools request blocking). Expect "Can't reach Dora's server…" after about 2 probes and offline after 3. Toggle
   DevTools "Offline". Expect "Offline" immediately. Hide the tab for 2 minutes. Expect no offline flip.
8. Approval in Telegram/Slack shows `create S3 bucket "<name>"`.
