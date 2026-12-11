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

AWS discovery reads one region per run. Azure discovery covers the connected subscription and Google Cloud the connected project. Resources retain their provider location.

AWS discovery was exercised against a real account in an isolated environment. One run returned 43 resources and 38 provider-confirmed relationships, projected 81 events, and returned zero reconciliation differences after reopening the worker. Five categories returned incomplete or unavailable coverage in that run. The isolated data stays private. Azure and Google Cloud coverage was tested with fixtures. Discovery does not establish complete account inventory, cross-account paths, application traffic, or inferred service dependencies.

Only observed resources and relationships are projected. The schema also reserves labels for plans, approvals, executions, automations, findings, memories and incidents.

## Deployment and operations

Set `DORA_GRAPH_ROOT` to a private directory owned by the service user. Dora uses `relate-db==1.4.0` in embedded directory mode and stores one graph in each `$DORA_GRAPH_ROOT/<organization_id>/` directory. The EC2 host mounts `/var/lib/dora-relate/graphs` at `/var/lib/dora/graphs` in the API and worker. The API mounts it read-only and the worker owns writes. A fresh full-product installation runs `alembic upgrade head` (revision `0016` for this checkout). For the deployed profile see [EC2 operations](../infra/relate-ec2/README.md).

Relate is an embedded engine with a bounded working set. Each API traversal opens a new read-only snapshot. Observations older than 24 hours are marked stale. The projection worker uses an organization lock and the engine's writer lock. Traversal bounds include same-scope endpoints, depth, result count, and a cooperative time budget between queries. The worker deletes completed outbox references older than seven days in bounded batches at startup and hourly; pending and failed events are kept for retry. An event that fails six projection attempts is marked failed instead of retried forever, and `--reconcile ORG_ID` rebuilds the projection and completes the supported failures. If the worker is stopped for longer than the retention window, run reconciliation before relying on the graph. Native interruption and production-scale throughput have not been verified.

An operator can run the following inside the graph worker environment. Use the organization's canonical Dora ID.

```sh
python -m app.graph.worker --verify ORG_ID
python -m app.graph.worker --reconcile ORG_ID
```

Verification checks missing, extra, duplicate, and stale projected records; it covers the observations and relationships the worker actually builds. Reconciliation rebuilds from canonical rows within its bounded record limit. For a damaged store that cannot open, quiesce the graph worker and move the damaged directory aside, then run reconciliation. Protect backups using the same filesystem and access controls as the graph root. The operator-only `--purge-closed ORG_ID` command removes a closed organization's disposable store and projection bookkeeping. Canonical organization and audit records remain subject to Dora's retention policy. Deleting a cloud connection cascades its canonical observations; run `--reconcile ORG_ID` afterwards to remove the projected copy.

## Product workflow

Open **Infrastructure Intelligence** (`/infrastructure`), select a verified cloud account in the active workspace or organization, pick the discovery region and select **Discover**. Once projection catches up, open a resource. Switch the dependency map between **Upstream** (dependencies) and **Downstream** (dependents) and expand an edge to see evidence and observation timestamps. **Assess change impact** finds downstream paths for the selected resource. **Review details** on a saved OpenTofu plan can show observed impact where identity resolution succeeds. Unresolved paths, ambiguous identities, stale data and unavailable coverage leave impact unknown. Dora’s existing approval mechanism governs execution of the exact saved plan. [Hosted route](https://dora-ai-6ccc9.web.app/infrastructure)

A private resource note is stored in Dora’s memory for its author. It stays outside the graph and provider requests. Saved-plan impact follows the same organization and workspace visibility rules as plan review.

The agent exposes `search_infrastructure_graph`, `get_resource_dependencies`, `find_shared_dependencies`, and `analyze_change_impact`. They use the account and workspace active in the conversation. The automation engine supports the declared read-only `dii_observations` inspection target. Workspace snapshots carry bounded cached observations with timestamps. No offline graph data is treated as live cloud state.

### Authenticated API for a full installation

Use the existing Dora bearer token for the active organization. Supply `workspace_id` when working inside a workspace. Obtain the opaque resource `key` from inventory and use it for queries. Discovery needs the `use_cloud` permission and the verified provider connection. The UI uses the same scoped APIs.

| Operation | Method and path |
| --- | --- |
| Start AWS discovery | `POST /api/dii/accounts/{account_id}/discover?region={region}&workspace_id={workspace_id}` |
| Check discovery and projection | `GET /api/dii/accounts/{account_id}/overview` |
| Get a page of resources | `GET /api/dii/accounts/{account_id}/resources?limit=25` |
| Query downstream paths | `GET /api/dii/accounts/{account_id}/resources/{key}/dependencies?direction=downstream&depth=2` |
| Assess the resource’s potential impact | `GET /api/dii/accounts/{account_id}/resources/{key}/impact` |
| Review the impact of a saved plan | `GET /api/dii/plans/{plan_id}/impact` |

## Isolated full-product setup

Run from the full Dora checkout with Python 3.11. The standalone judge package has its own commands and does not need Dora to be running. The commands below use a fresh local SQLite database and a private graph directory. Keep the server on loopback. Use a cloud account you own or have explicit permission to inspect and only grant read permissions for this review.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
install -d -m 0700 .dora
review_dir=$(mktemp -d "$PWD/.dora/relate-review.XXXXXX")
(
  umask 077
  export REVIEW_DIR="$review_dir"
  .venv/bin/python - > "$review_dir/review.env" <<'PYCONFIG'
import os
import secrets
import shlex
from cryptography.fernet import Fernet

root = os.environ["REVIEW_DIR"]
config = {
    "DATABASE_URL": f"sqlite:///{root}/dora.db",
    "DORA_GRAPH_ROOT": f"{root}/graphs",
    "JWT_SECRET": secrets.token_urlsafe(48),
    "FERNET_KEY": Fernet.generate_key().decode(),
    "PUBLIC_URL": "http://127.0.0.1:8000",
    "FRONTEND_URL": "http://127.0.0.1:8000",
    "DORA_PRODUCTION": "false",
    "DORA_DEV_EMAIL_LINKS": "true",
    "DORA_INFRA_EXECUTION_PAUSED": "true",
}
for name, value in config.items():
    print(f"export {name}={shlex.quote(value)}")
PYCONFIG
)
. "$review_dir/review.env"
.venv/bin/alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal at the repository root, source the `review.env` in the same `.dora/relate-review.*` directory and run `.venv/bin/python -m app.graph.worker`. Register locally and use the development verification link in the registration response (`verification.dev_link`). The development link setting is for this loopback setup only. For AI chat, add your Firebase web app configuration to `review.env` before starting the API. [AI settings](../README.md#ai-configuration-for-judges)

## Lightweight tests

```sh
python -m pytest -q tests/test_dii_*.py tests/test_migrations.py tests/test_hosting.py
node --check app/static/dii.js
```

Use test-only SQLite, JWT and Fernet settings as in Dora's CI when exercising broader backend tests. When the native Relate wheel is installed, `tests/test_dii_relate.py` opens a real per-organization directory and exercises projection, traversal and verification; otherwise it is skipped. The lightweight gate does not require Docker or PostgreSQL. Validate PostgreSQL concurrency, browser interactions, and real provider access before a production rollout.
