DORA AI — COMPLETE PRODUCT UI/UX REBUILD, RELATE INTEGRATION AND ENGINEERING IMPLEMENTATION

Master Codex Implementation Brief

Project: Dora AI
Repository: "teddymacharia354-code/Dora-AI"
Product: AI-powered multi-cloud infrastructure engineering platform
Primary objective: Replace the existing user interface with a complete, coherent, production-quality Dora product experience while preserving the existing backend, data, authentication, infrastructure integrations, security controls and working capabilities. Integrate the Neo4j Relate work into the product architecture and interface without falsely exposing disabled production capabilities.

Delivery requirement: Work on a new dedicated GitHub branch. Implement, test, commit, push the branch and open a pull request. Do not merge the pull request.

---

1. YOUR ROLE AND RESPONSIBILITY

You are acting as the principal product engineer, senior frontend architect, backend engineer, UX designer and technical reviewer responsible for rebuilding Dora's product experience.

You are not being asked to make a few cosmetic improvements to the existing dashboard.

You are being asked to deliver a complete new Dora interface and product experience, covering:

- Public website.
- Brand identity and approved logo.
- Authentication.
- Registration and account recovery.
- Organisation creation and joining.
- Onboarding.
- Main application shell.
- Chat and AI interactions.
- Workspace management.
- Projects.
- Files.
- Library and reusable engineering knowledge.
- Memories.
- Cloud accounts and connection journeys.
- Infrastructure overview.
- Resource Explorer.
- Resource details.
- Relationships and graph exploration.
- Operations.
- Plans and approvals.
- Automations.
- Execution history.
- Organisation management.
- Access and permissions.
- Policies.
- Integrations.
- Audit history.
- Notifications.
- Settings.
- Responsive and mobile experiences.
- All missing pages, supporting workflows, loading states, empty states, error states, dialogs, panels and navigation necessary to make the product complete.

You must also integrate the existing Neo4j Relate/DII engineering work into the product where appropriate, respecting the actual deployment limitations described below.

You are expected to think independently. Do not simply implement the headings in this document and stop.

Inspect the actual application and identify:

1. Missing pages.
2. Missing navigation destinations.
3. Incomplete workflows.
4. Broken or disconnected interactions.
5. Missing supporting dialogs and panels.
6. Missing backend capabilities required by the approved UX.
7. Inconsistent terminology.
8. Existing features that have no appropriate home in the new interface.
9. Existing capabilities that should be moved into internal diagnostics rather than exposed to normal users.
10. Accessibility, security, responsiveness and performance gaps.

Create any additional pages and supporting components necessary to make the product coherent.

However, independent judgment does not authorize you to invent product functionality, bypass safety controls, change approved product decisions or claim that a disabled capability is live.

When an important requirement conflicts with the actual architecture, investigate the conflict, choose the safest technically sound implementation where possible, document it and request clarification only when the decision genuinely requires the owner's input.

---

2. NON-NEGOTIABLE PROJECT RULES

2.1 Preserve Dora's backend

The primary requirement is a complete UI rebuild, not a backend rewrite.

Preserve:

- Existing authentication and identity system.
- Existing database and user records.
- Existing organisation and membership data.
- Existing workspaces and permissions.
- Existing cloud accounts and encrypted credentials.
- Existing resource discovery and cloud-provider integrations.
- Existing AI orchestration and tools.
- Existing conversation history.
- Existing plans and approvals.
- Existing infrastructure execution safeguards.
- Existing Terraform/OpenTofu state and environments.
- Existing automations and execution history.
- Existing audit events.
- Existing files and S3 attachments.
- Existing snapshots and backup functionality.
- Existing offline and synchronization capabilities.
- Existing API contracts wherever they remain appropriate.
- Existing migrations and data relationships.

Do not create a disconnected replacement backend simply because a new UI is being built.

Do not replace the existing identity system with Firebase Authentication or another separate authentication store.

Do not discard existing functionality merely because the current UI is difficult to work with.

Do not delete database tables, user records, cloud credentials, Terraform state, snapshots, audit history or existing user files as part of this redesign.

2.2 Replace the old UI comprehensively

The current UI should not remain the visual foundation of the new application.

Replace the existing interface with the new approved Dora design system and information architecture.

This means:

- Replace the old application shell.
- Replace outdated dashboard layouts.
- Replace old navigation and page organisation.
- Replace inconsistent forms and dialogs.
- Replace outdated chat presentation.
- Replace old resource and account interfaces.
- Replace the current visual treatment of settings and organisation management.
- Remove duplicated or obsolete UI implementations after their functionality has been mapped and migrated.
- Remove dead navigation links and obsolete visual components.
- Eliminate inconsistent legacy styling.

Do not preserve old UI simply to avoid doing the work.

However, first map every existing route, interaction, API dependency and capability. The old UI must not be removed before its important functionality has been accounted for.

You may retain or refactor backend-facing JavaScript modules, API clients and utilities where technically appropriate. The requirement is to replace the user experience, not indiscriminately delete reusable code.

Keep a recoverable implementation history through Git. Do not use destructive Git commands to discard existing user work.

2.3 Never work on main

Create a new dedicated branch from the latest appropriate repository state.

Suggested branch:

"feature/complete-dora-ui-rebuild"

Before creating the branch:

1. Inspect the current branch.
2. Inspect the latest commit.
3. Inspect the remote branches.
4. Inspect the working tree.
5. Identify all uncommitted, staged and untracked files.
6. Identify existing branches containing relevant work, especially the Relate implementation.
7. Determine whether the current working tree contains user changes that must be preserved.

Do not reset, clean, overwrite or discard existing uncommitted work.

Do not force-push.

Do not merge the new branch into main.

Do not merge the pull request.

When finished:

- Run the relevant tests.
- Commit the completed work in logical commits.
- Push the dedicated branch.
- Open a pull request against the appropriate base branch.
- Provide the PR URL, branch name, commit summary, test results and known limitations.
- Leave the PR open and unmerged.

If repository permissions, credentials or tooling prevent pushing or opening a PR, complete everything possible locally and clearly report the precise blocker. Never pretend that a PR was created.

2.4 Do not deploy

This assignment is implementation and pull-request preparation.

Do not deploy to the production EC2 instance or Firebase Hosting.

Do not alter production services, restart production containers, change production credentials, enable infrastructure execution or activate the graph worker.

Do not run destructive migrations against production.

2.5 Human approval is mandatory

Dora is not an autonomous infrastructure-changing agent.

Every infrastructure change must go through Dora's existing controlled planning and approval lifecycle.

AI suggestions are not authorization.

No chat message, automation, messaging integration, offline model or background task may bypass explicit human approval.

---

3. FIRST: COMPLETE REPOSITORY AND PRODUCT AUDIT

Do not start by writing the new UI.

First understand the actual repository.

Inspect:

- Git branches and history.
- Current working tree and uncommitted files.
- Project structure.
- Frontend entry points.
- Static assets.
- Existing routes and navigation.
- JavaScript modules.
- CSS and design tokens.
- Backend routers.
- API endpoints.
- Authentication flows.
- Database models.
- Database migrations.
- Permissions and access-control helpers.
- Cloud connection lifecycle.
- Cloud discovery services.
- AI provider configuration and orchestration.
- Conversation persistence.
- Plans and approvals.
- Execution workers.
- Automation engine and scheduler.
- Files and object storage.
- Organisation and workspace functionality.
- Offline support and synchronization.
- Relate/DII implementation.
- Tests and deployment configuration.

The repository has historically used a FastAPI backend and a static HTML/CSS/JavaScript frontend, with Firebase Hosting serving generated frontend assets. Verify the current architecture rather than assuming this is unchanged.

Known historical locations include:

- "app/static/index.html"
- "app/static/console.html"
- "app/static/console.js"
- "app/api.py"
- "app/v3_api.py"
- "app/org_api.py"
- "app/automation_api.py"
- "app/automation_spec.py"
- "app/automation_engine.py"
- "app/automation_templates.py"
- "app/worker.py"
- "scripts/build_hosting.py"
- "firebase.json"

These are starting points, not a complete file list.

Create an internal feature inventory containing:

