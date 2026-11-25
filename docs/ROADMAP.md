# Roadmap (designed, not implemented)

Ordered by what blocks real customer trust first.

## Next (before any paid production pilot)

1. Real-cloud validation of the integration plan in `TESTING_AND_EVALUATION.md`; fix whatever it finds.
2. PostgreSQL in CI; test the append-only trigger and migration 0008 on PostgreSQL.
3. SSO (OIDC first, SAML second) and MFA / step-up authentication for production approvals.
4. Read-only `viewer` role; per-environment approver groups.
5. Scheduled head-hash export of the audit chain to write-once storage (e.g. S3 Object Lock).
6. Shared rate limiting and alert dedupe (database or Redis) for multi-replica deployments; request-size limits.
7. Playwright smoke tests for the Operations pages; translate operator page bodies into the 7 locales.

## Later

- Live billing connectors (AWS CUR 2.0 / Cost Explorer, Azure Cost Management exports, GCP BigQuery billing export)
  instead of CSV import only.
- More inspectors: IAM users/keys age, RDS/Cloud SQL public access and backups, KMS, load balancers, Kubernetes
  read-only.
- Dependency graph from flow logs / tags / IaC state to improve blast radius beyond observed relationships.
- Pre-approved, narrowly scoped runbooks for low-risk incident actions (still with approval, with auto-rollback only
  where the inverse is proven safe).
- Retention/purge job with chain-preserving checkpoints.
- Notifications for "approval needed" to Slack/Teams (approval itself stays in the web app for prod).

## Out of scope for v1 (intentionally)

- Autonomous remediation of any kind.
- Kubernetes mutation.
- Writing to customers' ticketing or paging systems.
- Cost optimization that buys commitments (Savings Plans, reservations).
