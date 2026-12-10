# Rebuild the Dora application and public site

Base `feature/dii-relate` · Head `feature/complete-dora-ui-rebuild`

## Changes

- Rebuild the public site and authenticated shell with the approved cream Dora mascot and wordmark. The full lockup is byte-identical to `dora-cream.png`. Compact assets derive from the approved pixels.
- Add onboarding, workspace selection, invitation acceptance, verified identity linking, account recovery, and mobile sign-up validation.
- Add general-purpose engineering Projects alongside the existing Terraform/OpenTofu environments. Keep Files, Library, and Memories separate. Library articles support private drafts, revisions, and explicit publishing.
- Add recorded resource inventory, filters, sorting, pagination, resource details, and scoped chat handoff. The inventory identifies its record source and labels live configuration as unknown.
- Add a resource-first dependency tree with one-hop default traversal, bounded manual expansion, and source, classification, freshness, and evidence details. Keep structured evidence export.
- Keep infrastructure jobs and automation runs distinct in Operations. Failed read-only automation runs can be retried as new runs when the same definition version and account remain available.
- Add administrator permission inspection, team editing, and audited organisation ownership transfer to a verified active administrator. Account deletion cannot leave an active organisation without its owner.

## Data and safety

- Migrations 0014–0016 add engineering projects, the knowledge library, and password recovery and session revocation support. The follow-up changes require no additional migration.
- The Relate graph backend and migrations 0011–0013 are unchanged from the base branch. Production graph integration and advanced Impact Analysis remain deferred.
- Human approval remains mandatory for infrastructure changes. No worker enablement, infrastructure execution, or deployment is part of this branch.
- The SQLite test database is created in a fresh temporary directory before the application imports. The Chromium server also creates and migrates its own separate SQLite database.

## Automated verification

- All 339 backend tests passed using isolated SQLite. A concurrent run reached its five-minute limit after 145 passes. The standalone run completed in 188 seconds.
- Chromium and Playwright passed all 68 application shell, authentication, graph presentation, and hybrid AI tests. Provider and browser AI responses in these tests are simulated.
- JavaScript syntax checks passed for the changed console, automation, relationship, and inventory scripts. The frontend is served directly as static files.

## Remaining work and verification boundaries

- Custom role lifecycle and policy inheritance workflows, broader project associations, Library reviewer roles and restore, and some workspace lifecycle operations remain open.
- Recorded inventory is distinct from live provider inventory. Live account discovery, configuration verification, and cross-cloud relationship coverage require separate integration validation.
- The dependency tree does not yet provide a freeform graph canvas, graph image export, relationship history, or relationship-specific chat handoff.
- Automation retries cover eligible read-only runs. Live schedulers, notification delivery, provider APIs, Neo4j, and PostgreSQL have not been exercised in this environment.
