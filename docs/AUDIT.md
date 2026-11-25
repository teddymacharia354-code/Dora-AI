# Internal audit of Dora at `main` 0e1527d (before this upgrade)

Method: read every module in `app/`, the migrations, tests, CI workflow, Dockerfile and docs; ran the test suite
(219 passed on Python 3.14 with SQLite). No real cloud account was used, so anything that talks to AWS, Azure, GCP
or OpenTofu against a real provider is classified by reading code, not by running it.

## Real and valuable (implemented and tested)

| Area | Evidence |
|---|---|
| Approval gate bound to an exact plan digest (org, user, provider, account, region, files, saved-plan SHA, state serial) | `app/planning.py`, `app/approvals.py`; `tests/test_v3_core.py`, `tests/test_core.py` |
| Single approval code path for web and chat channels; atomic conditional update stops double approval | `approvals.approve`; `tests/test_v3_policy.py` |
| Plan expiry (24h) and typed confirmation for high-impact plans (`APPROVE <id>`) | `planning.is_expired`, `needs_confirm` |
| Durable DB job queue with leases, heartbeats, retries, resume of verified prefix, cancel | `app/worker.py`, `app/executor.py`; `tests/test_queue.py` |
| Interrupted OpenTofu apply is never auto-replayed; marked partial for human review | `worker._fail_interrupted_apply` |
| Action allowlist with strict parameter validation (no arbitrary API calls) | `app/actions.py`; `tests/test_core.py` |
| OpenTofu policy: provider allowlist, no modules/provisioners/backends/external data, region pinning | `app/tfpolicy.py`; `tests/test_tfpolicy.py` |
| Secret scanning of HCL, assets and uploads, redaction | `app/secretscan.py` |
| Encrypted credentials (Fernet) and encrypted state snapshots | `app/security.py`, `app/terraform.py` |
| Per-chat account/region binding, private vs shared accounts, org isolation | `app/bindings.py`; `tests/test_v3_core.py` |
| Auth: bcrypt, JWT sessions, enumeration-safe login, OAuth (Google/GitHub), CORS allowlist, rate limiter | `app/api.py`, `app/oauth.py`, `app/authcore.py`; `tests/test_auth.py` |
| Hybrid model loop (model runs in the browser; the server never calls a model; tool-call cap per turn) | `app/hybrid_api.py`; `tests/test_hybrid.py` |
| Seven-locale UI with key-parity test | `tests/test_locales.py` |

## Implemented but untested against real systems

| Area | Risk |
|---|---|
| AWS execution and verification (`actions.py` boto3 calls) | Only validated by reading; tests stub or skip real calls |
| Azure and GCP inspect/execute | Never run against a real subscription/project in CI |
| OpenTofu plan/apply/verify (`terraform.py`) | Needs a `tofu` binary and real credentials; CI does not run it |
| Chat channels (Telegram/WhatsApp/Slack-style webhooks) | Unit-tested parsing only |
| Snapshot storage to S3 | Local fallback tested; S3 path not exercised |

## Placeholder or aspirational

- Cost: plans carry a model-supplied `est_monthly_cost` with free-text assumptions. There is no billing data, so
  any cost figure was an estimate by the model. Not a cost product.
- "Security": the read-only inspectors return lists of risky rules, but nothing persists them, scores them, tracks
  them over time or offers a remediation.
- "Monitoring": none. No alert intake, no incident object, no timeline.

## Missing for a credible operator

1. No environment concept: a production account and a sandbox account were treated identically.
2. Only `admin` and `member` roles; an admin can approve their own plan, including in production (no two-person rule).
3. No normalized inventory, relationships, freshness or confidence; inspector output was ephemeral chat data.
4. No findings engine, no cost records, no incidents.
5. No risk score, blast radius or rollback plan shown at approval time.
6. Audit log is a mutable table with a "last 100 events" endpoint; no export, no tamper evidence.
7. No API tokens for automation; no readiness probe (only `/health` liveness); in-memory rate limiting only.
8. No documented least-privilege IAM templates.

## Blockers to production use (before this PR)

- Self-approval in production and no environment policy (highest severity for a change-making product).
- Mutable audit trail (blocks any compliance evidence story).
- No read-only "first value" path that does not involve the model proposing changes.

## Prioritized defects and gaps (what this PR addresses)

| # | Gap | Severity | Addressed in this PR |
|---|---|---|---|
| 1 | No environment-aware approval policy; self-approval in prod | Critical | Yes: `app/policy.py`, `plan_approvals` table |
| 2 | Mutable audit, no export | High | Yes: hash-chain seals + verify + export (`app/auditchain.py`) |
| 3 | No estate system of record | High | Yes: `app/inventory.py` (normalized, freshness, confidence, change timeline) |
| 4 | No posture findings | High | Yes: `app/findings.py` |
| 5 | No risk / blast radius / rollback at approval | High | Yes: `app/risk.py`, shown on plan cards |
| 6 | No cost data | Medium | Yes: imported cost records + waste/anomaly/forecast (`app/costs.py`) |
| 7 | No incident triage | Medium | Yes: alert intake, dedupe, correlation, hypotheses (`app/incidents.py`) |
| 8 | No automation tokens / readiness | Medium | Yes: scoped API tokens, `/ready` |
| 9 | SSO/SAML, MFA, distributed rate limiting | Medium | No: designed only, see `docs/ROADMAP.md` |
| 10 | Real-cloud validation of executors | High | No: integration-test plan in `docs/TESTING_AND_EVALUATION.md` |
