# Dora

**Dora is an AI-powered cloud infrastructure engineering platform.** It helps people turn ideas into infrastructure, understand what is running in their cloud environments, and manage infrastructure changes through controlled, reviewable workflows.

<p align="center">
  <a href="https://dora-ai-6ccc9.web.app"><strong>Visit the live Dora website →</strong></a>
</p>

**Website:** https://dora-ai-6ccc9.web.app  
**Repository:** https://github.com/teddymacharia354-code/Dora-AI  
**Built by:** Teddy Macharia · Nyahururu, Kenya  
**License:** Apache 2.0

## What Dora does

A user can describe an infrastructure goal in ordinary language—for example, *“I want to create a static website for my business.”* Dora helps translate that goal into infrastructure work, inspect existing cloud environments, prepare plans, and guide the user through the relevant operations.

Dora is designed for both people who are new to cloud engineering and experienced infrastructure teams. Its broader product direction is multicloud, with AWS, Azure, and Google Cloud integrations. AWS is currently the most mature and extensively validated provider path; Azure and Google Cloud integrations have not received the same level of real-cloud validation.

## Quick Test for Judges

Live Dora application: https://dora-ai-6ccc9.web.app

1. Open Dora and sign in using an account i control
2. Email -test@test.com
3. password - Test1234!!
 or create your own account,verify email .
5. Once inside the dashboard, look above Dora for the cloud connection status. It may show Not connected.
6. Select the connection option and follow the prompts to connect an AWS account.or press test and apply.
7. Use an isolated AWS sandbox account with limited IAM permissions for testing.
8. Run the connection test and apply the connection.
9. Explore Dora's cloud discovery, infrastructure intelligence, dependency relationships, impact analysis, AI assistance, and other available functionality.
10. About the “Reconnecting” message: Don't worry—this is part of Dora's connectivity detection. It checks whether you're offline and, when necessary, routes you into offline mode, where Gemini Nano handles AI interactions locally.

Note: Gemini Nano offline mode requires Chrome 139 or later.


## Core product capabilities include:

- Natural-language interaction for cloud infrastructure tasks.
- Cloud account connection, resource inspection, and infrastructure discovery.
- Infrastructure planning and controlled operations.
- Human review and explicit approval before important infrastructure changes are carried out.
- Persistent cloud conversations, workspaces, files, memory, and project context.
- Automation workflows with permission boundaries and approval checks.
- Infrastructure Intelligence, powered by Neo4j Relate, for understanding resource relationships and assessing potential change impact.

## Relate — Infrastructure Intelligence

Relate is Dora's graph-powered infrastructure intelligence capability. It connects cloud inventory with relationship evidence so that Dora can do more than list resources: it can help explain how resources are connected, inspect the evidence behind those connections, and explore what may be affected by a change.

The implementation embeds **Neo4j Relate** in Dora's backend as the graph storage and query layer. It is integrated with Dora's existing organizations, workspaces, cloud accounts, permissions, API, and user interface.

### Why Relate is part of Dora

Cloud consoles expose resources and configuration, but understanding the relationships between those resources can require engineers to piece together information from multiple services. A resource change can have consequences beyond the resource being edited.

Dora's Infrastructure Intelligence builds an evidence-backed view of the infrastructure relationships it can observe. This gives users a way to explore dependencies, inspect why a relationship is present, and assess bounded downstream impact before proceeding with a change.

### What is implemented

**1. Cloud discovery and bounded observations**

Dora collects supported resource observations from connected cloud accounts and regions. Discovery is bounded by the provider adapter's supported resource types and permissions. The resulting observations become the source material for canonical inventory records and graph projection.

**2. Canonical resource records and relationship evidence**

Observed resources are represented in Dora's canonical data model rather than being stored only as graph-specific objects. Relationship records retain evidence such as:

- Source and target resource identity.
- Relationship type.
- Provider and observation provenance.
- The provider field or reference that supports the relationship.
- Discovery method.
- Confidence classification.
- Observation time and version.

This allows Dora to distinguish a provider-supported relationship from an inferred or illustrative relationship instead of presenting every graph edge as equally certain.