Capability | Existing implementation | API/model | Current UI | Status | Required action
Authentication | Verify | Verify | Verify | Live/partial | Preserve or improve
Cloud connections | Verify | Verify | Verify | Live/partial | Integrate
Resource discovery | Verify | Verify | Verify | Live/partial | Integrate
Relationships | Verify | Verify | Verify | Enabled/disabled | Respect deployment
Impact analysis | Verify | Verify | Verify | Enabled/disabled | Respect deployment
Automations | Verify | Verify | Verify | Live/partial | Integrate
Plans and approvals | Verify | Verify | Verify | Live/partial | Integrate

Expand this inventory to cover every meaningful feature.

For every capability, distinguish:

1. Implemented and production-verified.
2. Implemented but not production-enabled.
3. Partially implemented.
4. Internal-only.
5. Proposed but not implemented.
6. Obsolete or superseded.

Never confuse code existing in a branch with a capability being operational in production.

Do not invent endpoint names, response shapes, model fields or permission rules. Inspect the source.

Before implementation, produce a concise technical architecture and migration plan. Then proceed with the work; do not stop after producing a report.

---

4. DORA PRODUCT IDENTITY AND BRAND

4.1 Product positioning

Dora is:

An AI-powered multi-cloud infrastructure engineering platform that helps teams discover, understand, investigate and manage cloud infrastructure.

Dora is an engineering environment, not a generic chatbot with a cloud-themed dashboard.

The product should bring infrastructure context, investigation, planning, governance and controlled change workflows into one coherent environment.

The interface should feel like a serious engineering product that can grow into a trusted enterprise platform.

Avoid generic AI marketing language.

Do not fabricate:

- Customer testimonials.
- Customer logos.
- Adoption figures.
- Performance statistics.
- Security certifications.
- Compliance guarantees.
- Uptime claims.
- Cloud coverage claims.
- Successful infrastructure operations.
- Live resource counts.
- Production graph capabilities.

Only display evidence-backed information.

4.2 Approved Dora logo — LOCKED

The Dora logo is approved.

Use the exact generated concept from the preceding design work. Do not redesign, reinterpret, simplify into a different mascot or replace it with a generic cloud/AI symbol.

The approved concept consists of:

- A friendly, soft monster mascot.
- A warm cream, plush-like organic silhouette.
- Soft tactile material and texture.
- A distinctive rounded, organic body shape.
- Minimal understated black oval eyes.
- A friendly, calm, approachable expression.
- Rounded cream DORA lettering.
- A near-black background.
- A premium, soft and understated visual character.

The exact first generated image is the approved visual reference. Preserve its wording, background, proportions, character and details.

The mascot should be memorable and recognisable independently of the DORA wordmark.

Create the necessary brand asset family from the approved concept:

1. Primary logo lockup.
2. Standalone mascot.
3. Wordmark.
4. App icon.
5. Favicon.
6. Light-background variant.
7. Dark-background variant.
8. Flat, scalable version for small sizes.
9. Appropriate transparent versions.
10. Documentation and product-interface variants.

The flat version must retain the approved mascot's identity. It must not become a different character.

Use the approved generated asset as the source of truth. If the original image asset cannot be found, locate it in available project files or ask the owner to provide it. Do not recreate an approximate substitute and call it exact.

The mascot should be used thoughtfully. Do not place it beside every message or turn the product into a children's application.

4.3 Design philosophy

The design should be:

- Warm.
- Tactile.
- Approachable.
- Professional.
- Precise.
- Calm.
- Distinctive.
- Premium.
- Uncluttered.
- Engineering-focused.

Use the quality of products such as Claude and Perplexity as broad quality references, not as templates to copy.

Avoid:

- Generic AI gradients.
- Neon blue and purple glow.
- Excessive glassmorphism.
- Excessive animation.
- Sticker-like branding.
- Overly playful interfaces.
- Excessive rounded cards.
- Decorative badges everywhere.
- Large meaningless empty panels.
- Raw JSON as the default presentation.
- Fake dashboards and fabricated metrics.

4.4 Colour system

Light mode

Use the approved warm palette:

- Stone: "#E8E4DC"
- Surface: "#F0EDE7"
- Light surface: "#F7F5F0"
- Mushroom: "#D4CEC4"
- Charcoal: "#383A35"
- Cocoa: "#795C49"
- Taupe: "#A18B76"

Dark mode

Dark mode must follow the approved authentication mockup palette:

- Main background: "#080808"
- Primary card: "#111111"
- Nested surfaces: "#171717"
- Deeper nested surfaces: "#202020"
- Borders: "#303030" and "#383838"
- Muted grey text.
- Cocoa actions: "#795C49"
- Subdued warm accents.

Do not introduce a separate unrelated dark palette.

User message bubbles must use soft cocoa in both themes.

Create reusable design tokens for colours, spacing, typography, elevation, borders, radii, focus states and motion.

Ensure every page uses the same system.

---

5. PUBLIC WEBSITE

The public website and authenticated application are different experiences but must share the same brand identity.

5.1 Navigation

Public navigation:

- DORA
- Platform
- Solutions
- Resources
- Sign in

Navigation behaviour:

- Platform opens Explore the Platform.
- Solutions opens Solutions.
- Resources opens the resources/documentation destination.
- Sign in opens the authentication journey.

5.2 Landing page — LOCKED

The landing page is a single full-screen hero.

Do not add more marketing sections below it.

Exact content and ordering:

Navigation

DORA | Platform | Solutions | Resources | Sign in

Full-screen background

A large animated orbital universe filling the background.

The composition should feel like a living infrastructure universe: expansive, atmospheric, precise and organic, with an atomic/orbital character.

At the centre is Dora Intelligence.

Around it are service-domain worlds:

- Compute.
- Storage.
- Networking.
- Security.
- Databases.
- Observability.

Smaller satellites can represent actual infrastructure concepts such as VMs, containers, functions, object/block/file storage, networks, gateways, identity and policies.

Do not use cloud-provider logos as the orbital worlds.

Visual requirements:

- Multiple intersecting tilted orbital paths.
- Different orbital speeds and directions.
- Depth and occlusion.
- Nodes passing in front of and behind the central core.
- Tiny light pulses along orbital paths.
- Subtle glow and particles.
- A living, layered system rather than six icons rotating around a logo.
- Retain the atomic feel without producing a generic AI atom illustration.

Hero copy

Badge:

AI-POWERED MULTI-CLOUD INFRASTRUCTURE

Headline:

From cloud complexity to engineering clarity.

Description:

Dora is an AI-powered multi-cloud infrastructure engineering platform that helps teams discover, understand, investigate and manage cloud infrastructure.

Buttons immediately after the description:

- Get started
- Explore the platform

Below the buttons:

GitHub ↗
LinkedIn ↗

GitHub:

"https://github.com/teddymacharia354-code/Dora-AI"

LinkedIn:

"https://www.linkedin.com/in/teddy-macharia-52a026405"

Do not put the description above the orbital illustration or to the side of it. The orbital universe fills the background behind the hero copy.

The description must appear directly below the headline.

The two CTA buttons must appear directly after the description.

The landing page must remain visually focused on the orbital hero.

Performance

The orbital background is the signature landing-page visual.

Implement it using an appropriately lightweight technique selected after profiling, such as SVG, canvas or WebGL.

Requirements:

- Do not block first paint.
- Keep text immediately available.
- Cap device pixel ratio and frame rate.
- Pause when not visible.
- Respect reduced-motion preferences.
- Disable parallax where appropriate.
- Provide a static fallback.
- Simplify the composition on mobile.
- Avoid excessive battery and CPU consumption.

5.3 Explore the Platform

Purpose: Explain Dora's actual capabilities, how they connect and how infrastructure engineering workflows operate.

Opening:

Infrastructure intelligence, from discovery to change.

Description:

Understand your cloud environments, investigate infrastructure with context, and manage changes through structured engineering workflows.

CTAs:

- Get started
- See how it works

Sections:

1. Platform overview.
2. Cloud connectivity.
3. Infrastructure discovery.
4. Infrastructure relationships.
5. AI-assisted investigation.
6. Planning and impact analysis.
7. Human approval, execution and verification.
8. Automations.
9. Security and governance.

Use a technical editorial layout with:

- Large but restrained headings.
- Clear technical explanations.
- Actual product screenshots and demonstrations where verified.
- A persistent desktop section navigator.
- A horizontal section selector on mobile.
- Appropriate visual diagrams.
- Subtle purposeful animation.

The architecture illustration may show Dora Intelligence connected to accounts, resources and relationships, followed by investigate → plan → approve → verify.

Label conceptual diagrams accurately. Do not imply that an illustration is a live production graph.

