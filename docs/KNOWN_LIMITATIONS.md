# Known limitations (operator v1)

Read this before trusting Dora with a production account.

## Not validated against real clouds

- No code in this branch was run against a real AWS, Azure, GCP or OpenTofu provider. Inspectors, the
  `s3_block_public_access` action, its verification and the IAM templates are validated only with fakes and by
  reading the SDK calls.

## Inventory and dependencies

- Coverage is limited to what the existing inspectors read: AWS S3 buckets, EC2 instances, security groups; Azure
  resource groups, storage accounts, VMs, NSGs; GCP buckets, instances, firewalls. Everything else is invisible and
  the UI says so.
- S3 bucket region and tags are not read; S3 rows show the account region.
- Relationships are only those visible in inspector output (e.g. instance → security group). Blast radius is
  therefore often "Unknown", which is the honest answer.
- Firewall/NSG findings have `partial` confidence (Dora cannot see upstream controls like WAFs or private routing).
- Change attribution only links to a Dora plan; changes made outside Dora show as "cause unknown".

## Cost

- No live billing API. Cost data comes from CSV import (FOCUS columns or a simple format) or demo data.
- Anomaly detection (trailing mean / standard deviation) and forecasting (recent daily average) are simple
  heuristics, labelled as estimates with a confidence and method.
- Waste findings (e.g. stopped VMs) show "saving unknown" unless billed records for that resource exist.

## Incidents

- Hypotheses are rule-based (recent changes, matched resources, open findings). They are prompts for a human, not
  diagnoses. Nothing is auto-resolved or auto-remediated.
- No paging, escalation policies or SLA timers.

## Security and operations

- No SSO, SAML or MFA. No viewer role.
- Rate limiting and alert dedupe are in memory per process.
- No request-body size limit in the app; configure one at the reverse proxy for the alert webhook.
- The audit chain detects edits by anyone who does not also rewrite the seals. A database superuser can rewrite
  both unless the head hash is exported to storage they cannot write. That export is manual in v1.
- The PostgreSQL append-only trigger is created by migration 0008 but CI runs on SQLite only.
- `s3_block_public_access` reversal re-applies prior settings recorded in the job result via a new plan; it does not
  snapshot other bucket attributes. No automatic rollback anywhere.
- `environments.auto_rollback` is stored but has no effect.

## UI

- Operator page bodies are English only (navigation labels are translated into all 7 locales).
- No automated browser tests for the new pages; verified manually on fixture data.
