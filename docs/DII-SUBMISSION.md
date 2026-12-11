# Neo4j Relate submission brief

**Title** — Dora Infrastructure Intelligence

**Devpost description** — Dora helps cloud engineers see what could be affected by an infrastructure change before approving it. It turns authorized cloud observations into an embedded Neo4j Relate graph. Engineers can follow dependency paths, inspect the provider evidence behind an edge and review the potential impact of a change. The standalone judge package includes a persistent, entirely simulated graph and runs without an AWS account or AI key.

**What was built for the competition** — Provider observations and provenance, canonical graph records and a transactional outbox, idempotent Relate projection, per-organization storage, scoped graph queries, dependency and impact review, and graph tools in Dora’s existing chat. Dora was already a product when this work began. Sign-in, organizations and workspaces, cloud connections, planning and approval, OpenTofu execution, automations, snapshots, and the Firebase hybrid UI and chat were reused. Submit the new Relate integration as the entry and disclose reused earlier code. The first Relate commits date to December 6, 2026. The record establishes the scope and development dates. The submitter should confirm entry eligibility under the competition rules. [Official rules](https://relate.devpost.com/rules)

**Tools and AI disclosure** — Embedded `relate-db==1.4.0` directory storage and Cypher, Python and FastAPI, SQLAlchemy and PostgreSQL for canonical data, and Firebase Hosting and Firebase AI Logic for the existing web app and online Gemini chat. OpenAI Codex significantly assisted in writing and reviewing code, diagnosing issues, running tests, and preparing documentation and the demo package. Teddy Macharia is responsible for the submission. Include any other significant AI use or contributors known to the team.

## Source and deployment record

The active deployment feature branch is `feature/complete-dora-ui-rebuild`. Its implementation commit at submission preparation is `c57893b9896ee8af53ec40f4ddb9f51ff899714e`, also observed on the SSH remote. Its merge base with `feature/dii-relate` is `28d8986f4ccb29c46a9ade6853df640c0c434bda`.

| Date (2026) | Commit | Evidence of work |
| --- | --- | --- |
| Dec 6 | `53bca08`, `718b124`, `27c78b1` | Organization-local Relate, canonical evidence and outbox, retryable projection |
| Dec 6 | `b9a6c83`, `e6525d9`, `6ced340`, `43310a5` | Incremental DII query, tool, and UI work |
| Dec 10 | `6172b65` | Evidence and operations alongside organization safeguards |
| Dec 11 | `27faf79`, `43e4afa`, `c57893b` | Hosted Infrastructure Intelligence, localized navigation, final workspace isolation safeguards |

The hosted `/infrastructure` page returned HTTPS 200 and the API health probe returned 200. The Firebase public release identified itself as `43e4afade8ad-20261211154235`. The backend API, PostgreSQL and graph worker were running. Normal authenticated navigation, reload, mobile layout, and the no-connected-account state were exercised, including Gemini chat reporting that it had no authorized account context. A separate EC2-isolated AWS run confirmed 43 resources, 38 provider-confirmed edges, 81 projected events and zero reconciliation differences after restart. Five provider categories had incomplete or unavailable coverage. These isolated results are not public customer results. An ordinary hosted account connected to a real AWS environment has not been exercised through the entire graph workflow. SMTP delivery remains unverified and the Gmail app password and sending account were unavailable to the runtime when checked. Neither SMTP nor AWS is needed to run the judge package. [Hosted Infrastructure Intelligence](https://dora-ai-6ccc9.web.app/infrastructure)

## 100-second recording

Pre-open the hosted dashboard while signed in as an ordinary user. Use a recording profile, hide account identifiers, and keep the recording clear of login tokens, customer data, email addresses and provider secrets. Pre-open a terminal in the standalone package with its Python environment already installed. Increase the font size. Put **Simulated dataset · Local Relate store** on screen throughout the local section.

| Time | Show | Say |
| --- | --- | --- |
| 0–12s | Hosted Dora dashboard, then click **Infrastructure Intelligence** in normal navigation. | “A cloud console shows resources. Dora helps engineers see what depends on them and which downstream services a proposed change could affect.” |
| 12–27s | Hosted Infrastructure Intelligence and the real no-connected-account state. | “Dora scopes discovery to cloud accounts you’re authorized to use. This recording account has no connection, so I’ll use the judge fixture to demonstrate the graph without exposing anyone’s infrastructure.” |
| 27–45s | Switch to the local package. Run `.venv/bin/python demo.py --graph judge-graph --read-only --query inventory`. | “This is the supplied simulated inventory. The four resources are already persisted in a native Neo4j Relate directory.” |
| 45–61s | Run `.venv/bin/python demo.py --graph judge-graph --read-only --query dependencies --resource portal --direction upstream`. Point to `Storefront`, `Order service`, `Orders database`. | “The dependency query follows two edges upstream from Storefront. Each hop includes its evidence field, confidence and observation time.” |
| 61–87s | Run `.venv/bin/python demo.py --graph judge-graph --read-only --query impact --resource database`. Point to the confirmed Order service, the inferred Fulfilment worker and the two-hop Storefront path. | “Before a hypothetical database removal, Dora can tell us why Order service and Storefront could be affected. The worker’s link is inferred, so it carries a different confidence level. This is a read-only assessment. A real infrastructure change still requires human approval.” |
| 87–100s | Run the impact command again in a second process. Show the public submission repo URL after it exists. | “A new process reopens the same stored graph and returns the same evidence. Judges can clone this repo, run these commands, and rebuild the store from the fixture without keys.” |

A fully hosted alternative requires an owner-approved, verified recording account with data that can be shown publicly. Rehearse from an ordinary user first. If it passes, replace the local segment with a recent discovery timestamp and coverage, then resource inventory → dependencies → expand edge evidence → **Assess change impact** → **Ask Dora** → submit the prepared prompt → verify that the answer cites actual graph evidence → refresh. An optional Gemini clip must show a real model response. The verified no-account response demonstrates the boundary, while a graph-grounded hosted Gemini claim requires the rehearsal above. If the run cannot be completed, use the two-part recording and present the no-key Relate package as the reproducible entry.

## Publication and submission

1. Review the standalone package and license. Publish its contents as the public hackathon repository, with `README.md`, the source and `judge-graph/` at its root. Keep private Dora source history and all live data out of that repository. The current project repository and `/topics` API return HTTP 404 anonymously, while the feature branch is accessible over authenticated SSH. Public access and the topic are currently unverified.
2. On the public GitHub repository page, click the gear next to **About**, add `relate` under **Topics**, optionally add `relate-neo4j-hackathon`, and click **Save changes**. Verify the repository and topics while signed out. Keep the repository public and tagged through judging and the winner announcement. [Devpost submission checklist](https://relate.devpost.com/)
3. Record and upload the video with no login or payment required to watch. Test the link in a signed-out browser. Keep the run under two minutes and identify simulated data on screen. Submit the public repository, video, description, scope of reused work and AI/tool disclosure on Devpost by **December 11, 2026, 6:00 p.m. PST (December 12 at 02:00 UTC)**. [Official rules](https://relate.devpost.com/rules)
