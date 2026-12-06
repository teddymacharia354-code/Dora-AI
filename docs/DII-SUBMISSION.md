# DII submission preparation

The [official Devpost rules](https://relate.devpost.com/rules) specify a December 11, 2026 deadline at 6 p.m. Pacific time. They require a public GitHub repository with the `relate` topic, meaningful use of Relate, setup instructions, and either a video of up to two minutes or a working demo link. The public source must disclose significant AI use and relevant reuse. The eligible project must have started on or after November 11, 2026. If entering the new DII work, identify Dora as pre-existing work and disclose any reused code. Confirm that the new work qualifies before submitting.

## Public repository package

Use only the files in `demo/dii-relate/` as the initial public repository contents. Exclude generated `demo-graph/` data and local virtual environments. Supply a license appropriate for the project's ownership, add the required topic, and execute both demo commands from a clean checkout before publication. Keep the private Dora repository and all real cloud topology out of the public entry.

## 90-second recording plan

- **0–15 seconds** — Ask what happens if the synthetic Orders database is deleted.
- **15–40 seconds** — Run the persisted graph query to show the direct service dependency and the two-hop Storefront impact.
- **40–55 seconds** — Compare the confirmed references with the inferred Fulfilment worker relationship. Explain the source of each.
- **55–75 seconds** — Show Dora's saved-plan review and the human approval gate using synthetic infrastructure. If no Dora instance is verified, use the standalone report and label the Dora view as an integration preview.
- **75–90 seconds** — Rerun with `--read-only` to demonstrate persistence and summarize the workflow.

Publication, video recording and the Devpost submission remain separate user decisions.
