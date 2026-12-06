# Dora Infrastructure Intelligence implementation audit

Baseline checkout: main at `f864fb46f67f4e42ce31dad8c5fb91956a91212e`. The worktree was clean and the remote main matched. The remote had no `feature/dii-relate` branch. Advertised pull request refs were checked. Their open status could not be determined from Git refs.

| Existing area | Extension point |
| --- | --- |
| FastAPI, auth and errors | Register DII routes in `app/main.py` and use the existing bearer auth, organization/workspace policies in `contexts.py`, and scoped account access. |
| Canonical storage | Use the existing SQLAlchemy metadata, PostgreSQL deployment and Alembic chain. Revision 0010 is the current head. Existing `Resource` rows carry organization, account, optional workspace and plan IDs but have no relationship evidence or stable provider identity constraint. |
| Discovery and credentials | Reuse `connections.py`, `cloudauth.py` and provider SDK helpers. Current inspectors are bounded summaries. AWS currently covers identity, S3, EC2, risky security group rules, RDS and backups. Azure covers subscription, groups, storage, VMs and risky NSG rules. GCP covers project identity, buckets, instances and risky firewall rules. These responses alone do not establish graph coverage. |
| Plans and execution | `tfservice.py` proposes plans. The OpenTofu worker already reads saved plan JSON in `terraform.py`, persists the human-readable diff, and records managed resources after apply. Use these seams for impact and resource evidence. Keep `approvals.py`, plan digests, queue and apply checks as the authorization path. |
| Workers and audit | The job worker leases jobs and the automation engine leases runs. Give projection its own lifecycle while integrating with the existing deployment. Use canonical audit events and sanitized status metadata. |
| AI, memory and offline mode | Route typed operations through `agent.py` and the Firebase AI Logic tool endpoint in `hybrid_api.py`. Extend curated memory and the existing encrypted snapshot in `snapshots.py`. The browser handles offline sync and Gemini Nano in `hybrid.js`. |
| Frontend and deployment | Extend the existing static console shell, navigation, locale files and hosting build. Compose currently separates the API, worker, migration job and PostgreSQL. Keep graph degradation independent of core startup. |

Projection must enforce authorized workspace and account scope at every hop, including intermediate resources in a returned path. Provider scans must distinguish partial coverage from verified deletion. The graph should project allowlisted fields without cloud credentials, raw provider responses, raw conversation transcripts or raw infrastructure state.

The local SQLite baseline passed all 310 non-browser tests with Python 3.11 using `timeout 100 .venv/bin/python -m pytest -x -q --ignore=tests/browser`. Browser tests and live infrastructure checks were excluded. No PostgreSQL, Docker or Relate checks ran.