Truth boundaries

Cloud connectivity:

- Describe actual supported AWS, Google Cloud and Azure connection methods.
- Do not imply identical provider parity.

Discovery:

- Show actual supported resource coverage.
- Explain freshness, partial results and permission limitations.

Relationships:

- Distinguish observed, inferred and unknown relationships.
- Show evidence and freshness.
- Do not imply application dependencies without evidence.

AI investigation:

- Explain context-aware Ask Dora.
- Show real evidence and scope.
- Do not imply universal infrastructure understanding.

Planning and impact:

- Explain plans, diffs, risks and cost assumptions where available.
- Unknown impact is not zero impact.
- Advanced graph impact analysis is not live on the hosted website while the required graph worker remains disabled.

Approval and execution:

- Human approval is mandatory.
- Approval, execution and verification are separate stages.

Automations:

- Describe actual supported triggers and typed steps.
- Do not claim arbitrary drag-and-drop workflows or unsupported event triggers.

Security:

- Explain actual access boundaries, encryption, policies and audit capabilities.
- Do not claim certifications or compliance guarantees.

Closing:

Bring engineering clarity to your infrastructure.

Buttons:

- Get started
- Back to overview

5.4 Solutions page

Purpose: Explain how different engineering responsibilities use Dora. This is not a generic list of industries.

Opening:

One infrastructure environment. Different engineering responsibilities.

Description:

Whether you're responsible for cloud infrastructure, platform engineering, security or an entire engineering organisation, Dora brings infrastructure context and controlled change workflows into one working environment.

Solution areas:

Cloud and infrastructure teams

- Discover resources across authorised accounts.
- Search and filter provider, account, region and service.
- Inspect configuration and metadata.
- Investigate relationships where evidence exists.
- Ask Dora about resources.
- Prepare infrastructure plans.

Workflow:

Connect account → discover and inspect → investigate → prepare plan.

DevOps and platform engineering

- Prepare infrastructure plans.
- Review changes, diffs and risks.
- Respect approval and permission boundaries.
- Track execution and verification.
- Automate supported inspection and reporting tasks.

Workflow:

Plan → review → human approval → execute and verify.

Security engineering

- Investigate evidence-backed findings.
- Identify affected resources.
- Understand configuration and access issues.
- Prepare remediation plans.
- Review audit history.

Do not claim Dora is a complete SIEM or vulnerability-scanning platform.

Engineering leads and organisations

- Members.
- Teams.
- Workspaces.
- Effective permissions.
- Policies.
- Cloud account access.
- Approval and activity visibility.

Do not equate Dora organisation administration with cloud-provider administration.

Growing engineering teams

- Projects.
- Reusable knowledge.
- Files.
- Library.
- Conversations.
- Runbooks and decisions.

Do not claim planned features are live until verified.

Use real product screenshots, never fabricated customer logos or testimonials.

5.5 Resources

Build a complete resources destination.

Inspect existing documentation and available content before designing it.

Create an appropriate information architecture for:

- Getting started.
- Cloud connection guides.
- Platform documentation.
- Infrastructure discovery.
- Resource and relationship concepts.
- Plans and approvals.
- Automations.
- Security and permissions.
- API and integration documentation where available.
- Release notes and updates where supported.

Do not invent documentation for capabilities that do not exist. Mark planned content appropriately or provide accurate explanations.

---

6. AUTHENTICATION AND ONBOARDING

The approved authentication design is locked.

6.1 Visual design

Use the approved full-screen dark authentication style:

- Background "#080808".
- Card "#111111".
- Nested surfaces "#171717" and "#202020".
- Borders "#303030" and "#383838".
- Muted grey text.
- Cocoa actions "#795C49".
- Subdued warm accents.

The light version must use the approved warm palette.

The visual system applies to every authentication journey:

- Sign in.
- Registration.
- Password recovery.
- Email verification.
- Organisation creation.
- Invitation acceptance.
- Onboarding.
- Workspace setup.

6.2 Authentication entry

The entry screen introduces Dora and presents authentication choices.

Welcome screen is the default entry, with account creation as the primary action.

Registration fields:

- Name.
- Email.
- Password.

Social authentication:

- Google.
- GitHub.

Show provider buttons only when the backend is actually configured and operational.

6.3 Password recovery

Implement a guided recovery flow with:

- Request reset.
- Confirmation.
- Expired-link handling.
- Invalid-link handling.
- Password update.
- Clear next steps.

6.4 Email verification

Preserve the existing email-verification system.

Sensitive actions require verification.

An unverified user may still chat if existing backend policy permits it.

Sensitive operations such as cloud connections and accepting organisation invitations must respect the existing verification gate.

Show an unobtrusive persistent verification reminder.

6.5 Terms and privacy

Use context-aware acceptance during:

- Registration.
- Organisation creation.

Preserve the existing terms-acceptance records and API contracts.

6.6 Environment choice

After registration, allow the user to:

- Continue with a personal environment.
- Create an organisation.
- Join an organisation.

Do not destroy or replace the user's personal environment when an organisation is created.

6.7 Organisation creation and invitations

Provide guided organisation creation with:

- Organisation name.
- Optional description and preferences.
- Optional invitations.
- Default workspace creation.

Joining organisations must support:

- Invitation links.
- Pending invitations.
- Expired invitations.
- Email ownership checks.
- Dedicated acceptance journey.
- Explicit confirmation before switching context.

Never silently move the user into an organisation.

6.8 First workspace and onboarding

Create a sensible default workspace.

Allow customisation and additional workspaces.

Cloud connection must be optional and skippable.

Onboarding progress must persist across refreshes and interruptions.

Provide a persistent optional checklist after the initial guided flow.

On completion, open a new Dora conversation with contextual welcome and next steps.

6.9 Preserve the existing identity architecture

The existing Dora identity system is authoritative.

Historically it includes email/password, Google/GitHub OAuth, personal contexts, email verification, onboarding state and terms acceptance.

Do not create a second disconnected Firebase identity store.

Audit OAuth account linking carefully. Do not allow an unverified email/password account to be silently taken over through unsafe account linking.

Inspect existing in-process rate limiting and determine whether shared rate limiting is needed for multiple API instances.

Inspect session revocation and password-change behaviour. Do not introduce regressions.

Avoid duplicate users, contexts, organisations, invitations or terms acceptance during transitions.

---

7. MAIN APPLICATION EXPERIENCE

7.1 Default destination

The default authenticated destination is a new Dora chat.

Do not make the default landing page a generic analytics dashboard.

7.2 Application shell

The sidebar is hidden by default and can be opened using the three-line menu.

When open, it contains:

1. Workspace switcher.
2. New conversation.
3. Recent conversations.
4. Global search.
5. Workspace section:
   - Projects.
   - Library.
   - Files.
   - Memories.
6. Infrastructure section.
7. Operations section.
8. Help/support.
9. Preferences.

Recent conversations occupy a bounded independent scroll area.

The sidebar's navigation and bottom controls remain fixed.

Use a bottom fade only when more conversations exist below the visible area.

Top bar:

- Active workspace.
- Global search.
- Notifications.
- User profile.

On mobile, use a slide-in navigation drawer.

7.3 Chat

The chat interface is the primary Dora working environment.

User messages appear on the right, using the approved soft cocoa treatment in both themes.

Dora replies appear on the left.

Do not repeat Dora's avatar or name beside every message.

Structured outputs should use separate, well-designed surfaces:

- Plans.
- Approvals.
- Code.
- Tables.
- Reports.
- Findings.
- Execution summaries.

Composer:

- Grows as the user types.
- Has a maximum height.
- Scrolls internally after reaching that height.
- Keeps the latest text visible.
- Gently fades older lines at the top where appropriate.

Use a subtle blinking caret during streaming.

Provide a plus button for attachments where supported:

- Files.
- Code.
- Images.

Do not show nonfunctional attachment options.

7.4 Conversation persistence

Conversation generation must survive:

- Browser refresh.
- Navigation.
- Browser close and reopen.
- Temporary network loss.

Generation must remain associated with the original conversation.

Represent actual states accurately:

- Active generation.
- Unread response.
- Draft.
- Offline.
- Unsynced.
- Failed.
- Completed.

Do not confuse a saved draft with an active response.

7.5 Contextual Ask Dora

Ask Dora should be available from supported product contexts:

- Resource.
- Finding.
- Cloud account.
- Plan.
- Failed execution.
- Automation.
- Relationship graph.

