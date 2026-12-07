# Dora Infrastructure Intelligence

DII connects observed cloud resources to their dependencies and brings that evidence into a saved plan review. Dora continues to use its existing cloud connections, permissions, OpenTofu execution, audit history, and required human approval.

```mermaid
flowchart LR
    Cloud[Cloud provider APIs] --> Inventory[Dora discovery]
    Inventory --> SQL[(PostgreSQL observations and outbox)]
    SQL --> Worker[Graph projection worker]
    Worker --> Relate[(Per-organization Relate directories)]
    Relate --> Query[Authorized dependency queries]
    SQL --> Query
    Query --> UI[Console, agent tools and plan impact]
```

## Data and access

PostgreSQL is canonical. Discovery writes allowlisted provider observations and relationship evidence with outbox references in the same transaction. The dedicated projection worker reads canonical rows, writes the embedded Relate graph, and acknowledges events after graph commit. Failed work is retried with backoff. Replayed work uses stable keys.

A resource identity includes provider, verified native account, location, kind, and provider-native identifier. A projected key additionally identifies the Dora connector and workspace grant. The API checks active organization, workspace visibility, account ownership or sharing, and current provider policy. An organization-wide connection is usable from every workspace the caller can see; a workspace-scoped connection is only usable inside its own workspace, matching `bindings.resolve`. Queries filter both endpoints and authorize canonical resources at every hop. The graph is organization-local and contains no cloud credentials, raw plan output, or memory-note text. Observations are kept until the cloud connection is deleted: a bounded scan never removes a resource just because it was not returned.

Relationship evidence records the provider field and the time it was observed. Attachments indicate provider metadata references. They do not establish that a service actually sends traffic over the link. Inventory returns bounded observations. Absence from a later bounded scan is insufficient evidence of deletion.

## Coverage

| Provider | Collected inventory | Relationship evidence |
| --- | --- | --- |
| AWS | VPC, subnet, route table, internet and NAT gateway, security group, instance, load balancer, target group, Auto Scaling group, RDS instance, S3 bucket, Lambda function | Allowlisted VPC, subnet, group, gateway, load-balancer and target-group references where both endpoints were observed |
| Azure | Resource groups, storage accounts, virtual machines | Parent resource group from the ARM resource ID |
| Google Cloud | Project, Compute Engine instance, Cloud Storage bucket | Membership in the connected project |

AWS discovery reads one region per run. Azure discovery covers the whole subscription and Google Cloud the connected
project, and each resource keeps its own provider location. This coverage was tested with mocks. No live-provider
coverage has been verified. Discovery does not establish complete account inventory, cross-account paths, application traffic, or inferred service dependencies.

The schema reserves labels for plans, approvals, executions, automations, findings, memories and incidents. Only observed resources and their relationships are projected today; the other labels stay empty until a later projection supplies canonical events for them.

## Deployment and operations

Set `DORA_GRAPH_ROOT` to a private directory owned by the service user. For Compose set it to `/var/lib/dora/graphs` in `.env` and use the opt-in `dii` profile. The API mounts the volume read-only. The graph worker owns writes. Apply Alembic revisions through `0013` before enabling DII. The worker and API must share the same volume.

Relate is an embedded engine with a bounded working set. Each API traversal opens a new read-only snapshot. Observations older than 24 hours are marked stale. The projection worker uses an organization lock and the engine's writer lock. Traversal bounds include same-scope endpoints, depth, result count, and a cooperative time budget between queries. The worker deletes completed outbox references older than seven days in bounded batches at startup and hourly; pending and failed events are kept for retry. An event that fails six projection attempts is marked failed instead of retried forever, and `--reconcile ORG_ID` rebuilds the projection and completes the supported failures. If the worker is stopped for longer than the retention window, run reconciliation before relying on the graph. Native interruption and production-scale throughput have not been verified.

An operator can run the following inside the graph worker environment. Use the organization's canonical Dora ID.

```sh
python -m app.graph.worker --verify ORG_ID
python -m app.graph.worker --reconcile ORG_ID
```

Verification checks missing, extra, duplicate, and stale projected records; it covers the observations and relationships the worker actually builds. Reconciliation rebuilds from canonical rows within its bounded record limit. For a damaged store that cannot open, quiesce the graph worker and move the damaged directory aside, then run reconciliation. Protect backups using the same filesystem and access controls as the graph root. The operator-only `--purge-closed ORG_ID` command removes a closed organization's disposable store and projection bookkeeping. Canonical organization and audit records remain subject to Dora's retention policy. Deleting a cloud connection cascades its canonical observations; run `--reconcile ORG_ID` afterwards to remove the projected copy.

## Product workflow

Open **Infrastructure** in the Dora console, select an eligible account, run discovery, and open a resource. The dependency map shows upstream or downstream evidence and observation timestamps. A private note can be attached to an observed resource; it is stored in Dora's memory for that user and is never projected into the graph or sent to a provider. **Review details** on a saved OpenTofu plan shows observed impact where identity resolution succeeds. Plan impact is visible to the same organization members who can review the plan, and only for a workspace they can see. An unresolved, ambiguous, stale, or unavailable path cannot establish that a change is safe. Dora's existing approval mechanism still decides whether the exact saved plan can execute.

The agent exposes `search_infrastructure_graph`, `get_resource_dependencies`, `find_shared_dependencies`, and `analyze_change_impact`. They use the account and workspace active in the conversation. The automation engine supports the declared read-only `dii_observations` inspection target. Workspace snapshots carry bounded cached observations with timestamps. No offline graph data is treated as live cloud state.

## Lightweight tests

```sh
python -m pytest -q tests/test_dii_*.py tests/test_migrations.py tests/test_hosting.py
node --check app/static/dii.js
```

Use test-only SQLite, JWT and Fernet settings as in Dora's CI when exercising broader backend tests. When the native Relate wheel is installed, `tests/test_dii_relate.py` opens a real per-organization directory and exercises projection, traversal and verification; otherwise it is skipped. The lightweight gate does not require Docker or PostgreSQL. Validate PostgreSQL concurrency, browser interactions, and real provider access before a production rollout.
