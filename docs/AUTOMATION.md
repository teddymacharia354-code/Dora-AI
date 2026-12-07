# Dora Automation

Automation turns Dora from "ask me each time" into "I keep an eye on this". An automation is a **stored, typed
workflow** with a schedule, a cloud account, a permission level and a lifecycle. It runs on Dora's own scheduler and
worker, never in a browser, and anything that would change infrastructure becomes an ordinary Dora plan that still
needs human approval.

This document is the engineering reference: what exists, how it is enforced, how to run it, and what is deliberately
not there yet.

---

## 1. What was audited before building

The feature was built on the existing product rather than beside it:

| Existing piece | Reused how |
| --- | --- |
| `models.CloudAccount` + `cloudauth` | every step resolves the automation's one account through the same credential path as chat |
| `aws` / `azure_cloud` / `gcp_cloud` `.inspect()` | read-only inspection primitives, no new cloud SDK path |
| `tfservice.propose_bound` + `terraform.run_tf_job` + `approvals` | plan steps create a normal plan; execution, verification and approval are unchanged |
| `contexts` roles/policies + `bindings` | authorization and account ownership, re-checked on every endpoint and every run |
| `worker.py` durable queue | the automation loop runs alongside it with its own lease-based queue for runs |
| `audit`, `Notification`, `secretscan`, `permissions.fix_card` | audit trail, in-app notifications, secret scanning, permission fix cards |
| `ai_providers` | AI design and investigation, with the same timeouts/fallback chain as chat |

Deliberately **not** reused: the browser's Firebase AI Logic client (automations must run without a browser) and the
`Job` table (a job belongs to a plan; runs need their own lifecycle, so `automation_runs` has its own queue with the
same claim/lease pattern).

---

## 2. Architecture

```
Automation (definition, version, next_run_at)
   │  tick(): atomic claim of due rows  ──────────────► AutomationRun (queued)
   │                                                        │ claim(): lease + attempts
   │                                                        ▼
   │                                            automation_engine.execute()
   │                                              inspect → analyze → report
   │                                              → notify → propose_plan
   │                                                        │
   │                                   propose_plan → Plan (proposed) ──► human approval
   │                                                        │            └─► Job (tf_apply) → verify
   └─ waiting_approval run reconciles with its plan's status ◄┘
```

* **Scheduler** (`automation_engine.tick`): selects `status=active AND next_run_at <= now AND active_run_id IS NULL`,
  then moves the row with a conditional `UPDATE` that also advances `next_run_at`. Two schedulers cannot create two
  runs: only one update matches. `max_runs_per_day` (per automation) and a per-workspace automation cap bound load.
* **Run queue** (`claim`): `UPDATE ... WHERE status='queued' AND (locked_until IS NULL OR locked_until < now)` sets
  `running`, a 300 s lease and increments `attempts`.
* **Crash recovery.** A run left in `running` whose lease expired is claimed again by the next worker, in a single
  conditional `UPDATE` (so two workers cannot both recover it; `recovered` is incremented and audited as
  `automation.run_recovered`). The step that was in flight is put back to `pending` — its output is only committed when
  the step completes — while completed steps are left untouched, so inspections, notifications and plans are never
  repeated. A run recovered more than five times is failed instead of looping forever.
* **Fencing.** Every write a worker makes is preceded, in the same transaction, by a conditional `UPDATE` that only
  matches while this worker still owns a running run **and that lease has not expired**. A worker whose lease was
  taken over matches nothing and abandons its result instead of overwriting the new owner's work (this also covers
  notification deduplication and the "is there already a plan for this run" check). A late heartbeat cannot revive an
  expired lease either: once time has run out, only recovery decides which worker owns the run.
* **Heartbeats.** Long steps renew the lease from a heartbeat thread (every min(30 s, lease/3)); when the heartbeat
  finds the run was taken over, the step's result is discarded. A renewal that fails is logged once per step (only the
  exception class: driver messages can echo connection strings) and the next beat retries; two consecutive failures
  count as ownership loss, so a worker that cannot prove it holds the lease stops and discards its step instead of
  outliving the lease silently. A worker that lost its lease never rewrites the run: it leaves `locked_by`, the status
  and the in-flight step untouched, so the row stays owned by the previous worker until its lease expires; the recovery
  claim then hands the run to a new worker and puts that step back to `pending`.
* **Execution** is step-by-step and commits after every step. A restart resumes at the next `pending` step; completed
  steps are not re-run. Cancellation is checked before each step, and steps that will never run are marked `skipped`
  (a cancelled or failed run shows no work as still pending). A step that is queued again after a retry or a recovery
  is reset to `pending` with no start or finish time, because it has not started.