When invoked:

1. Create a new conversation.
2. Include the actual entity IDs and evidence.
3. Include the relevant scope.
4. Include the selected context.
5. Prepopulate the appropriate question.
6. Automatically submit it.

The user should not need to copy resource details or explain the context again.

Do not pass inaccessible or unauthorised data into the conversation.

---

8. ONLINE AND OFFLINE AI BEHAVIOUR

This is a critical product rule.

8.1 Online behaviour

When online, use the cloud AI path.

Never silently use Gemini Nano while online.

This rule applies to:

- Chat.
- Implementation.
- Summaries.
- Background tasks.
- Other AI-assisted operations.

Audit all model-selection paths.

A previously identified issue involved "summaryModel()" using "PREFER_ON_DEVICE". Check whether this remains and correct it.

8.2 Offline behaviour

When genuinely offline, Gemini Nano may provide limited simple assistance only when it is actually available.

Do not assume Chrome on Android guarantees Nano availability.

Offline model capabilities must be bounded by what the model can safely perform.

8.3 Offline drafts

If an offline model creates an infrastructure plan or substantive output, require an explicit choice:

- Save Draft.
- Discard.

No hidden autosaving of generated plans.

If Nano is unavailable or unsuitable, offer to save the original request or discard it.

8.4 Reconnection

Do not rely only on "navigator.onLine".

Verify actual service availability.

Distinguish:

- No network.
- Unstable network.
- Recovering connection.
- Dora API unavailable.
- AI provider unavailable.
- Cloud AI ready.

When cloud AI is ready, notify the user and ask whether to continue now or later.

Resume in the original conversation.

Preserve:

- Encrypted IndexedDB.
- Existing snapshots.
- S3 snapshot functionality.
- Offline APIs.
- Idempotent synchronization.
- Existing sync architecture.

Do not invent a separate offline inbox.

Do not add a manual online/offline toggle.

An optional Cloud-only preference may disable Nano fallback.

Do not use raw internal model errors in the UI.

---

9. WORKSPACES

A Dora Workspace is an access and collaboration boundary, not merely a folder.

9.1 Navigation

Workspace navigation:

- Overview.
- Work:
  - Conversations.
  - Projects.
- Knowledge:
  - Files.
  - Library.
  - Memories.
- Infrastructure and Operations.
- Administration:
  - Members and access.
  - Policies.
  - Activity.
  - Settings.

9.2 Workspace overview

Use a summary followed by working areas.

Show actual counts and useful information.

Do not fabricate activity or metrics.

9.3 Switching

Use both:

- Global workspace switcher.
- Workspace-specific navigation.

Chat defaults to the active workspace.

Provide an explicit way to start a conversation outside a workspace.

Switching workspaces must not move data.

9.4 Membership

Existing workspace roles include:

- Lead.
- Developer.
- Viewer.

Preserve actual role semantics.

Membership and policy checks must be enforced by the backend.

9.5 Policies

Show effective permissions, categories and inheritance.

Distinguish organisation defaults from workspace overrides.

Do not make the workspace UI imply permissions that the backend does not enforce.

9.6 Workspace lifecycle

Support dependency review, archive, retention and controlled deletion.

Do not delete linked infrastructure state, audit records or cloud accounts merely because a workspace is being archived.

---

10. PROJECTS

Projects are a general-purpose grouping of engineering work.

Important distinction:

- Dora Workspace = collaboration and access boundary.
- Dora Project = engineering work context.
- Terraform/OpenTofu environment = infrastructure state and deployment environment.

Do not conflate these concepts.

Historically, "/api/projects" has returned Terraform/OpenTofu workspace records. Inspect the current implementation and introduce a proper general-purpose project model without breaking existing infrastructure environments.

10.1 Project landing page

Provide:

- Search.
- Filters.
- Sorting.
- Recent projects.
- Card/list views.
- Groups or collections.
- Create project.
- Archive view.

10.2 Creation

Support quick and guided creation.

Quick:

- Name.
- Description.
- Owner.

Guided:

- Project type.
- Status.
- Access.
- Members.
- Group.
- Files.
- Infrastructure.
- Templates.

Suggested project types:

- Application.
- Infrastructure.
- Security.
- Research.
- Data platform.
- Migration.
- Operations.
- Other.

Allow custom types as metadata, not as a source of permission semantics.

10.3 Ownership and access

Projects may be personal or workspace-owned.

Default ownership should be within one workspace.

Moving a project requires dependency review.

Workspace permissions are the maximum authority. Project membership may narrow access but must never elevate privileges above workspace or organisation access.

10.4 Project detail

Project overview should contain:

- Identity.
- Summary.
- Ask Dora.
- Conversations.
- Infrastructure.
- Plans and executions.
- Files.
- Library.
- Activity.

Conversations created in a project should automatically associate with it where appropriate.

Allow manual association.

Removing an association must not delete the conversation.

Preserve source records.

10.5 Infrastructure association

A project may link to:

- Cloud accounts.
- Resources.
- Terraform/OpenTofu environments.
- Plans.
- Executions.
- Relationships.

It may create a new infrastructure environment where supported.

Do not create duplicate infrastructure environments silently.

10.6 Files, Library and templates

Allow explicit file and knowledge association.

Show source and sharing scope.

Templates must not grant permissions or create infrastructure side effects without explicit user action.

10.7 Archive and deletion

Provide dependency review.

Archiving or deleting a project must not automatically delete:

- Infrastructure state.
- Cloud accounts.
- Execution history.
- Audit records.
- Original files.
- Conversations.

---

11. FILES, LIBRARY AND MEMORIES

These are separate concepts and must remain separate.

11.1 Files

Files are original uploaded attachments.

Existing functionality includes user-scoped attachments, S3 storage, secret scanning and attachment metadata.

Preserve:

- Owner checks.
- Workspace association.
- Secret scanning.
- S3 references.
- Existing upload and deletion safety.

Support personal files and explicitly shared workspace files.

Do not silently share personal uploads.

11.2 Library

Library is curated, reusable engineering knowledge.

It is not the cloud Resource Explorer.

Types include:

- Documents.
- Code.
- Architecture.
- Runbooks.
- Templates.
- Knowledge.
- Standards.
- Research.
- Decisions.

Support categories, collections and optional folders.

Categories classify. Collections group. Folders organise hierarchy.

None automatically creates an access boundary.

Ownership scopes:

- Personal.
- Workspace.
- Organisation.

Provide controlled promotion between scopes.

11.3 Library publishing and versions

Publishing lifecycle:

Draft → In review → Published → Archived.

Versions are immutable.

Allow:

- Version comparison.
- Restore as a new revision.
- Preservation of intervening versions.

Capabilities:

- View.
- Edit.
- Review.
- Publish.
- Manage.

Enforce capabilities server-side.

11.4 Library search and Ask Dora

Search metadata, full text, code, tags, categories and scope.

Use semantic search only if actually supported.

Ask Dora should support:

- Manual selection.
- Selected items.
- Search results.
- Attached knowledge.
- Excluded items.

Cite exact item and version.

Check permissions before retrieval and before using knowledge in an answer.

Promoting a personal memory creates a separate Library item with provenance. The original personal memory remains private.

11.5 Existing Library API

Historically "/api/library" has represented cloud Resources rather than curated knowledge.

Migrate carefully.

Do not break the Resource Explorer or existing resource inventory.

11.6 Memories

Memories may be personal or explicitly shared as workspace knowledge.

Never silently share personal memories.

---

12. CLOUD ACCOUNTS AND CONNECTIONS

The connection system must be a consistent, guided experience across AWS, Google Cloud and Microsoft Azure.

12.1 Shared connection journey

Four stages:

1. Select provider and connection method.
2. Select permissions.
3. Review scope, exact permissions and risks.
4. Complete provider-specific setup and verification.

Connection methods:

- Fast Connect — recommended.
- Secure Connect.
- Organization Connect.

Permission levels:

- View and audit.
- Plan and manage resources.
- Advanced administration.

The actual backend permission catalogue is authoritative.

Allow users to inspect exact policies and roles and choose individual permissions or supported bundles.

Clearly distinguish:

- View-only.
- Modify.
- Administrative.

Elevated permissions may require acknowledgement.

Permission selection never bypasses human approval.

12.2 AWS

Fast Connect

Dora generates CloudFormation YAML.

The stack creates an IAM role trusting Dora's AWS principal with a unique ExternalId and the selected AWS managed policies.

