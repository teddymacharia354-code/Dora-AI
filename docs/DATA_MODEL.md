# Data model (migration 0008_operator_v1)

All new tables carry `org_id` and every query in `app/operator_api.py` filters by the caller's org. Migration
`0008` is additive (no existing column changed or dropped) and has a working downgrade to `0007`
(`tests/test_operator_migration.py` runs upgrade head → downgrade 0007 on SQLite). Existing data is untouched:
accounts without an environment mapping keep the legacy approval rules.

| Table | Purpose | Key columns |
|---|---|---|
| `environments` | Named environment with a tier and policy | `tier` (dev/staging/prod), `required_approvals`, `allow_self_approval`, `change_freeze`, `auto_rollback` (stored, not acted on in v1), `notes` |
| `account_environments` | Maps a cloud account to one environment | `account_id` (unique), `environment_id` |
| `plan_approvals` | One signature per approver per plan digest | `plan_id`, `user_id`, `plan_hash`, `via` (web/chat), unique (`plan_id`,`user_id`,`plan_hash`) |
| `discovery_runs` | Each read-only discovery | `source` (manual/scheduled/demo), `status` (ok/partial/failed), `counts`, `errors` |
| `inventory_resources` | Normalized resource | `provider`, `region`, `rtype` (normalized), `native_type`, `native_id`, `tags`, `owner` (from tags), `config` (redacted), `relationships`, `managed_by` (dora_plan / unknown), `source` (`observed`/`demo`), `confidence` (high/partial/low), `config_hash`, `first_seen`, `last_seen`, `deleted_at` |
| `inventory_changes` | Timeline: created / modified / deleted | `kind`, `diff` (changed keys), `attributed_plan_id` (only when a Dora plan touched the same native id recently; otherwise null = "unknown cause") |
| `findings` | Posture and waste findings | `rule_id`, `category`, `severity`, `evidence`, `remediation`, `remediation_action`, `fingerprint` (org+account+rule+native id), `status` (open/suppressed/resolved), suppression fields with mandatory reason and expiry, `plan_id` |
| `cost_records` | Imported billed cost lines | `day`, `service`, `resource_native_id`, `amount`, `currency`, `tags`, `source` (focus/simple/demo), `import_id` |
| `alerts` | Raw alert after normalization | `source`, `external_id`, `fingerprint`, `severity`, `status` (firing/resolved), `payload` (size-capped), `incident_id` |
| `incidents` | Grouped alerts | `fingerprint`, `severity`, `status` (open/acknowledged/mitigated/resolved), `owner_user_id`, `context` (correlated changes, related resources), `hypotheses`, `postmortem`, `alert_count` |
| `incident_events` | Incident timeline | `kind` (alert/status/note/assign), `actor_user_id`, `detail` |
| `api_tokens` | Automation tokens | `prefix` (public), `token_hash` (SHA-256 of the secret; raw value never stored), `scopes`, `expires`, `last_used`, `revoked` |
| `audit_seals` | Hash chain over `audit_events` | `audit_id`, `seq` (per org), `prev_hash`, `entry_hash`, `sealed_at` |

`users.role` now accepts `approver` in addition to `admin` and `member` (string column, no schema change).

## Retention (designed, not enforced in v1)

Nothing is deleted automatically. Recommended defaults for operators: audit events and seals indefinitely (or per
your compliance regime; export before any purge); alerts 90 days; inventory changes 1 year; cost records 13 months.
A purge job is on the roadmap; purging audit rows would break chain verification for older ranges unless the
export is kept, which is why it is not automatic.
