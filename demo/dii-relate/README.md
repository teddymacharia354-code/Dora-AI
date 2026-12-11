# Dora Infrastructure Intelligence with Neo4j Relate

Dora is an AI-assisted cloud infrastructure engineering platform. Cloud consoles show individual resources, but engineers still have to connect those records to discover why a dependency exists and what changing it might affect. Dora Infrastructure Intelligence (DII) collects cloud observations, projects their relationships into Neo4j Relate, and uses bounded graph queries to bring dependency evidence into change review.

This standalone judge package contains the working Relate query example, a reproducible simulated dataset, and a persisted native Relate store. Every resource, identifier, reference and timestamp in the package is simulated. `confirmed` means a relationship is explicit in the fixture. `inferred` means the fixture supplies weaker evidence. The example never contacts a cloud, calls an AI model, or executes a proposed change.

## Run the included graph

Use Python 3.11 and install the pinned `relate-db` wheel. No credentials, cloud account, database server, or AI keys are required.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python demo.py --graph judge-graph --read-only --query inventory
.venv/bin/python demo.py --graph judge-graph --read-only --query dependencies --resource portal --direction upstream
.venv/bin/python demo.py --graph judge-graph --read-only --query impact --resource database
```

`judge-graph/` is a native Relate directory store. Keep the directory intact, including dotfiles and its WAL directory, when copying or publishing it. `demo.py` opens the supplied store with `relate.connect(..., read_only=True)` and sends parameterized Cypher to the embedded engine. A `DEPENDS_ON` arrow points from the consumer to its dependency. Upstream follows arrows and downstream finds consumers. Impact is a bounded downstream query with evidence for every hop. It describes a hypothetical change and requires human approval.

Expected results for a hypothetical Orders database deletion

| Potentially affected resource | Path to the database | Evidence in the fixture |
| --- | --- | --- |
| Order service | One hop | Confirmed configuration reference in `service.database_reference` |
| Fulfilment worker | One hop | Inferred association from `worker.workload_name` |
| Storefront | Two hops through Order service | Confirmed configuration references in `storefront.upstream_service` and `service.database_reference` |

## Rebuild and verify

`dataset.json` is the entire input. Seeding writes a `DemoDataset` marker, four `SimulatedResource` nodes and three `DEPENDS_ON` edges with confidence, method, field and an example observation timestamp. The marker identifies the fixture and the CLI refuses to seed an unrelated graph. Both seeded and supplied stores answer the same read-only queries.

```sh
.venv/bin/python demo.py --graph demo-graph --query impact --resource database
.venv/bin/python demo.py --graph demo-graph --read-only --query impact --resource database
.venv/bin/python -m unittest discover -v
```

## Competition scope and hosted Dora

Dora was an existing product before this integration. It already had accounts and workspace permissions, cloud connections, AI chat, snapshots, automations, and OpenTofu plan and approval flows. The Relate competition work began on December 6, 2026. It added provider observation and relationship evidence collection, a transactional outbox, a retryable projection worker, per-organization persistent Relate stores, scoped dependency and impact queries, and evidence panels and graph tools inside Dora. This package exercises the same embedded Relate dependency with an independent, inspectable fixture. Hosted discovery projects provider observations and emits `ATTACHED_TO` relationships from allowlisted metadata. The demo models application dependencies with `DEPENDS_ON`.

The hosted application uses Firebase AI Logic with Gemini. Its default online models are `gemini-3.5-flash-lite` and `gemini-3.8-flash`. A full Dora installation uses your own Firebase project with AI Logic enabled and your Firebase web app configuration in the local server environment (`FIREBASE_API_KEY`, `FIREBASE_PROJECT_ID`, `FIREBASE_APP_ID`, `FIREBASE_AUTH_DOMAIN`). The standalone submission needs no such configuration. Live inventory in the hosted application requires a verified cloud account that you own or are authorized to use in the active Dora organization. [Hosted Infrastructure Intelligence](https://dora-ai-6ccc9.web.app/infrastructure)

OpenAI Codex significantly assisted with implementation, code review, troubleshooting, testing, and submission documentation. Teddy Macharia is the maintainer. This package is distributed under [Apache 2.0](LICENSE).