The user deploys the stack and returns the Role ARN.

Dora verifies STS identity and inspects attached policies.

Secure Connect

Use OIDC identity provider and IAM role trust policy.

Configure selected policies and Role ARN.

Important: historical verification checked trust configuration but did not fully assume the role and verify attached permissions. Inspect current implementation.

Do not claim complete permission verification if only trust configuration was checked.

Organization Connect

Use CloudFormation StackSets and AWS Organizations.

Support service-managed permissions and selection of accounts/OUs where implemented.

Verify each relevant account.

12.3 Google Cloud

Fast Connect

Dedicated service account.

Exact selected roles.

Create service-account JSON key.

Collect Project ID and JSON securely.

Validate identity and probe permissions.

Encrypt credentials.

Secure Connect

Workload Identity Pool and OIDC provider.

Grant the service account Workload Identity User to the Dora principal.

Collect project, service account and provider information and one-time access token as appropriate.

Organization Connect

Support organisation/folder scope, role assignment, accessible-project discovery and project selection.

Historical code notes 46 predefined roles. Verify the current catalogue and mappings.

Do not claim complete verification where role mappings are missing.

12.4 Azure

Fast Connect

Microsoft Entra app/service principal.

Assign selected Azure RBAC roles.

Create client secret.

Collect tenant ID, app ID, secret and subscription ID.

Obtain token and verify subscription.

Encrypt and mask secrets. Never redisplay them.

Secure Connect

Entra app registration and federated identity credential.

Use selected RBAC roles.

Collect tenant/app/subscription IDs and one-time access token as appropriate.

Organization Connect

Azure Lighthouse delegation from the Dora managing tenant.

Scope to subscriptions or resource groups.

Verify delegation and discover accessible subscriptions.

Historical code notes 34 Azure built-in roles. Verify current implementation and catalogue.

12.5 Verification

Separate identity verification from permission verification.

States:

- Verified.
- Partially verified.
- Unverified.

Show what was actually verified.

Do not display "Connected" as equivalent to fully verified permissions.

12.6 Account management

Desktop account list:

- Compact rows.
- Grouped by provider.
- Collapsible AWS, Google Cloud and Azure sections.
- Add account under each provider.
- Global account search.
- Filters for status, verification, method and workspace.

Sort:

1. Needs attention.
2. Recently connected.
3. Recently active.
4. Alphabetical.

Bulk actions only where supported and safe.

Avoid bulk deletion or revocation.

12.7 Ownership and workspace access

Hybrid ownership:

- Organisation-wide connection by default in organisation contexts.
- Workspace-restricted connections where separate boundaries are needed.
- Personal connections remain owned by individuals in personal contexts.
- Shared connections may be referenced by multiple authorised workspaces without duplicating credentials.

Permissions determine who can view, use, connect, manage and approve.

Inspect and correct the historical "bindings.in_workspace()" issue if still present: it appeared to treat an account as usable when no workspace was supplied even when the account had a "workspace_id".

Add targeted regression tests.

Build account assignment workflows if missing.

12.8 Account detail

Tabs:

- Overview.
- Resources.
- Access.

Account name may be edited independently of provider identity.

Resources tab must be the global Resource Explorer filtered to the selected account, not a duplicate explorer.

Access tab shows a compact workspace matrix and expandable workspace details.

Manage workspace access opens a side panel, not a full page.

The panel should show:

- Eligible workspaces.
- Current access.
- Supported changes.
- Effects on members.
- Effects on active plans and automations.
- Cancel and save.

Never silently invalidate plans or execute infrastructure.

12.9 Credential safety

Do not expose credentials in:

- Logs.
- UI.
- Browser storage.
- Export files.
- Error messages.
- Audit details.

Do not revive older direct credential-entry flows if the newer connection lifecycle is authoritative.

Historically the newer lifecycle used "/api/connections"; verify current routes before implementation.

---

13. INFRASTRUCTURE OVERVIEW

The Infrastructure destination contains:

1. Overview.
2. Cloud accounts.
3. Resource Explorer.
4. Relationships.
5. Impact Analysis.

Overview should display real information:

- Connected providers.
- Accounts.
- Recent infrastructure activity.
- Items needing attention.
- Relevant discovery status.

Do not create vanity metrics.

Show a clear empty state when no cloud provider is connected.

---

14. RESOURCE EXPLORER

The Resource Explorer is a unified inventory across all authorised cloud accounts.

It is not an account-specific duplicate.

14.1 Categories

- Compute.
- Storage and databases.
- Networking.
- Security and access.

14.2 Default presentation

A flat unified table.

Do not group the main inventory by provider or category by default.

Default columns:

- Resource: name and service type.
- Provider.
- Account.
- Region.
- Status.
- Last discovered.

14.3 Search and filters

Search:

- Resource name.
- Resource ID.
- Service.
- Supported attributes.

Filters:

- Provider.
- Account.
- Region.
- Category.
- Type.
- Status.
- Freshness.

Allow combinations.

14.4 Resource rows

Use hybrid rows:

- Compact default.
- Expandable metadata.
- Resource ID.
- Relationships.
- Last discovered.
- Supported quick actions.

Clicking the resource name opens a full-page Resource Detail.

14.5 Refresh and freshness

Support both scheduled and manual refresh.

Show supported states:

- Queued.
- Running.
- Completed.
- Partial.
- Failed.

Show last successful discovery and freshness.

Do not confuse resource status with discovery freshness or finding freshness.

14.6 Attention

Show inline attention based only on reliable findings.

Unknown does not mean healthy.

14.7 Pagination and selection

Use numbered pagination.

Multi-selection uses checkboxes.

Support:

- Select current page.
- Explicit select-all matching results if backend supports it.
- Clear selection across pages.

14.8 Export

Export the current filtered inventory, not merely checked rows.

Clearly label the export scope.

Respect permissions.

Exclude secrets and sensitive configuration.

14.9 Saved views

Support personal and organisation-shared saved views.

Persist:

- Name.
- Description.
- Scope.
- Filters.
- Category.
- Sorting.
- Display preferences.

Sharing must be explicit.

14.10 Column preferences

Support organisation defaults and user overrides.

14.11 Scope

Provide a scope switcher:

- Current workspace.
- Organisation.

Switching scope must not expand the user's permissions.

Account-specific entry preserves its account filter.

14.12 Responsive design

Desktop:

- Compact table.

Tablet:

- Reduced columns or horizontal scrolling.

Mobile:

- Resource cards.
- Stacked filters.
- Expandable metadata.
- Full-screen resource detail.

Provide empty, partial, stale, denied, unsupported and failed states.

---

15. RESOURCE DETAIL

Full-page resource details with tabs:

1. Overview.
2. Configuration.
3. Relationships.
4. Notes.

15.1 Overview

Provide a concise contextual AI summary:

- What the resource is.
- Important observations.
- Potential concerns.
- Evidence.
- Uncertainty.

Separate action:

Analyse resource

This may provide deeper architecture, security, cost and operational-risk analysis where supported.

15.2 Configuration

Structured sections by default.

Optional raw JSON/source view.

Provide:

- Search.
- Expand/collapse.
- Sensitive-field protection.
- Unavailable.
- Unknown.
- Inaccessible.

Do not expose secrets.

15.3 Relationships

Show direct observed relationships and a small surrounding context.

Allow upstream/downstream expansion.

Show source, evidence, freshness and classification.

Distinguish infrastructure associations from inferred application dependencies.

15.4 Notes

Support organisation-wide and workspace-specific notes.

Show:

- Author.
- Dates.
- Scope.
- Permissions.

Allow add, edit and archive.

Never silently change the scope of an existing note.

---

16. RELATIONSHIPS AND NEO4J RELATE

This section is especially important.

Dora has a Neo4j Relate/DII implementation intended to provide graph-based infrastructure intelligence.

The new product UI must accommodate this architecture and its eventual full capabilities.

However, do not confuse implemented code with production availability.

16.1 Historical Relate implementation

A branch named "feature/dii-relate" was reported to contain substantial work, including:

- Embedded Neo4j graph.
- AWS, Azure and GCP adapters.
- PostgreSQL projection.
- Transactional outbox.
- Retry and reconciliation logic.
- Organisation-scoped graph directories.
- Bounded dependency traversal.
- OpenTofu plan-impact links.
- Four typed graph tools.
- Authorised scoped queries.
- DII and migration tests.

