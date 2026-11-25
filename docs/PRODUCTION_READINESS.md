# Production-readiness and enterprise trust checklists

Legend: [x] done in this branch, [~] partial, [ ] not done.

## Production readiness

- [x] Additive, reversible migration (0008) with upgrade/downgrade test (SQLite)
- [ ] Migration tested on PostgreSQL
- [x] Degraded mode when the operator schema is missing (503 + UI notice, rest of app works)
- [x] Liveness `/health` and readiness `/ready` (database, schema, operator schema, config)
- [x] Structured JSON logs with request ids (`LOG_FORMAT=json`)
- [~] Rate limiting (per token, per process; not shared across replicas)
- [x] Background work in the existing durable worker (audit sealing, optional discovery)
- [ ] Metrics endpoint / dashboards (logs only in v1)
- [~] Backup/restore documented (`DEPLOYMENT.md`); not rehearsed
- [ ] Real-cloud integration tests passed
- [ ] Load test
- [x] Secrets never stored in plain text (Fernet for credentials, SHA-256 for tokens)
- [x] All new behaviour behind existing auth; demo data behind a flag

## Enterprise trust

- [x] No unapproved change can run; agent has no approve/execute tool
- [x] Two-person rule and no self-approval in production, enforced in code
- [x] Approval bound to the exact plan digest
- [x] Change freeze
- [x] Risk, blast radius (or "Unknown"), rollback guidance shown before approval
- [x] Tamper-evident audit log with export and offline verification
- [~] Append-only audit storage (PostgreSQL trigger, untested in CI)
- [ ] External anchoring of the audit head
- [x] Scoped, expiring, revocable API tokens
- [x] Least-privilege IAM templates (need real-cloud validation)
- [ ] SSO / SAML / SCIM
- [ ] MFA / step-up for approvals
- [ ] Data residency options
- [ ] Third-party penetration test
- [ ] SOC 2 report
- [x] Honest documentation of limits (`KNOWN_LIMITATIONS.md`)
