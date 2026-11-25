# Agent architecture and tools

## Where the model runs

Unchanged from `main`: the model runs in the browser (Firebase AI Logic). The server never calls a model and never
holds a model key. The browser sends tool calls to `/api/hybrid/*`; the server runs them with the signed-in user's
permissions and returns results. The per-turn tool-call cap from `app/hybrid_api.py` still applies.

## Tool inventory

Existing tools (inspect accounts, draft plans, etc.) are unchanged. New operator tools (`app/operator_tools.py`,
registered in `app/agent.py`):

| Tool | Effect | Notes |
|---|---|---|
| `inventory_search` | Read | Filters by provider/type/text; returns freshness and confidence per row, and coverage limits |
| `list_findings` | Read | Open findings with evidence and limits |
| `cost_overview` | Read | Every number labelled `fact` or `estimate`; returns "no billing data" instead of guessing |
| `incident_context` | Read | Incident, correlated changes, hypotheses with confidence, suggested checks |
| `review_plan` | Read | The same safety review the plan card shows (risk, blast radius, rollback, approvals needed) |
| `propose_remediation` | Creates a **PROPOSED** plan only | Only for findings with an allowlisted remediation action; result tells the model to stop and wait for a human |

There is **no** tool to approve, execute, suppress a finding, change policy, resolve an incident, mint tokens or
import costs. Those are human HTTP endpoints with role checks. This is the main control against
[excessive agency (OWASP LLM06)](https://owasp.github.io/www-project-top-10-for-large-language-model-applications/2_0_vulns/LLM06_ExcessiveAgency).

## Guardrails (implemented and tested)

1. **No self-authorization**: approval requires a human JWT session; API tokens are rejected by approve endpoints
   (`tests/test_operator_api.py`).
2. **Digest binding**: a plan's hash covers provider, account, region, files and the saved plan; any edit after
   approval invalidates signatures.
3. **Environment policy in code**: prod requires ≥ 2 distinct approvers and forbids self-approval even if the
   `environments` row is edited to say otherwise (`policy.effective`).
4. **Data is data**: tool outputs (resource names, tags, alert payloads) are returned as JSON fields; the system
   prompt tells the model to treat them as untrusted content. Alert payloads are size-capped and never executed.
   This reduces but does not eliminate prompt injection; the real control is that injected instructions cannot
   reach approval or execution.
5. **Honest outputs**: tools return `unknown`, `stale`, `partial` or "no billing data" rather than inventing values.

## Evaluation

See `TESTING_AND_EVALUATION.md`. The tool layer is tested deterministically. Live-model behaviour (does the model
call `review_plan` before suggesting approval, does it resist injected instructions in tags) is **designed, not
automated**: a scripted evaluation set is listed there and must be run against the chosen model before rollout.