The historical architecture used:

- "relate-db".
- PostgreSQL outbox.
- A graph worker.
- REST/FastAPI interfaces.

It was not founded on a GraphQL-only interface.

Verify the actual current branch and source before relying on these descriptions.

Preserve the Relate implementation. Do not rewrite it casually.

If it is on a separate branch, inspect its history and determine the safest integration strategy. Do not overwrite unrelated work.

16.2 Production limitation

The graph worker and production graph integration were explicitly deferred.

Historical production state:

- Graph worker disabled.
- "DORA_GRAPH_ROOT" empty.
- Current EC2 instance capacity limited.
- Existing production environment historically used a constrained t3.micro.

Do not enable the graph worker on the existing production instance.

Do not expose advanced graph analysis as live hosted functionality until compute capacity, operational requirements and cost have been reviewed and explicitly approved.

Do not deploy it as part of this UI rebuild.

The UI must distinguish:

- Implemented in code.
- Available in a controlled development/demo environment.
- Enabled in production.
- Deferred pending infrastructure capacity.

16.3 Relationships page — locked design

Entry:

Resource-first.

The user selects a resource and explores its graph.

Graph layout:

Adaptive, based on structure, with stable positioning.

Default depth:

One.

Expansion:

Manual.

Before an expensive expansion, explain how much additional data will be loaded where the backend can estimate it.

16.4 Evidence classification

Use:

- Observed relationships: solid edges.
- Inferred relationships: dashed edges.
- Unknown or incomplete coverage: neutral gaps or coverage indicators.

Unknown is not a confirmed edge.

Every relationship detail should show:

- Endpoints.
- Relationship type.
- Source.
- Last observed.
- Classification.
- Confidence only if actually calculated.
- Limitations.

Inferred relationships are visible by default but visually distinct.

Shared names or IP addresses alone do not establish a real dependency.

16.5 Scope and graph panel

Provide a scope switcher for the current workspace or authorised organisation scope.

Desktop:

Persistent right-side resource panel.

Mobile:

Bottom sheet or full-height overlay.

Show selected resource details and graph context.

16.6 Cross-cloud

Support cross-cloud relationships when evidence supports them.

Do not infer a relationship merely because two resources share a name, address or tag.

16.7 History

Show current graph state and recent relationship changes.

Removed relationships must never appear as active.

16.8 Export

Support:

- Graph image.
- Structured data.

Preserve evidence, classification, source and timestamps.

Apply permissions and sensitive-data protections.

16.9 Mobile

Provide a fully usable graph experience:

- Touch pan.
- Zoom.
- Resource selection.
- Manual expansion.
- Evidence inspection.
- Contextual Ask Dora.
- Export where supported.

Do not ship a desktop graph that becomes unusable on mobile.

16.10 Ask Dora from the graph

Pass:

- Real resource IDs.
- Graph scope.
- Relationship evidence.
- Selected graph context.

Automatically submit the contextual question.

16.11 Graph safeguards

Implement server-side traversal bounds and permissions.

Do not let graph depth or result size become unbounded.

Preserve tenant isolation.

Preserve evidence classifications and freshness.

Do not expose another organisation's graph data.

Do not claim that the Relationships page is production-live until verified.

---

17. IMPACT ANALYSIS

The Impact Analysis page design is approved, but full production implementation is deferred pending adequate compute capacity.

Do not enable the production graph worker.

Do not falsely expose advanced graph analysis as live.

The design should be accommodated in the product architecture and may be implemented in a controlled development environment if appropriate, but the hosted production interface must accurately represent its status.

17.1 Design

Summary-first report with expandable details.

Classifications:

- Confirmed.
- Potential.
- Unknown.

Unknown does not mean no impact.

Dependency paths:

- Inline.
- Expandable graph.

Before/After:

Tabbed presentation.

Impact categories:

- Availability.
- Security.
- Data.
- Connectivity.
- Cost where reliable.

Prioritise relevant categories while retaining visibility of the others.

Recommendations:

- Evidence-backed recommendations.
- Suggestions clearly distinguished from evidence.

Confidence:

Use evidence-based labels.

Use percentages only if actually calculated.

17.2 Analysis lifecycle

Support the intended model:

- Automatic preliminary analysis.
- Manual deeper analysis.
- Current analysis.
- Historical comparisons.

Tie every analysis to an exact plan version.

If the plan changes:

- Previous analysis becomes stale.
- Rerun is required.
- Historical analysis remains available.
- Previous approval becomes invalid.

A successful command is not proof of a verified outcome.

Cost analysis requires adequate pricing, usage, region and resource inputs.

17.3 Handoff

Approval handoff should be available, with chat as the primary route.

Export:

- Report.
- Structured data.

17.4 Deferred state

If advanced graph capacity is unavailable:

- Provide basic evidence-based analysis only where supported.
- Clearly mark advanced graph analysis as pending or unavailable.
- Never present missing graph evidence as zero impact.
- Never fabricate a dependency graph.

---

18. OPERATIONS

The Operations destination should contain:

1. Overview.
2. Plans.
3. Automations.
4. Execution History.
5. Activity.

Default scope is organisation-wide where the user is authorised, with a visible workspace switcher.

Workspace filtering must never grant access.

18.1 Operations overview

Show:

- Pending approvals.
- Running executions.
- Active automations.
- Failed or blocked work.
- Recent activity.

Use four concise summary cards where appropriate.

Provide inline attention and a dedicated Attention destination or view.

All counts must be real.

18.2 Plans

Provide status tabs and filters.

Organisation-wide list with filters:

- Workspace.
- Account.
- Provider.
- Owner.
- Status.
- Date.

Support full-page plan details:

- Summary.
- Changes.
- Diff.
- Impact.
- Security.
- Cost.
- History.

Approval remains in the originating conversation.

18.3 Existing plan model

Historically the Plan model includes:

- Originating conversation.
- Creator.
- Account/provider/region.
- Actions and risks.
- Estimated monthly cost and assumptions.
- Terraform/OpenTofu data.
- Plan hash.
- Approval.
- Retries.
- Status.

Statuses include:

- Planning.
- Proposed.
- Approved.
- Executing.
- Completed.
- Partial.
- Failed.
- Blocked.
- Rejected.
- Cancelled.
- Expired.

Existing approval safeguards historically include:

- Plan-hash binding.
- Permission enforcement.
- Production windows.
- Budgets.
- Multiple approvers.
- Segregation of duties.
- High-impact confirmations.

Inspect and preserve the actual current implementation.

18.4 Approval lifecycle

Lifecycle:

Conversation → Plan → Approval → Execution → Verification → History.

Approval is presented in the originating conversation.

Approval card must show:

- Exact planned changes.
- Affected resources.
- Configuration implications.
- Security implications.
- Permissions.
- Cost and impact when reliable.
- Warnings and uncertainty.
- Plan version.

Require explicit acknowledgement.

Approve action uses green.

Reject action uses grey.

Approval is disabled until acknowledgement.

Approval is bound to the exact plan version.

A changed plan invalidates the previous approval.

Rejection must never execute.

Approval is not execution success.

Show real execution state, errors and verification in the same conversation.

18.5 Automations

Existing automation capability must be preserved and surfaced properly.

Historical implementation includes:

- AI-assisted automation designer.
- Versioned definitions.
- Templates.
- Scheduler/background worker.
- Typed workflow engine.
- Permissions and resource scopes.
- Retries, timeouts, cancellation and recovery.
- Reports, findings and notifications.
- Plan/approval integration.

Templates historically include:

- Monitoring.
- Security posture.
- Public exposure.
- Resource inventory.
- Cost review.
- Backup verification.
- Idle-resource investigation.
- Weekly cloud reporting.
- Configuration change review.
- Remediation-plan preparation.

Verify every template's actual implementation before exposing it.

Workflow limits

The workflow engine has historically supported typed steps such as:

- Inspect.
- Analyse.
- Report.
- Notify.
- Propose plan.

It is not an arbitrary infrastructure execution engine.

Infrastructure changes must use the separate Dora plan and approval lifecycle.

Do not invent arbitrary drag-and-drop steps.

Triggers historically include:

- Manual.
- Daily.
- Weekly.
- Monthly.
- Interval.
- One-time.

Do not claim arbitrary cloud event-stream triggers.

Historical limitations:

- Cost review does not call a cloud billing API.
- Idle-resource investigation does not use CloudWatch utilisation.
- Configuration review is scheduled comparison, not real-time event monitoring.
- Remediation preparation creates a plan; it does not execute automatically.

