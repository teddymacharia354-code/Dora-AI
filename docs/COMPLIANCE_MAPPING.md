# Compliance mapping (informational, not a certification)

Dora is **not** SOC 2 or ISO 27001 certified. This table shows which Dora features can produce evidence for
common controls a customer's auditor may ask about. Whether a control is met depends on how the customer
configures and operates Dora.

| Control theme | SOC 2 (TSC 2017) | ISO 27001:2022 Annex A | Dora feature | Status |
|---|---|---|---|---|
| Change authorization and segregation of duties | CC8.1 | 8.32, 5.3 | Environment policy, two-person rule in prod, no self-approval | Implemented and tested |
| Logging and monitoring of changes | CC7.2, CC8.1 | 8.15 | Audit log with hash chain, export | Implemented and tested |
| Protection of log information | CC7.2 | 8.15 | Chain verify; PostgreSQL append-only trigger; external head-hash export | Chain tested; trigger untested in CI; export of head manual |
| Least privilege | CC6.1, CC6.3 | 5.15, 8.2 | Roles admin/approver/member; scoped API tokens; IAM templates | Implemented; IAM templates need real-cloud validation |
| Vulnerability / misconfiguration management | CC7.1 | 8.8, 8.9 | Findings engine with lifecycle and suppression reason/expiry | Implemented and tested (limited rule set) |
| Incident management | CC7.3-CC7.5 | 5.24-5.27 | Incidents, timeline, owner, postmortem draft | Implemented and tested (no paging, no SLA tracking) |
| Asset inventory | CC6.1 | 5.9 | Normalized inventory with freshness | Implemented; coverage limited to S3/EC2/SG, Azure RG/storage/VM/NSG, GCP buckets/instances/firewalls |
| Authentication strength | CC6.1 | 5.17, 8.5 | Passwords, OAuth | No MFA/SSO in v1 (gap) |