**3. PostgreSQL-backed transactional outbox**

PostgreSQL remains the canonical store for inventory, relationship evidence, and projection events. Changes are written through a transactional outbox so graph projection can be retried without losing the source event.

**4. Retryable graph projection into Relate**

A dedicated worker projects canonical records and relationship events into Neo4j Relate using stable resource keys. Events are acknowledged after the graph commit. This supports retry and reconciliation workflows and allows the graph to be rebuilt from canonical data.

**5. Tenant-local graph storage**

Relate graph storage is separated by organization. The current deployment uses a private graph directory per organization under `DORA_GRAPH_ROOT`. The worker owns graph writes, while the API opens read-only graph snapshots for queries.

**6. Scoped graph queries and access checks**

Dependency and impact queries are bounded rather than unrestricted graph traversals. Before returning results, Dora rechecks the relevant organization, account, workspace, and provider access boundaries against canonical records. Graph data does not replace Dora's authorization model.

**7. Dependency exploration**

The Infrastructure Intelligence interface lets a user select a cloud account, discover supported resources, search and select resources, and explore upstream or downstream relationships. Users can inspect relationship evidence instead of seeing an unexplained connection.

**8. Change impact analysis**

Dora can run bounded downstream graph queries to explore paths that may be affected by a selected resource change. Results include the paths and evidence available to the system. Impact results are an aid to engineering review, not a guarantee that every possible dependency has been discovered.

**9. Ask Dora with graph context**

Infrastructure Intelligence can hand graph context into Dora's normal AI conversation workflow. This gives the assistant relevant resource and relationship context for infrastructure questions while keeping the graph query and access boundaries in the backend.

**10. Coverage, freshness, and reconciliation**

Discovery coverage and observation freshness matter: a graph is only as complete as the observations and relationships collected. Dora surfaces coverage and discovery status, and the projection worker supports reconciliation so graph state can be compared with canonical source data and repaired.

### Graph model and relationship semantics

The graph model includes entities representing:

- Organizations
- Workspaces
- Cloud accounts
- Cloud resources
- Infrastructure plans
- Approvals
- Executions
- Automations
- Automation runs

The implementation uses typed, directed relationships. Provider adapters currently emit `ATTACHED_TO` for allowlisted provider references, including supported subnet and security-group attachments and cloud-resource parent groupings.

The schema also reserves relationship types such as `DEPENDS_ON`, `CONTAINS`, `ROUTES_TO`, `READS_FROM`, `WRITES_TO`, and `AFFECTS` for their respective semantics. These should not be confused with provider-confirmed relationships where the adapter does not yet collect that evidence.

### Relate architecture

```mermaid
flowchart TD
    A[Connected cloud accounts] --> B[Provider discovery]
    B --> C[Canonical observations and relationship evidence]
    C --> D[(PostgreSQL)]
    D --> E[Transactional outbox]
    E --> F[Retryable graph projection worker]
    F --> G[(Neo4j Relate)]
    G --> H[Scoped dependency and impact queries]
    H --> I[Infrastructure Intelligence UI]
    H --> J[Graph context for Ask Dora]
    D --> K[Authorization and canonical access checks]
    K --> H
```

PostgreSQL remains the canonical source of truth. Relate provides graph storage and bounded traversal; it does not become a replacement for Dora's relational records or access-control checks.

### Running the Relate demonstration

The repository includes a standalone demonstration package with a persistent Relate graph seeded from a **simulated four-resource fixture**. It can be run without cloud credentials or a database server. Its example application dependency paths are illustrative fixture data, not claims that those application-level dependencies were discovered from a customer's cloud account.

Requirements: Python 3.11.

```sh
cd demo/dii-relate
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py --graph judge-graph --read-only --query inventory
.venv/bin/python demo.py --graph judge-graph --read-only --query dependencies --resource portal --direction upstream
.venv/bin/python demo.py --graph judge-graph --read-only --query impact --resource database
.venv/bin/python demo.py --graph demo-graph
.venv/bin/python -m unittest discover -v
```

