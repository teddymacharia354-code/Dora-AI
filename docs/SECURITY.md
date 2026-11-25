# Security architecture and threat model (operator v1)

Scope: the FastAPI server, worker, database, browser SPA and the cloud credentials Dora stores. Existing controls
from `main` (bcrypt, JWT, OAuth with PKCE, Fernet-encrypted credentials and state, secret scanning, action
allowlist, OpenTofu policy, CORS allowlist) are unchanged and described in `AUTHENTICATION.md` and `AUDIT.md`.

## Assets

1. Cloud credentials (highest value: they can change production).
2. The approval decision (whoever controls it controls the cloud).
3. The audit trail (evidence for incident review and compliance).
4. Inventory, findings, costs and incidents (sensitive: they map the estate and its weaknesses).
5. API tokens.

## Threats and controls

| # | Threat | Control | Status |
|---|---|---|---|
| T1 | Model (or prompt-injected content in tags, alerts, files) tries to make a change | No approve/execute tool; approval needs a human JWT session; injected text is returned as data | Implemented and tested |
| T2 | One person pushes a change to production alone | Prod tier: ≥ 2 distinct approvers, requester cannot approve, enforced in `policy.effective` even if the DB row says otherwise | Implemented and tested |
| T3 | Plan altered after approval (files, region, account) | Signatures bound to plan digest; executor re-checks digest before running | Implemented and tested |
| T4 | Approval replay / double execution | Unique (plan, user, digest) signatures; conditional status update creates at most one job | Implemented and tested |
| T5 | Change during a freeze | `change_freeze` → HTTP 423 on approve | Implemented and tested |
| T6 | Chat channel spoofing used to approve prod | Prod approvals are web-only | Implemented and tested |
| T7 | Leaked API token used to approve or administer | Tokens have scopes (`read`, `alerts:write`, `costs:write`, `audit:export`), cannot approve or manage policy, expire (≤ 365 days), revocable, SHA-256 hash stored only, per-token rate limit | Implemented and tested |
| T8 | Cross-tenant data access | Every operator query filters by `org_id`; tests cover another org's admin | Implemented and tested |
| T9 | Audit rows edited or deleted to hide an action | Per-org SHA-256 hash chain, verify endpoint, JSON Lines export verifiable offline; PostgreSQL trigger rejects UPDATE/DELETE on `audit` and `audit_seals` | Chain: implemented and tested. Trigger: written, not run in CI (SQLite) |
| T10 | DB superuser rewrites rows and seals consistently | Not detectable by the chain alone. Mitigation: export `head_hash` regularly to write-once storage outside the DB admin's control | Designed, manual in v1 |
| T11 | Secrets leaking into alerts, inventory config or exports | Secret scanner redaction on alert payloads (size-capped at 20 000 chars) and inventory config | Implemented and tested |
| T12 | Webhook flooding | Per-token rate limit (`TOKEN_RATE_PER_MINUTE`), dedupe window | Implemented (in-memory, per process). No request-body size limit in the app: set one at the reverse proxy |
| T13 | SNS subscription URL used for SSRF | `SubscriptionConfirmation` messages are refused; Dora never fetches the URL | Implemented and tested |
| T14 | Demo data mistaken for real or executed | Demo accounts have no credentials, status `demo`, never executable; load endpoint 404 unless `DORA_DEMO_DATA=true` | Implemented and tested |
| T15 | Over-privileged cloud credentials | Least-privilege templates in `IAM_LEAST_PRIVILEGE.md`; Dora cannot enforce what the customer grants | Documented |
| T16 | Account takeover of an approver | Strong passwords, rate-limited login, OAuth. No MFA or SSO in v1 | Gap, see `ROADMAP.md` |
| T17 | Stolen browser session approves | JWT expiry; typed confirmation for prod. No step-up auth | Gap |

## Residual risks we accept for v1 (and say so)

- No MFA/SSO: approvers' accounts are the weakest link. Pilot customers should use OAuth sign-in with a provider
  that enforces MFA.
- Rate limits and dedupe are per process. Multiple API replicas multiply the effective limit.
- The cloud actions and OpenTofu paths have not been run against real providers by us.
- The model runs in the user's browser; a malicious browser extension can see what the user sees. It still cannot
  approve without the user's session and the typed confirmation.

## Reporting

Security issues: open a private security advisory on the GitHub repository rather than a public issue.
