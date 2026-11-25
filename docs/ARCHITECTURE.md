# Architecture (operator v1)

```
Browser (SPA app/static/index.html, model runs here via Firebase AI Logic)
   │  HTTPS, JWT session or scoped API token
   ▼
FastAPI app (app/main.py)
   ├─ /api/*        existing: auth, chats, plans, approvals, accounts, hybrid tool loop
   ├─ /api/op/*     NEW operator API (app/operator_api.py)
   ├─ /health       liveness            /ready  NEW readiness (DB, schema, operator schema, config)
   │
   ├─ policy.py     environment tiers, approval rules (prod floor enforced in code)
   ├─ approvals.py  single approval path for web + chat; per-digest signatures; atomic queueing
   ├─ risk.py       risk score, scope, blast radius (from observed relationships only), rollback guidance
   ├─ inventory.py  normalize inspector output → inventory_resources; change timeline; freshness; drift
   ├─ findings.py   deterministic rules over inventory; lifecycle; propose_remediation (PROPOSED plan only)
   ├─ costs.py      CSV import (FOCUS or simple); summary (fact); anomaly/forecast (estimate); waste
   ├─ incidents.py  alert normalization (generic/Alertmanager/CloudWatch), dedupe, correlation, hypotheses
   ├─ auditchain.py per-org hash chain over audit rows; verify; JSON Lines export + offline verifier
   ├─ tokens.py     dora_pat_ scoped tokens (hash only), principal dependency
   ├─ operator_tools.py  agent tools over the above (read-only + propose)
   └─ obs.py        request ids, JSON logs (LOG_FORMAT=json), readiness
   │
   ▼
Database (PostgreSQL in production, SQLite in tests) ── migration 0008 adds 13 tables
   ▲
Worker (app/worker.py): existing job queue (leases, heartbeats, verify, resume) +
   NEW operator_tick: seal audit rows every loop; optional scheduled discovery (DISCOVERY_INTERVAL_MINUTES, off by default)
   │
   ▼
Cloud providers: read-only inspectors (aws.py, azure_cloud.py, gcp_cloud.py) and allowlisted actions / OpenTofu
```

## Principles

1. **The model proposes, code decides.** The model in the browser can only call server tools. No tool approves or
   executes. Approval and execution are separate HTTP paths that require a human session.
2. **One approval path.** Web and chat approvals both go through `approvals.approve`, which loads the environment
   policy, checks role, requester, freeze, typed confirmation, channel and digest, records a signature bound to the
   plan digest, and queues the job with a conditional `UPDATE ... WHERE status='proposed'` so only one job is ever
   created.
3. **Evidence over assertion.** Inventory rows carry `source`, `confidence`, `last_seen`; findings carry evidence
   and stated limits; costs carry `kind` (`fact` / `estimate`) and a basis; incidents carry hypotheses with
   confidence. Unknown is a first-class answer.
4. **Backward compatible.** Accounts without an environment keep the original single-admin flow. If migration 0008
   is not applied, `/api/op/*` returns 503 `operator_store_unavailable`, the UI shows a degraded notice, and every
   older feature keeps working (`policy.store_available`).
5. **No new outbound connections by default.** Scheduled discovery is off unless `DISCOVERY_INTERVAL_MINUTES` > 0.
   Alerts and costs are pushed to Dora; Dora does not poll billing APIs or follow SNS subscription URLs.

## Status by component

| Component | Status |
|---|---|
| Policy, approvals, signatures, freeze, typed confirm | Implemented and tested |
| Risk / blast radius / rollback guidance | Implemented and tested (blast radius limited to observed relationships) |
| Inventory normalize / record / freshness / drift | Implemented and tested with fixtures; real inspectors need real-cloud validation |
| Findings rules and lifecycle | Implemented and tested |
| `s3_block_public_access` action with verification | Implemented and tested with a fake S3 client; needs real-cloud validation |
| Cost import, summary, anomaly, forecast, waste | Implemented and tested |
| Incident intake, dedupe, correlation, transitions, postmortem draft | Implemented and tested |
| Audit hash chain, verify, export, offline verifier | Implemented and tested; PostgreSQL append-only trigger written in 0008 but only exercised on SQLite in CI |
| Scoped API tokens and per-token rate limit | Implemented and tested (rate limit is in-memory per process) |
| Operator UI | Implemented; verified manually with screenshots; no automated browser test for the new pages |
| Agent operator tools | Implemented and tested (tool layer); model behaviour itself is not evaluated against a live model in CI |
| Scheduled discovery | Implemented, opt-in, unit-level only |
| SSO/SAML, MFA, viewer role, distributed rate limits, live billing APIs | Designed, not implemented (`ROADMAP.md`) |