UI

Templates first, AI designer as an alternative.

Use an ordered-step editor.

An advanced JSON view may exist, but should not be the default.

Automation detail tabs:

- Overview.
- Workflow.
- Runs.
- Findings.
- Settings.

Fix the historical mismatch where manual-only triggers were accepted by the backend but the review form always constructed a scheduled trigger, if it still exists.

Preserve scheduler, leases, retries, timeouts, run limits, cancellation, recovery and duplicate prevention.

18.6 Execution History

Provide a unified organisation-wide execution list.

However, preserve separate underlying data models for:

- Infrastructure Jobs.
- Automation Runs.
- Automation Steps.

Do not merge them into a destructive new model.

Filters:

- Type.
- Workspace.
- Account.
- Automation.
- Plan.
- Status.
- Actor.
- Time.

Provide readable summaries and expandable details:

- Logs.
- Steps.
- Errors.
- Retries.
- Verification.
- Timing.

18.7 Activity

Activity is an audit-oriented timeline/table.

Preserve the existing audit model and event records.

Historical coverage includes accounts, plans, approvals, execution cancellation, automations, organisations and memberships.

Provide filters, pagination and links to original records.

Notifications remain separate from audit history.

---

19. ORGANISATION

Organisation is the organisation-level management and governance environment.

19.1 Navigation

Use grouped navigation:

Overview

People and structure

- Members.
- Teams.

Governance and access

- Access and permissions.
- Policies.

Connections and oversight

- Integrations.
- Audit log.

Settings

19.2 Overview

Summary at the top, management information below.

Show real counts and relevant attention items.

19.3 Members

Compact table with expandable rows.

Tabs:

- Active.
- Pending.

Include invitation summary.

Member detail should support both:

- Side-panel quick inspection.
- Full-page investigation.

19.4 Invitations

Show pending invitations and status.

Support appropriate resend, revoke and acceptance workflows according to backend capabilities.

19.5 Roles

Build a permission-based custom role builder.

However, historically existing roles and policies did not establish a complete custom-role engine.

If it is still missing, implement the necessary model, validation, persistence and backend enforcement.

Do not create frontend-only custom roles.

Support:

- Create.
- Edit.
- Duplicate.
- Deactivate.
- Delete with safeguards.
- Assignment.
- Effective-permission preview.

Protect the last organisation owner.

Organisation admin does not automatically mean cloud-provider admin.

19.6 Teams

Teams organise people.

They do not automatically create permissions.

Support:

- Leads.
- Descriptions.
- Workspace associations.

Do not turn team membership into an implicit permission bypass.

19.7 Access

Provide:

- Permission matrix.
- Member inspector.
- Effective-permission view.
- Cloud access overview.

Cloud permission details remain in Cloud Accounts.

19.8 Policies

Use category navigation and effective-permission summaries.

Support:

- Organisation defaults.
- Workspace overrides.
- Inheritance.
- Source.
- Editable status.

The backend policy catalogue remains authoritative.

19.9 Integrations

Provide a catalogue and connected integration detail pages.

Show:

- Capabilities.
- Access.
- Actions.
- Owner.
- Scope.
- Permissions.
- Status.
- Disconnect.

WhatsApp, Telegram and other messaging integrations should be audit-oriented where supported.

They may provide resource viewing and multicloud audits.

They must not create or destroy infrastructure or bypass Dora's plan/approval lifecycle.

19.10 Audit log

Provide:

- Timeline.
- Table.
- Filters.
- Pagination.
- Actor.
- Event.
- Outcome where available.
- Time.
- Details.
- Navigation to original records.

Historically audit endpoints had limited result sizes. Implement safe pagination where needed.

19.11 Settings

Support:

- Profile.
- Security.
- Ownership.
- Lifecycle.

Do not invent subscription or billing UI when no real billing integration exists.

---

20. GLOBAL SEARCH, NOTIFICATIONS, HELP AND PREFERENCES

These supporting experiences must be designed as part of the product, not left as decorative icons.

20.1 Global search

Search across authorised content.

Inspect actual search capabilities.

Potential destinations include:

- Conversations.
- Projects.
- Files.
- Library.
- Cloud accounts.
- Resources.
- Plans.
- Automations.

Do not return inaccessible records.

Show clear result categories and useful context.

20.2 Notifications

Separate notifications from audit history.

Show real actionable events.

Respect user and organisation scope.

Do not fabricate notifications.

20.3 Help and support

Provide a coherent help destination.

Use actual support channels and documentation.

Do not invent email addresses or support promises.

20.4 Preferences

Support actual user preferences, including:

- Theme.
- Relevant interface settings.
- AI/offline preference where supported.
- Notification preferences where supported.

Persist preferences appropriately.

---

21. ADDITIONAL PAGES AND WORKFLOWS YOU MUST IDENTIFY

The preceding sections describe the approved product direction, not an exhaustive list of every possible route.

Think independently and inspect the actual product.

Create additional pages, detail views, side panels, modals and workflows wherever they are required for a complete product.

Examples to investigate:

- Personal profile.
- Session and security management.
- Invitation acceptance.
- Pending invitations.
- Account recovery.
- Cloud connection verification details.
- Cloud permission review.
- Discovery job details.
- Finding details.
- Plan history.
- Execution details.
- Automation run details.
- Project settings.
- Project member management.
- Library item review.
- Version comparison.
- Workspace archive review.
- Organisation ownership transfer.
- Integration configuration.
- Access-denied states.
- Service unavailable states.
- Internal diagnostics.

These are examples, not an instruction to invent unsupported features.

Internal diagnostics and operational information should not clutter the normal customer experience. Move developer-oriented diagnostics into an appropriately restricted internal/admin environment where justified.

---

22. RESPONSIVE DESIGN AND MOBILE

The product must be usable on desktop, tablet and mobile.

Do not simply shrink desktop pages.

Desktop

- Full application shell.
- Collapsible sidebar.
- Multi-column layouts where useful.
- Compact tables.
- Persistent context panels.
- Efficient keyboard interactions.

Tablet

- Adaptive columns.
- Reduced navigation footprint.
- Appropriate scrolling.
- Touch-friendly controls.

Mobile

- Slide-in navigation drawer.
- Full-screen chat.
- Keyboard-aware composer.
- Responsive detail views.
- Full-width approval cards.
- Stacked filters.
- Resource cards instead of unusable dense tables.
- Graph pan/zoom and selection.
- Full-height sheets where needed.

Do not use a five-icon bottom navigation bar as the primary application navigation.

Ensure no controls become inaccessible behind the mobile keyboard.

---

23. ACCESSIBILITY AND INTERACTION QUALITY

Implement:

- Semantic structure.
- Keyboard navigation.
- Visible focus states.
- Screen-reader labels.
- Sufficient contrast.
- Reduced-motion support.
- Accessible dialogs and sheets.
- Focus management.
- Clear validation.
- Touch targets appropriate for mobile.

Every visible button must perform a real action.

Every link must lead somewhere meaningful.

Every form must validate and report errors.

Do not leave dead buttons, placeholder links, inert tabs or fake loading indicators.

Use confirmation for destructive or consequential actions.

Do not use confirmation dialogs for every harmless navigation action.

---

24. DATA INTEGRITY, SECURITY AND MULTI-TENANCY

This is a multi-tenant cloud infrastructure product.

Security is more important than visual convenience.

For every new page and API integration, verify:

- User identity.
- Organisation membership.
- Workspace membership.
- Resource scope.
- Effective permissions.
- Ownership.
- Permission inheritance.
- Sensitive data exposure.
- Audit requirements.

Never rely on frontend filtering for authorization.

Every backend operation must enforce permissions.

Do not expose another organisation's:

- Resources.
- Conversations.
- Projects.
- Files.
- Library entries.
- Memories.
- Plans.
- Automations.
- Audit records.
- Graph data.

Do not expose credentials or secret material.

Respect existing encryption and secret-scanning mechanisms.

Audit every new mutation.

Use safe migrations.

Do not silently reassign existing records.

Do not introduce destructive data migrations without a verified migration and rollback strategy.

---

25. PERFORMANCE AND DEPLOYMENT CONSTRAINTS

The current production environment has historically been resource-constrained.

Do not assume unlimited compute.

Do not enable the graph worker.

Do not enable infrastructure execution.