* **Retries** are bounded: `retry.max_attempts` (1-5) with `backoff_seconds`, enforced through the same lease field.
  A failed attempt keeps completed steps and retries from the failed one. Exhausted retries mark the run failed; three
  consecutive failed runs move the automation to `needs_attention` and notify its owner.
* **Timeouts**: each run has `limits.timeout_seconds` (60-3600), checked between steps, on top of the provider timeouts
  already used by the AI layer and the OpenTofu runner's own limits.

### Definition (validated shape)

```json
{
  "schema": 1, "name": "...", "description": "...",
  "provider": "aws", "account_id": 12, "workspace_id": 3, "region": "us-east-1",
  "permission_level": 1,
  "scope": {"targets": ["s3", "ec2"]},
  "trigger": {"kind": "schedule", "schedule": {"kind": "daily", "time": "08:00", "timezone": "Africa/Nairobi"}},
  "steps": [
    {"type": "inspect", "target": "ec2"},
    {"type": "analyze", "focus": "unhealthy instances"},
    {"type": "report"},
    {"type": "notify"}
  ],
  "limits": {"max_steps": 12, "timeout_seconds": 900, "max_runs_per_day": 24},
  "retry": {"max_attempts": 2, "backoff_seconds": 120},
  "notifications": {"on": ["completed", "failed", "issue"]},
  "approval": {"mode": "none"}
}
```

Schedules: `daily`, `weekly` (1=Monday), `monthly` (day 1-28), `interval` (15 min-7 days), `once` (ISO datetime).
Times are local to the schedule's timezone and converted to UTC by `zoneinfo`, so a daily 08:00 stays at 08:00 across
DST changes. Every run stores the definition **version** it started with.

---

## 3. Permission levels

| Level | Name | What it can do |
| --- | --- | --- |
| 1 | Read-only | `inspect`, `analyze`, `report`, `notify`. The default for new automations |
| 2 | Plan-only | Everything above plus `propose_plan`, which creates a **proposed** plan. Nothing is applied |
| 3 | Approval-gated execution | Same steps as level 2; creating and activating it requires the `approve` permission. The plan it prepares still needs approval in Plans |

Level 4 (unattended changes) does not exist by design. There is no code path in which an automation applies a change
without a human approval: the only way to apply anything is `approvals.approve` → `Job` → `terraform.run_tf_job`.

---

## 4. AI: what the model may and may not do

* **Design** (`automation_ai.design`): natural language → definition. The result must pass
  `automation_spec.validate_definition`; a model cannot add a step type, widen scope, or raise the level beyond what
  the validator allows. If no provider is configured the endpoint answers `503 ai_unavailable` with a plain message
  and the template library still works.
* **Investigate** (`automation_ai.investigate`): receives only the facts the run collected, must answer from them, and
  its findings are labelled with evidence. When it is unavailable the report says so and still contains raw facts.
* **Plan drafting** (`automation_ai.plan_files`): produces `.tf` files that go through `tfpolicy.validate_files`,
  `leastprivilege` and the normal plan pipeline. Never executable code chosen by the model, never applied directly.

The AI never receives credentials (inspection runs in the worker with decrypted credentials that are not placed in
prompts), and never decides authorization: every step is dispatched by the engine against a validated definition.

---

## 5. Safety and approvals

* **Account binding.** An automation has exactly one `account_id` and `workspace_id`. Every run re-checks that the
  account still exists, belongs to the same organization, is `active`, and that the member may use it
  (`bindings.get_account`). A run can never touch another account.
* **Workspace authorization** is enforced per request with `contexts.require` (`view` to read, `use_cloud` to create,
  edit, run, pause, delete, `approve` for level 3) plus `contexts.workspace`, because a role alone does not say which
  workspaces a member may enter. Every automation and run path applies that visibility check, including detail, run
  history and run detail, so an id cannot be used to bypass the list. The list limits automations, recent runs and
  failure statistics to visible workspaces, and an explicitly requested `workspace_id` the member cannot see is
  refused with 404 rather than silently filtered.
* **Organization policy** `automation_enabled` switches the whole feature off per organization/workspace;
  `allowed_actions` narrows which cloud actions any plan (including one drafted by an automation) may use.
* **Declared scope.** `scope.targets` is what the automation is allowed to read, and it is what the console shows.
  Validation refuses a definition whose inspect steps read a target outside that scope, or that inspects without
  declaring any scope, so a read-only automation's shown scope is its real read boundary too. A `propose_plan` step
  refuses to prepare a plan when the run inspected a target outside that scope, and a definition with a plan step
  must declare a scope to validate. The `dii_observations` target reads Dora's cached infrastructure observations
  instead of the provider; it is read-only and returns counts, never raw resource identifiers. The check runs at planning time against the definition version the run is executing, so
  editing or duplicating an automation cannot widen what a plan is based on. The drafted OpenTofu is not parsed for
  resource types, which is why the plan still needs a human approval.
