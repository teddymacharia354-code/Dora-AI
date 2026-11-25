# Approval and rollback

## Plan lifecycle

`proposed` → (approvals collected) → `approved`/job `queued` → `running` → `succeeded` | `failed` | `partial`
| `cancelled`. Expired plans (24 h, unchanged from `main`) cannot be approved.

## Environment policy (`app/policy.py`)

| Tier | Approvals | Self-approval | Typed `APPROVE <id>` | Channels | Who can approve |
|---|---|---|---|---|---|
| unclassified (no environment mapped) | 1 | yes (legacy behaviour) | only for high-impact plans (legacy) | web + chat | admin |
| dev | configurable, default 1 | allowed by default | high-impact only | web + chat | admin, approver |
| staging | configurable, default 1 | allowed by default | high-impact only | web + chat | admin, approver |
| prod | at least 2 (code floor) | never (code floor) | always | web only | admin, approver |

`change_freeze` on any environment blocks approval with HTTP 423 and a clear message.

Each approval is a row in `plan_approvals` bound to the plan digest. When the count of distinct valid signatures for
the current digest reaches the requirement, the plan is queued atomically. A partial approval returns
`{"job_id": null, "approval": {"have": 1, "need": 2}}` and the UI says that nothing has run yet.

All of the above: **implemented and tested** (`tests/test_operator_policy.py`, `tests/test_operator_api.py`).

## What the approver sees (`app/risk.py`)

Risk level (low/medium/high/critical) with the factors that produced it (environment, destructive actions, replaced
resources, IAM/network/data changes, count of resources, unknown dependencies). Blast radius lists only
relationships Dora observed in inventory; if Dora has no relationship data it says **Unknown** with the reason,
never "none".

## Rollback

Dora never rolls back automatically in v1. The review shows one of:

- **Reversible action with documented guidance** (`ROLLBACK` map in `app/actions.py`, e.g. `s3_block_public_access`:
  "re-apply the previous Block Public Access settings recorded in the job result, through a new approved plan").
  There is no dedicated inverse action in v1; the reversal is a new plan that needs its own approval. Every entry has
  `safe_auto_rollback: false`. `ec2_terminate_instance` is marked not reversible.
- **OpenTofu plan**: rollback is "revert the configuration and plan again"; destroyed or replaced resources may
  lose data and are flagged "not fully reversible".
- **Unknown**: said plainly.

On a failed or partial job, the executor writes `job.rollback_required` to the audit log with the guidance, so a
human decides. Interrupted OpenTofu applies are never replayed (unchanged from `main`).

`environments.auto_rollback` is stored for future use; it has **no effect** in v1 (designed, not implemented).