Do not introduce expensive background services without an explicit resource and cost assessment.

The graph worker must remain disabled in the production environment until sufficient capacity is approved.

Preserve existing deployment architecture unless a verified technical requirement demands a change.

The frontend must be performant on mobile devices and slower networks.

Use:

- Lazy loading.
- Code splitting where appropriate.
- Efficient rendering.
- Pagination.
- Bounded API responses.
- Caching with correct permission invalidation.
- Proper loading states.
- Avoidance of excessive polling.
- Reduced-motion handling.

Do not create large frontend bundles unnecessarily.

---

26. IMPLEMENTATION APPROACH

Work in deliberate phases.

Do not attempt a superficial all-at-once rewrite that leaves disconnected pages.

Phase 1 — Repository and architecture audit

- Inspect Git state.
- Inspect all branches.
- Inspect existing UI.
- Map routes and APIs.
- Map models and permissions.
- Map product features.
- Map Relate implementation.
- Identify existing uncommitted work.
- Produce a migration plan.

Phase 2 — Design system and brand integration

- Locate the exact approved logo asset.
- Establish design tokens.
- Establish typography.
- Establish spacing and component rules.
- Establish light/dark themes.
- Establish responsive primitives.
- Establish accessible interaction patterns.

Do not recreate the mascot from memory if the original asset exists.

Phase 3 — Public website

Implement:

- Landing hero.
- Orbital background.
- Explore the Platform.
- Solutions.
- Resources.
- Public navigation.
- Footer and legal navigation where appropriate.

Preserve the single-hero landing page.

Phase 4 — Authentication and onboarding

Implement all approved authentication and onboarding journeys using the existing backend.

Test account creation, OAuth, email verification, recovery, organisation creation and invitation acceptance.

Phase 5 — Application shell and chat

Implement:

- Navigation.
- Sidebar.
- Top bar.
- Workspace switcher.
- Search.
- Notifications.
- Chat.
- Composer.
- Attachments.
- Conversation persistence.
- Contextual Ask Dora.

Phase 6 — Workspace, Projects and Knowledge

Implement:

- Workspace overview.
- Workspace settings.
- Members and policies.
- General-purpose Projects.
- Files.
- Library.
- Memories.
- Sharing and access controls.

Preserve existing Terraform/OpenTofu environments.

Phase 7 — Cloud accounts and infrastructure

Implement:

- Cloud account connection journeys.
- Verification.
- Account management.
- Account access.
- Infrastructure overview.
- Resource Explorer.
- Resource Detail.

Phase 8 — Relationships and Relate

Integrate the graph architecture safely.

Implement the approved Relationships UX against supported backend functionality.

Keep production graph-worker activation deferred.

Prepare the Impact Analysis experience without falsely exposing disabled production capability.

Phase 9 — Operations

Implement:

- Operations overview.
- Plans.
- Approvals.
- Automations.
- Execution History.
- Activity.

Preserve existing execution and approval models.

Phase 10 — Organisation

Implement:

- Members.
- Invitations.
- Teams.
- Custom roles if safely implementable.
- Access.
- Policies.
- Integrations.
- Audit.
- Settings.

Phase 11 — Global completeness

Review every route and workflow.

Identify missing destinations.

Ensure there are no orphaned pages, dead controls or incomplete flows.

Phase 12 — Testing and delivery

Run tests, resolve regressions, commit and push the branch, and open the PR.

Do not merge.

---

27. REQUIRED TESTING

Testing must cover both the new experience and preserved functionality.

Frontend

- Build.
- Route navigation.
- Theme switching.
- Responsive layouts.
- Forms.
- Dialogs.
- Side panels.
- Loading states.
- Empty states.
- Error states.
- Search.
- Pagination.
- Filtering.
- Keyboard interaction.
- Reduced motion.

Authentication

- Registration.
- Sign-in.
- OAuth.
- Password recovery.
- Email verification.
- Organisation creation.
- Invitation acceptance.
- Expired invitation.
- Context switching.
- Session handling.

Permissions

- Personal context.
- Organisation context.
- Workspace context.
- Cross-workspace boundaries.
- Role restrictions.
- Cloud account access.
- Library sharing.
- Project membership.
- Graph tenant isolation.

Infrastructure

- Cloud connection lifecycle.
- Credential masking.
- Identity verification.
- Permission verification.
- Discovery.
- Resource filtering.
- Resource detail.
- Freshness.
- Partial discovery.
- Permission revocation.

Plans and approvals

- Plan creation.
- Plan version changes.
- Approval binding.
- Rejection.
- Execution.
- Verification.
- Invalidated approvals.
- Permission enforcement.

Automations

- Templates.
- Manual runs.
- Scheduled runs.
- Retries.
- Cancellation.
- Timeouts.
- Duplicate prevention.
- Run history.
- Plan association.
- Approval enforcement.

Relate

- Graph projection.
- Transactional outbox.
- Retry and reconciliation.
- Organisation isolation.
- Bounded traversal.
- Evidence classification.
- Cross-cloud relationships.
- Plan-impact associations.
- Worker-disabled behaviour.

Regression

Run the existing test suite.

Add tests for newly implemented backend functionality.

Do not remove existing tests simply because they fail after the redesign.

Investigate failures.

Do not claim tests passed unless they were actually executed.

---

28. COMPLETION CRITERIA

The work is not complete merely because the new homepage looks good.

It is complete when:

1. The new public website is coherent and matches the approved design.
2. The exact approved Dora logo is integrated.
3. Authentication and onboarding work through the existing identity system.
4. The new application shell is consistent.
5. Chat is the default authenticated destination.
6. Workspace switching and scope are reliable.
7. Projects are general-purpose without breaking Terraform/OpenTofu environments.
8. Files, Library and Memories are distinct and permission-safe.
9. Cloud connections use the approved guided journeys.
10. Resource Explorer is a complete unified inventory experience.
11. Resource details are fully integrated.
12. Relationships is integrated where backend capability permits.
13. Impact Analysis is accurately represented as deferred where production graph infrastructure is unavailable.
14. Operations provides coherent plans, automation, execution and activity experiences.
15. Organisation management is complete and permission-safe.
16. Existing backend functionality is preserved.
17. No fake data or dead controls remain.
18. Mobile and desktop experiences are usable.
19. Accessibility and reduced-motion behaviour are addressed.
20. Existing and new tests pass, or remaining failures are clearly documented.
21. No production deployment or prohibited worker activation occurred.
22. The dedicated branch is pushed.
23. A pull request is opened.
24. The pull request is not merged.

---

29. FINAL REPORT AND PULL REQUEST

At completion, provide:

A. Git information

- Base branch.
- New branch.
- Starting commit.
- Final commit.
- PR URL.
- Confirmation that the PR remains unmerged.

B. Implementation summary

List the pages and major systems implemented.

C. Backend preservation

Explain which existing systems were reused and which backend changes were necessary.

D. New backend work

List:

- Models.
- Migrations.
- APIs.
- Permission changes.
- Workers or jobs, if any.
- Tests.

Explicitly state that production graph-worker activation was not performed.

E. Relate status

Distinguish:

- Implemented code.
- Tested development functionality.
- Production-enabled functionality.
- Deferred production functionality.

F. Testing

List actual commands and results.

Separate passing, failing, skipped and unavailable tests.

G. Known limitations

Be precise.

Do not hide incomplete functionality.

H. Production deployment notes

List what must be reviewed before a future deployment.

Do not deploy.

---

30. FINAL INSTRUCTION

Build Dora as one coherent product.

Do not treat this as a collection of unrelated pages.

The public website, authentication, onboarding, chat, workspaces, projects, infrastructure, cloud connections, relationships, operations and organisation management must feel like parts of the same platform.

Preserve the existing backend and the work already invested in Dora.

Replace the old UI comprehensively.

Use the exact approved Dora mascot and brand concept.

Use the approved colour system and design direction.

Respect the human approval model.

Respect real backend capabilities.

Respect organisation and workspace boundaries.

Respect the production compute limitations.

Integrate Relate intelligently without pretending its disabled production infrastructure is live.

Think independently about missing pages and workflows, but do not invent functionality or compromise safety.

Build the complete experience, test it properly, push the dedicated branch and open the pull request.

Do not merge. Do not deploy. Do not modify main.

The objective is not to make the old Dora interface look better.

The objective is to deliver the new Dora product experience: a polished, trustworthy, technically grounded multi-cloud infrastructure engineering platform.