* **Plans are ordinary plans.** They carry the same digest binding (`hash_v=2`), the same approval endpoint, the same
  cost budget, change window, multi-approver and segregation-of-duties controls, and the same executor verification.
* **Revalidation.** `propose_bound` re-runs at plan creation *and* `terraform._setup` re-runs at execution; the saved
  plan hash, config hash and state serial must all match what was approved.
* **State ownership.** Plan files are generated from the automation's own account/region; no path lets a definition
  point at a different account.

### Secrets

Definitions are validated structural data; there is no field in which a credential can be stored. Notification bodies
and run errors are truncated provider messages. The automation's credentials are resolved inside the worker through
`cloudauth` and never written to a step output, report, notification or audit row.

---

## 6. Data model

| Table | Purpose |
| --- | --- |
| `automation_templates` | versioned template definitions (seeded idempotently by `automation_templates.ensure_seeded`) |
| `automations` | the live definition, lifecycle status, version, `next_run_at`, `active_run_id`, failure counters |
| `automation_versions` | every definition version; each run records the version it used |
| `automation_runs` | one row per execution: queue/lease fields, status, summary, report, findings, plan id |
| `automation_steps` | per-step status, output (facts, findings, plan id) and error |
| `notifications` | in-app notifications (`automation.*` kinds) |

Migration `0009_automation_and_trust` adds these plus `plan_approvals` and `tf_state_backups` (the trust layer). It is
additive; `downgrade()` drops only what it created.

Run history is pruned by the worker (`automation_engine.prune`, at most once per
`AUTOMATION_PRUNE_INTERVAL_SECONDS`). It deletes terminal runs older than `AUTOMATION_RUN_RETENTION_DAYS` (default
90) that are beyond the newest `AUTOMATION_RUNS_KEPT_PER_AUTOMATION` (default 100) of their automation. It never
deletes a queued, running or waiting run, an automation's active run, or a run whose plan can still be approved or
applied. Steps go with their run, and one audit entry per organization records the deletion.

---

## 7. API

All endpoints require a session and resolve effective permissions server-side.

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| GET | `/api/automation-templates` | view | seeded library, grouped by category |
| POST | `/api/automations/design` | use_cloud | natural language → validated definition (`503` without AI) |
| GET | `/api/automations` | view | list + actionable stats + recent runs + upcoming |
| POST | `/api/automations` | use_cloud | create (optionally activate); level 3 also needs `approve` |
| GET | `/api/automations/{id}` | view | detail, definition, versions, runs, effective capabilities |
| PUT | `/api/automations/{id}` | use_cloud | edit → new version; refused while a run is running |
| POST | `/api/automations/{id}/validate` | view | re-validate and show the next run time |
| POST | `/api/automations/{id}/activate` | use_cloud (+`approve` for level 3) | validates and registers the schedule |
| POST | `/api/automations/{id}/pause` \| `/resume` | use_cloud | pause stops new runs, never interrupts one |
| POST | `/api/automations/{id}/run` | use_cloud | one manual run; refused if a run is active |
| POST | `/api/automations/{id}/duplicate` | use_cloud | copy as a draft |
| DELETE | `/api/automations/{id}` | use_cloud | refused while a run is active; deletes runs and steps, keeps audit |
| GET | `/api/automations/{id}/runs` | view | run history |
| GET | `/api/automation-runs/{id}` | view | steps, outputs, findings, report |
| POST | `/api/automation-runs/{id}/cancel` | use_cloud | queued/waiting runs cancel immediately; running stops before the next step |
| GET/POST | `/api/notifications`, `/api/notifications/{id}/read`, `/api/notifications/read-all` | session | in-app only |

Plans created by automations appear in the existing Plans surface; their `tf.origin` records
`{"automation_id", "run_id"}`.

---

## 8. Frontend

`app/static/automation.js` (loaded by `console.html`) adds `#/automation` to the console navigation:

* dashboard: totals, active/paused/attention, failed runs (7 days), upcoming runs, notifications, automation list,
  recent runs;
* `#/automation/new`: template library by category + "Create with Dora";
* `#/automation/t/<key>`: configure a template;
* `#/automation/a/<id>`: detail, workflow, schedule, level, runs, edit/duplicate/pause/resume/run/delete;
* `#/automation/run/<id>`: step timeline, findings, report, related plan, cancel. A cancelled run keeps the error of
  an earlier failed attempt in a separate, labelled box; it is never shown as the reason the run was cancelled.

Every action calls the API; there is no client-side scheduling and no optimistic "active" state.

---

## 9. Running it

```bash
python -m app.worker          # starts the existing job worker + the automation scheduler/worker thread
alembic upgrade head          # creates the automation and trust tables
```

