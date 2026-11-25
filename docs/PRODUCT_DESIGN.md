# Dora operator v1: product design

Positioning: **Dora is the safe AI cloud operator.** It sees the estate, explains risk and waste with evidence,
proposes reviewable changes and executes them only after people with the right authority approve the exact plan.
It is not "an AI that replaces cloud engineers". Research behind these choices: `docs/research/01-market-and-technical-research.md`.

Status labels used across the docs:

- **Implemented and tested**: code plus automated tests in `tests/`.
- **Implemented, needs real-cloud validation**: code exists and is unit-tested with fakes; never run against a real
  provider by us.
- **Designed, not implemented**: described here or in `ROADMAP.md`, no code.
- **Out of scope for v1**: deliberately not built.

## Personas

| Persona | Context | What they need from Dora | What would make them leave |
|---|---|---|---|
| Solo founder / first infra hire (primary) | 1-3 cloud accounts, no platform team, ships weekly | "What do I have, what is risky, what is wasting money, fix it safely" | One unapproved change, invented numbers |
| Platform / DevOps lead at a 20-200 person company (primary) | Several accounts, prod and non-prod, on-call rotation | Two-person rule for prod, audit evidence, alert triage that does not act on its own | Self-approval in prod, no audit export |
| Approver (engineering manager, senior engineer) | Reviews changes, rarely writes them | A one-screen answer to "what changes, where, how bad if wrong, how do we undo it" | Having to read raw Terraform to know the blast radius |
| Security / compliance reviewer | Quarterly evidence, SOC 2 / ISO 27001 prep | Tamper-evident audit log, exportable, who approved what | Mutable logs, shared admin accounts |
| Finance partner (secondary) | Monthly cost review | Billed facts separated from estimates, allocation by owner/team | Savings claims without a basis |

## Jobs to be done

1. When I connect an account, show me what exists, how fresh that view is and what Dora cannot see.
2. When something is exposed, tell me with evidence and give me a fix I can review before it runs.
3. When spend moves, tell me which numbers are billed facts and which are estimates, and never invent savings.
4. When an alert fires, collect context and likely causes, but let a person decide and act.
5. When a change touches production, make sure two people saw the same exact plan, and prove it later.

## Primary flows (all implemented and tested at API level)

1. **First value without risk**: connect account (existing flow) → Operations → Estate → "Run discovery
   (read-only)" → findings appear in Security. Or, on a non-production install with `DORA_DEMO_DATA=true`, "Load
   demo data" shows the whole console on a fixture account that can never be executed against.
2. **Finding to fix**: Security → finding with evidence → "Propose a fix (needs approval)" → plan card with the
   safety panel → approval under the environment policy → worker executes and verifies → finding resolves on the next
   discovery.
3. **Production change**: plan proposed in chat → plan card shows `prod`, 2 approvals needed, requester cannot
   approve, typed `APPROVE <id>` → first approver signs (nothing runs, "1 more needed") → second approver signs →
   job queued.
4. **Incident**: alert webhook (scoped token) → incident with correlated recent changes and hypotheses → acknowledge,
   notes, assign → a person resolves it → postmortem draft.
5. **Evidence**: Audit log → Verify integrity → Export JSON Lines → auditor re-verifies offline.

## Information architecture

New top-level item **Operations** (shield icon), with tabs: Overview, Estate, Security, Cost, Incidents, Approval
policy, Audit log, API tokens. Plan review lives at `#/ops/plan/<id>` and inside chat plan cards. Existing Chat,
Projects, Library, Memories, Explore and Settings are unchanged.

## Screens and states

Screenshots (fixture data only) are in `docs/screenshots/`.

| Screen | Content | Empty / error / degraded states |
|---|---|---|
| Overview (`ops_overview.png`) | Counts (resources, open findings by severity, plans awaiting approval, active incidents), accounts with environment tier and inventory freshness, billed cost with "fact" label | No accounts: guidance to connect or load demo data. Server without migration 0008: "Operations is not set up on this server yet", rest of the app keeps working |
| Estate | Coverage limits, per-account freshness (fresh / partial / stale / never) with failed targets, filterable resource table with confidence, drift vs Dora's records | No inventory: "run discovery"; partial discovery lists failed targets |
| Security (`ops_security.png`) | Findings sorted by severity, rule id, evidence (expandable), limits of the evidence, recommended fix, propose-fix and suppress (admin, reason + expiry required) | No findings: says it may mean no inventory yet |
| Cost (`ops_cost.png`) | Billed cost (fact), forecast (estimate + method + assumptions), anomalies (estimate + confidence), possible waste (recommendation; "saving unknown" without billed data), CSV import for admins | No billing data: says so; forecast needs 7 days |
| Incidents (`ops_incidents.png`) | Severity, status, alert count, hypotheses with confidence, timeline, suggested checks, status transitions, notes, assign, postmortem draft | No incidents: shows webhook paths and required scope |
| Approval policy (`ops_policy.png`) | Plain-language rules, environments with tier, approvals, freeze toggle, account mapping | No environments: explains legacy rules still apply |
| Plan review (`plan_review_prod_destructive.png`) | Destructive banner, risk level and factors, environment, provider/account/region, change counts, blast radius (or "Unknown" with reason), rollback (reversible? never automatic), approvals x of y, digest verified, "Nothing runs until..." | Cannot approve: states why (role, freeze, requester, already signed) |
| Audit log | Verify integrity, export, recent entries | Non-admin: "Admins only" |
| API tokens | Create (name, scopes, TTL ≤ 365 days), shown once, revoke with confirmation | |

## Safety in the UI (requirement A)

- The plan card never shows an Approve button the server would refuse: `you_can_approve` comes from the same policy
  code the server enforces; otherwise it states why.
- Destructive plans get a red banner and a red "Approve destructive change" button.
- After a partial approval the toast says how many approvals remain and that nothing has run.
- The phrase "Nothing runs until the approval policy above is satisfied" is always shown on the review panel.
- Demo data shows a banner on every operator page and never offers execution.

## Accessibility

Implemented: semantic buttons for tabs with `aria-current`, `role="alert"` for the destructive banner,
`role="note"` for the demo banner, labelled inputs (confirmation phrase, token TTL), colour is never the only signal
(every coloured tag also carries text: "critical", "prod", "Not fully reversible"), focus-visible outlines on tabs,
existing light/dark themes. **Not done**: a full screen-reader audit, keyboard-only walkthrough of every page and
translation of operator page body text (navigation labels are translated into all 7 locales; page bodies are
English in v1, listed in `KNOWN_LIMITATIONS.md`).
