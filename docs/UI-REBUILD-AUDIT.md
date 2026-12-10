# Dora product rebuild audit

Base: feature/dii-relate at 28d8986. The inspected worktree was clean. The static FastAPI frontend and generated Firebase Hosting bundle share browser assets. The root document owns authentication and chat, while the console owns provider journeys, workspaces, governance and automations.

| Capability | Existing implementation | Storage or API | UI and status | Migration |
| --- | --- | --- | --- | --- |
| Identity, OAuth and verification | api.py, oauth.py, org_api.py, authcore.py | User, EmailToken, TermsAcceptance | Root sign-in and console onboarding. No password recovery routes found. | Preserve identity and provider discovery. Recovery needs a token lifecycle and delivery verification. |
| Contexts, organisations, invitations, teams and workspaces | contexts.py, org_api.py | Org, Membership, Workspace, WorkspaceMember, Invitation, Team | Console. Fixed roles and effective policy; custom role assignments are absent. | Reuse verified context paths. Treat custom roles as an additive permissions project. |
| Chat, AI routing and attachments | v3_api.py, hybrid_api.py, hybrid.js | Conversation, Message, Attachment, HybridTurnUsage | Root. Cloud turn generation runs in-browser. | Keep transport and persistence. Cloud-only online summaries and durable generation are separate changes. |
| Offline and snapshots | snapshots.py, hybrid_api.py, hybrid.js, sw.js | WorkspaceSnapshot, encrypted object storage and local IndexedDB | Root settings and offline chat. | Retain snapshot transport and local keys. |
| Projects, resource Library and memories | v3_api.py, org_api.py | TfWorkspace, Resource, Attachment, Memory | Root. Projects mean infrastructure environments and Library lists managed assets. | Preserve endpoint semantics. Add dedicated models and scopes before introducing general projects or curated knowledge. |
| Cloud connections | connections.py, connect_api.py, catalogs.py, cloudauth.py | CloudAccount | Guided console setup with per-provider limits. Root also has a legacy credential workflow. | Keep lifecycle authoritative and preserve verification distinctions. |
| Plan review and execution | api.py, approvals.py, planning.py, terraform.py, worker.py | Plan, PlanApproval, Job, TfArtifact, TfStateBackup | Plan cards and details. | Preserve hash binding, approval checks and state. Add views only from scoped endpoints. |
| Automations and notifications | automation_api.py, automation_spec.py, automation_engine.py | Automation, AutomationVersion, AutomationRun, AutomationStep, Notification | Console and root navigation. Backend supports manual triggers. | Retain worker contracts. Fix manual trigger review encoding. |
| Audit and integrations | org_api.py, channels_api.py | Audit, Integration and channel records | Console and root settings. | Replace layouts after scope and messaging actions are audited. |
| Relate | app/graph, migrations 0011–0013 | Outbox, observed resources, relationships, isolated optional graph stores | Console DII route. Branch implementation exists. Hosted activation remains deferred per brief. | Reuse capability-gated routes. Keep execution and graph worker deployment settings independent. |
| Public website | app/static/index.html | Static files | Old cloud shader and illustrative autonomous deployment. | Replace with the specified orbital hero and editorial destinations. |

Migrate in layers: establish shared theme tokens and public navigation; retain existing sign-in and app contracts while reshaping their surfaces; introduce additive domain models for missing capabilities after reviewing scope boundaries; extend the existing console with gated graph UX. Test the FastAPI and Hosting bundles with existing regression coverage before handoff.

The checked-in Dora PNG files show a neon wolf. The owner subsequently supplied the approved cream mascot. See [Brand assets](BRAND.md) for the source and its derivative files. Production feature availability in this audit is based on the brief; no production verification was performed.

## Authenticated rebuild checkpoints

- Engineering Projects use a separate table from OpenTofu environments. New chat workspace selection validates membership server-side, and account bindings stay within the conversation's scope.
- Files has a dedicated owner-scoped list. The Library has separate curated records, immutable revisions, private drafts, and explicit publication to a workspace. The original managed-resource API remains available.
- Resource Explorer exposes the resources Dora has recorded during deployment, with search, filters, pagination, and a detail view. It labels live configuration and status as unknown. The existing optional Relate view remains the destination for graph evidence.
- Operations lists existing infrastructure jobs and automation runs without combining their storage models. The feed links users to the existing plan, run and audit workflows.
- Password recovery uses the existing email token and delivery systems. It applies to verified email/password accounts when email is configured. A successful reset invalidates older sessions.

Apply additive migrations through 0016 before running this branch against an existing database. Deployment, production worker activation and a live SMTP check remain outside the verified local work.