The fixture labels its simulated results and includes evidence fields, confidence, method, and example timestamps. See the [standalone Relate demo guide](demo/dii-relate/README.md).

### Current verification and limitations

The hosted Dora application and graph worker are deployed, and the Infrastructure Intelligence interface and ordinary-user navigation have been verified. Independent AWS discovery and Relate projection have also been exercised in an isolated rehearsal environment.

The repository's verification notes distinguish that isolated rehearsal from a hosted customer's live cloud data. End-to-end discovery against a hosted customer's connected cloud account has not been established by the verification documented here. The standalone demo uses simulated fixture data. Provider relationship coverage is limited to the supported references described above; it should not be interpreted as complete application-level dependency discovery.

The graph worker, discovery coverage, provider permissions, and available compute capacity affect which workflows can be run in a given deployment. See the [Infrastructure Intelligence engineering and operations guide](docs/INFRASTRUCTURE-INTELLIGENCE.md) for implementation details, setup, recovery, and current operational notes.

## Other Dora capabilities

Relate is integrated into a broader infrastructure engineering product. Other areas of Dora include:

- **Cloud accounts and contexts:** personal and organization contexts, workspaces, provider connections, and role-based access.
- **Infrastructure planning and approvals:** plans are associated with the relevant cloud account and context; important changes require explicit approval.
- **Cloud conversations:** persistent conversations and context for infrastructure work.
- **Automation:** scheduled and recurring workflows with permission scopes; infrastructure-changing actions follow Dora's approval controls.
- **Files and project context:** files and supporting project information can be used as part of infrastructure workflows.
- **Hybrid AI experience:** Dora has an existing Firebase AI Logic integration for online Gemini chat and supported offline Gemini Nano experiences. Offline requests can be saved as drafts and reconciled when connectivity returns. This is an existing Dora capability, separate from the Neo4j Relate graph implementation.

See the relevant documentation for the detailed status and configuration of each subsystem.

## Technology

The repository includes technologies such as:

- **Backend:** Python, FastAPI, PostgreSQL
- **Graph intelligence:** Neo4j Relate, Cypher
- **Infrastructure workflows:** OpenTofu
- **Runtime:** Docker and Docker Compose
- **Cloud integrations:** AWS, with Azure and Google Cloud integration code at differing levels of validation
- **Frontend and hosting:** JavaScript, Firebase Hosting
- **AI:** Firebase AI Logic and Gemini for the hybrid web-chat experience

## Run Dora locally

The full Dora application requires Docker and the configuration described in `.env.example`.

```sh
cp .env.example .env
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_urlsafe(48))"
python3 -c "from cryptography.fernet import Fernet; print('FERNET_KEY=' + Fernet.generate_key().decode())"
docker compose up --build
```

Open http://localhost:8000.

Run the backend tests with:

```sh
docker compose run --rm api pytest -q
```

For the full product setup, migrations, graph worker configuration, and Relate operations, follow the [Infrastructure Intelligence guide](docs/INFRASTRUCTURE-INTELLIGENCE.md). For Firebase AI Logic configuration, see the [Firebase AI Logic setup documentation](https://firebase.google.com/docs/ai-logic/get-started) and the repository's deployment and environment documentation.

## Documentation

- [Infrastructure Intelligence: Relate architecture, setup, operations, and recovery](docs/INFRASTRUCTURE-INTELLIGENCE.md)
- [Standalone Relate demonstration](demo/dii-relate/README.md)
- [Automation architecture and safety](docs/AUTOMATION.md)
- [Authentication](docs/AUTHENTICATION.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Environment variable reference](.env.example)
- [Testing guide](TESTING.md)

## Project and AI-assisted development

Dora is an ongoing product, and the Neo4j Relate integration is one of its infrastructure-intelligence capabilities. The existing Dora platform predates the Relate implementation. OpenAI Codex was used extensively as a development assistant for implementation, code review, troubleshooting, testing, and documentation.

The implementation and verification notes in this repository describe what is implemented and tested, and identify areas that remain limited or require further real-cloud validation.

---

Built by Teddy Macharia in Kenya.  
Licensed under the Apache License 2.0.
