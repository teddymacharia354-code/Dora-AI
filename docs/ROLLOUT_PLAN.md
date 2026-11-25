# Migration and rollout plan

## 1. Merge (no behaviour change for existing users)

- Accounts are unclassified after migration, so approvals behave exactly as on `main` (single admin approval).
- Operations appears in the navigation; with no data it shows empty states and guidance.
- Demo data stays off (`DORA_DEMO_DATA` unset). Scheduled discovery stays off (`DISCOVERY_INTERVAL_MINUTES=0`).

## 2. Deploy

1. Back up the database (`pg_dump`).
2. Deploy the new image to the worker and API. The API tolerates the schema being one step behind (503 degraded
   mode for `/api/op/*` only).
3. Run `alembic upgrade head` (applies 0008). Check `GET /ready` shows `operator_schema: ok`.
4. Roll back if needed: redeploy the previous image; optionally `alembic downgrade 0007` (drops only the new tables,
   losing operator data, not existing data).

## 3. Internal dogfood (1-2 weeks)

- Create `dev`, `staging`, `prod` environments; map accounts. Give a second person the `approver` role.
- Run read-only discovery manually; review findings for false positives.
- Run the real-cloud integration plan (`TESTING_AND_EVALUATION.md`) in sandbox accounts.
- Export the audit log and verify it offline.

## 4. Design-partner pilot (read-only first)

- Week 1-2: read-only IAM only. Value = inventory, findings, cost import, incident intake.
- Week 3+: add the narrow write identity for `dev`/`staging` only. Prod writes only after the customer reviews the
  audit export and the two-person flow.
- Success measures: time to first finding, false-positive rate, plans proposed vs approved, zero unapproved changes.

## 5. General availability gates

SSO + MFA, PostgreSQL CI, shared rate limits, external audit anchoring and passed real-cloud tests (see
`PRODUCTION_READINESS.md`).