The scheduler and run processor are a daemon thread inside the worker process, so a deployment needs at least one
worker. Several workers are safe: claims are conditional and leases recover crashed runs. Automation work never runs in
an API request, so chat latency is not affected.

Relevant environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `AUTOMATION_RUN_LEASE_SECONDS` | `300` | lease for a claimed run before another worker may take it |
| `AUTOMATION_RUN_RETENTION_DAYS` | `90` | a terminal run older than this is pruned |
| `AUTOMATION_RUNS_KEPT_PER_AUTOMATION` | `100` | newest runs of an automation that are never pruned |
| `AUTOMATION_PRUNE_INTERVAL_SECONDS` | `3600` | how often the worker runs the retention pass |
| `JOB_POLL_SECONDS` | `2` | the automation loop's idle poll |
| `DORA_AI_*` | — | same provider chain and timeouts as chat; without a provider, templates still run |

---

## 10. Tests actually run

`tests/test_automation.py` (40 tests) and `tests/test_trust.py` (12 tests), plus the existing 255. They cover:

* authentication, cross-organization isolation, organization policy off, invalid definitions, missing account;
* workspace visibility on the list endpoint: invisible automations, their runs and their statistics are absent, and
  requesting an invisible `workspace_id` returns 404;
* template validity (every shipped template is executed through the validator);
* lifecycle: draft → activate → pause → resume → run → duplicate → delete, version bump on edit;
* one run at a time, manual-run refusal for drafts, cancellation;
* schedule math including timezone conversion, weekly/monthly/interval/once;
* scheduler: one run created, `next_run_at` advanced, no overlapping run on the second pass;
* lease recovery: an expired `running` lease is reclaimed atomically, the in-flight step goes back to `pending`, the
  completed step is kept and its provider call is not repeated, the dead worker cannot write, heartbeat renews the
  lease and refuses after takeover, a late heartbeat cannot revive an expired lease before anyone claims it, a failing
  heartbeat is logged once per step and repeated failures make the worker discard its step, a repeatedly abandoned
  run is failed and the automation's reference is cleared, and `tick` repairs orphaned/terminal `active_run_id`
  references;
* retries and recovery do not repeat a completed notification; a recovered notify step does not post twice;
* execution: inspect + analyze + report, step persistence, report content, completed notification;
* failure: failed step, permission fix card, no credential leakage in step error/report/run error;
* retry: requeued with backoff, second attempt claimed and completed with `attempts == 2`;
* cancellation marks the steps it will never run as `skipped`, a retried step is `pending` with no stale
  start/finish timestamps, and a cancelled run reports an earlier attempt's provider error separately from its
  cancellation reason;
* plan step: `waiting_approval` with a real `Plan` row carrying `tf.origin`, then reconciliation to `completed` when the
  plan completes;
* scope: a plan is refused when the run inspected outside the automation's declared scope, and a plan step without a
  declared scope does not validate;
* retention: old terminal runs and their steps are pruned, while recent runs, live runs and a run whose plan can still
  be approved are kept, and the deletion is audited.

They use a real SQLite database and the real engine. The only simulated parts are provider inspection and the AI
functions (monkeypatched). **No test creates real cloud infrastructure**, and no real AI provider is called.

---

## 11. Known limitations (honest)

* **No event-driven triggers yet.** Only `schedule` and `manual`. The definition has a `trigger.kind` field so event
  triggers can be added, but nothing claims cloud events, because no event source (EventBridge, Cloud Audit Logs,
  Activity Log) is connected. "Change review" is a scheduled comparison, not real-time detection.
* **No billing API.** Cost automation uses resource inventory and the plan-time price table; it never reads your bill,
  and says so in its description.
* **No CloudWatch/Azure Monitor/GCP Monitoring metrics.** "Idle" means stopped or untagged, as documented in the
  template.
* **AI analysis quality depends on the configured provider.** With none configured, `analyze` is skipped with a stated
  reason and the report still contains raw facts.
* **Azure/GCP automation templates** are not shipped yet; the engine and target list support them, but templates are
  AWS-first by design until their inspection coverage is exercised.
* **n8n / third-party engines were not used.** n8n is source-available under the Sustainable Use License, not OSI
  open source, and embedding it in a commercial SaaS would require a licensing decision. Dora's engine is small and
  specific to cloud engineering.
* **Notifications are in-app only.** Email/Slack delivery is a future extension; the notification table is the seam.
* **History retention is coarse.** Pruning deletes whole runs by age and count; the audit log keeps one entry per
  prune, not a per-run tombstone, so a pruned run's step output is gone rather than archived elsewhere.
* **No Prometheus/OTel metrics for automation yet.** Runs, steps, timings and failures are persisted and queryable via
  the API/audit log, but not exported as metrics.
