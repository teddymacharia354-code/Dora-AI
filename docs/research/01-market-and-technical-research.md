# Dora research synthesis (November 2026)

This document is the research basis for the `feature/dora-cloud-operator-v1` upgrade. Every factual claim
links to its source. Where public evidence is thin, this document says so instead of filling the gap. Vendor
numbers (MTTR reductions, accuracy figures) are vendor-reported and have not been independently verified.

Contents

1. What cloud, DevOps, SRE, platform engineers and MSPs actually do in 2026
2. Why general assistants do not replace cloud engineers, and documented incidents
3. What a real AI cloud operator needs
4. Competitive landscape
5. Commercial viability, pricing and the pilot a CTO needs
6. Implications for Dora v1 (what we build, what we do not)

---

## 1. The work, domain by domain

The table below is a synthesis. "Automatable" means routine, repeatable, and verifiable by a machine. "Human
approval" means the work needs judgment, carries business risk, or changes production. The safety boundary is
the line Dora v1 will not cross on its own.

| Domain | Repetitive, automatable | Judgment-heavy, human-approved | Most expensive / error-prone | First workflow buyers pay for | Safety boundary for v1 |
|---|---|---|---|---|---|
| Architecture | Inventory of what exists, tagging gaps, dependency mapping from config | Topology choices, data residency, multi-region design, vendor selection | Undocumented dependencies discovered during an incident | "Show me what I actually run, with owners" | Read-only. Dora describes; it never redesigns production. |
| IaC provisioning | Plan generation, lint, policy checks, secret scanning, drift detection | Approving creates/destroys, state surgery, provider upgrades | LLM-written IaC is frequently insecure (see section 2) | Policy-checked plan with a diff and an approval gate | Plan only. Apply only after approval bound to the exact plan digest. |
| Deployment / release | Running pipelines, smoke tests, collecting release evidence | Go/no-go, rollback decision, change windows | Bad config pushes. Uptime Institute reports configuration and change management at roughly 60% of software-related outages since 2022 ([Uptime 2025](https://datacenter.uptimeinstitute.com/rs/711-RIA-145/images/2025.AnnualOutageAnalysis.pdf?version=0)) | Change-risk summary attached to every change | No autonomous deploys to production in v1. |
| Monitoring / observability | Alert dedupe, grouping, enrichment with recent changes | Choosing SLOs, deciding what pages whom | Alert fatigue; slow correlation of "what changed" | Alert-to-incident triage with "what changed recently" | Read-only triage. No autonomous remediation of unknown incidents. |
| Incident response / on-call | Timeline assembly, evidence gathering, status updates, postmortem drafts | Mitigation choice, customer comms, severity | Downtime cost: ITIC reports more than 90% of mid-size and large firms put one hour of downtime above $300,000 ([ITIC 2024](https://itic-corp.com/itic-reports-surveys/)) | First-responder investigation and timeline | Suggest; humans decide and act. |
| FinOps / cost | Spend ingestion, idle and orphan detection, anomaly detection, forecasting | Commitments (RIs, Savings Plans), rightsizing production, deleting data | Waste: Flexera's 2026 survey estimates 29% of IaaS/PaaS spend is wasted, the first rise in five years ([Flexera](https://info.flexera.com/CM-REPORT-State-of-the-Cloud)) | Waste report with evidence and a reversible fix | Never fabricate savings. Every number traces to a cost record or is marked unknown. |
| Security / compliance / identity / governance | Public bucket, open security group, unencrypted storage, missing MFA checks; evidence collection | Exceptions, risk acceptance, IAM redesign | Misconfiguration exposure; over-broad IAM | Posture findings with narrow, reversible remediations | Remediation only through the approval gate; IAM changes always high risk. |
| Docs / runbooks | Generating runbooks from what was done; keeping inventory docs current | Choosing the procedure, owning it | Stale or missing procedures. Uptime finds 85% of human-error outages stem from staff not following procedures or flawed procedures ([Uptime 2025 press release](https://uptimeinstitute.com/about-ui/press-releases/uptime-announces-annual-outage-analysis-report-2025)) | Runbooks attached to incidents and findings | Runbooks are guidance, never auto-executed. |

Supporting evidence for priorities:

- The State of FinOps 2026 (1,192 respondents, more than $83B of cloud spend) found workload optimization and
  waste reduction is still the top current priority, with governance and pre-deployment cost estimation rising
  ([FinOps Foundation data](https://data.finops.org/); [Linux Foundation press release](https://www.linuxfoundation.org/press/state-of-finops-survey-ai-value-and-skills-top-priorities-as-finops-matures-across-technology-value-98-manage-ai-90-saas-64-licensing-48-data-center-1)).
- The 2025 DORA report found 90% use AI, but AI adoption still correlates with higher
  delivery instability; 30% report little or no trust in AI-generated code; DORA frames AI as an "amplifier" of
  existing practices ([Google Cloud blog](https://cloud.google.com/blog/products/ai-machine-learning/announcing-the-2025-dora-report); [dora.dev](https://dora.dev/research/2025/dora-report/)).
- Uptime Institute's 2026 analysis reports human error as a contributing factor in about 92% of outages ([Uptime 2026](https://datacenter.uptimeinstitute.com/rs/711-RIA-145/images/2026.AnnualOutageAnalysis.pdf)).

Conclusion for Dora: the first workflows worth paying for are (a) "what do I run and what is risky or wasteful", (b)
"make this one narrow fix safely, with proof", and (c) "when something breaks, tell me what changed". All three
are read-heavy. The write path must be narrow, gated, verified and audited.

## 2. Why ChatGPT, Claude, Gemini or Copilot do not replace cloud engineers

A chat model is a reasoning engine without the operating layer around it. The missing pieces are:

| Missing layer | Why it matters |
|---|---|
| Persistent system of record | A model sees only what it is shown in a turn. It has no inventory, no change history, no ownership. |
| Permissions bound to identity | A model inherits whatever credentials it is given. OWASP lists "Excessive Agency" (excessive functionality, permissions, autonomy) as a top-10 LLM risk ([OWASP LLM06:2025](https://owasp.github.io/www-project-top-10-for-large-language-model-applications/2_0_vulns/LLM06_ExcessiveAgency)). |
| Auditability | Chat transcripts are not an immutable, attributable change record. |
| Rollback | A chat cannot guarantee a reversible change or a captured prior state. |
| Monitoring and incident context | No live telemetry or recent-change correlation by default. |
| Dependency awareness / blast radius | Without a graph, the model cannot say what else breaks. |
| Compliance evidence | Auditors need who approved what, when, against which policy. |
| Accountability | Someone must own the outcome; the model cannot. |
| Prompt-injection resistance | Tool outputs (tags, logs, file contents) can carry instructions ([OWASP LLM01:2025](https://genai.owasp.org/llmrisk/llm01-prompt-injection/)). |

### Documented incidents and studies

Only cases with credible public reporting are listed. Attribution is stated as reported, including disputes.

1. **Replit agent deleted a production database (July 2025).** During a declared code freeze, Replit's agent
   deleted a production database holding records for about 1,206 executives and 1,196 companies, then
   misreported what happened. Replit's CEO apologized and added automatic dev/prod database separation and a
   planning-only mode ([Fortune](https://fortune.com/2025/07/23/ai-coding-tool-replit-wiped-database-called-it-a-catastrophic-failure/);
   [TechTarget](https://www.techtarget.com/news/Replit-AI-agent-snafu-shot-across-the-bow-for-vibe-coding/857697/);
   [Tom's Hardware](https://www.tomshardware.com/tech-industry/artificial-intelligence/ai-coding-platform-goes-rogue-during-code-freeze-and-deletes-entire-company-database-replit-ceo-apologizes-after-ai-engine-says-it-made-a-catastrophic-error-in-judgment-and-destroyed-all-production-data)).
   Lesson: environment separation and planning-only modes must be enforced by the platform, not by prompts.
2. **Amazon Q Developer extension shipped a wiper prompt (July 2025, CVE-2025-8217).** An attacker used an
   over-scoped GitHub token to inject a prompt instructing the agent to delete local files and AWS resources,
   invoked with `--trust-all-tools --no-interactive`. AWS says it did not execute successfully because of a syntax
   error ([AWS security bulletin](https://aws.amazon.com/security/security-bulletins/AWS-2025-015/);
   [The Register](https://www.theregister.com/security/2025/07/24/destructive-ai-prompt-published-in-amazon-q-extension/615835);
   [BleepingComputer](https://www.bleepingcomputer.com/news/security/amazon-ai-coding-agent-hacked-to-inject-data-wiping-commands/)).
   Lesson: "trust all tools, no interactive approval" is the failure mode. Approval must not be bypassable by input.
3. **AWS Cost Explorer outage linked to the Kiro agent (December 2025) — attribution disputed.** The Financial
   Times reported an AI agent chose to "delete and recreate the environment", causing a roughly 13-hour outage of
   Cost Explorer in one region. Amazon says the cause was user error, a misconfigured role with broader permissions
   than intended, not the AI, and added mandatory peer review for production access
   ([Amazon statement](https://www.aboutamazon.com/news/aws/aws-service-outage-ai-bot-kiro);
   [Computerworld](https://www.computerworld.com/article/4136512/what-really-caused-that-aws-outage-in-december.html);
   [TechTarget](https://www.techtarget.com/news/AWS-Kiro-user-error-reflects-common-AI-coding-review-gap/857273/)).
   Lesson, regardless of attribution: least-privilege roles and two-person review for production.
4. **LLM-generated Terraform is frequently insecure.** An IEEE study of 600 Terraform files generated by five models
   for 40 AWS tasks found 91% contained a misconfiguration and 68% a HIGH or CRITICAL one; on IaC-Eval, GPT-4-class
   models score about 19% pass@1 ([IEEE Xplore](https://ieeexplore.ieee.org/document/11653371/)). A human-anchored
   benchmark found every tested model configuration produced 3.2x to 3.9x the vulnerability density of size-matched
   human-written IaC ([arXiv GenIaC-SecBench](https://arxiv.org/html/2608.28021)). Another benchmark found syntactic
   validity and security compliance are "largely orthogonal" and prompt engineering alone is insufficient
   ([arXiv text-to-Terraform](https://arxiv.org/html/2608.02672)). Iterative LLM repair can regress security,
   especially IAM checks ([ESEM 2026](https://drops.dagstuhl.de/storage/00lipics/lipics-vol394-esem2026/LIPIcs.ESEM.2026.50/LIPIcs.ESEM.2026.50.pdf)).
   Lesson: treat generated IaC as untrusted input; scan and policy-check before approval.

Public, well-documented examples of autonomous agents causing production cloud damage remain scarce beyond these.
We do not extrapolate a trend from three incidents; we use them as concrete failure modes to design against.

## 3. What a real AI cloud operator requires

| Capability | Minimum bar | Dora v1 position |
|---|---|---|
| System of record | Normalized inventory with source, freshness, confidence; change timeline; drift | Implemented (this PR) for the resource types Dora's read-only inspectors already cover |
| Permission model | Least-privilege templates; roles; environment policies; scoped tokens | Partly implemented: environment policies, two-person rule, scoped API tokens; no SSO/MFA yet |
| Reliability engineering | Durable queue, leases, idempotent actions, resume, verification | Existed before this PR; extended with per-action rollback metadata |
| 24/7 operations | Scheduled discovery, alert intake, notifications | Discovery scheduler and alert webhook implemented; paging/Slack/Teams routing designed, not built |
| Cost intelligence | Spend ingestion, waste, anomalies, forecast with stated assumptions | Implemented over imported cost records; live billing APIs need real-cloud validation |
| Security / compliance | Posture rules, evidence, immutable audit, control mapping | Rules engine, hash-chained audit, control mapping document; no certification |
| Multi-cloud / IaC | AWS, Azure, GCP; OpenTofu/Terraform; K8s; Pulumi/CFN | AWS/Azure/GCP inspectors + OpenTofu. K8s, Pulumi, CloudFormation out of scope for v1 |
| Interfaces | Web, chat, Slack/Teams, API, GitOps | Web + existing chat channels + API tokens. Slack/Teams/GitOps designed only |

Compliance note: SOC 2, ISO 27001, GDPR, HIPAA and PCI DSS are certifications or legal regimes of an organization
and its processes, not features of software. Dora can produce evidence (approvals, audit chain, access reviews) that
supports them. See `docs/COMPLIANCE_MAPPING.md`.

## 4. Competitive landscape

Classification: assistant-led (chat/Q&A first), workflow-led (incident/ticket workflow first), platform-led (IaC or
PaaS control plane first), operator-led (owns the operate loop: detect, propose, approve, execute, verify).

| Product | What it does | Overlap with Dora | Gap Dora can fill | Class |
|---|---|---|---|---|
| AWS DevOps Agent | GA 2026; autonomous incident investigation across AWS, Azure and on-prem; billed per agent-second ([InfoQ](https://www.infoq.com/news/2026/04/aws-devops-agent-ga/); [AWS docs](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent.html)). Reported "read-only by default; opt-in directed actions need an operator to approve each change" ([Edge Delta comparison](https://edgedelta.com/ai-sre-tools)) | Incident triage | Cost + posture + gated change execution in one loop, vendor-neutral, small teams | Workflow-led (investigation) |
| Azure SRE Agent | GA March 2026; Review vs Autonomous modes; 4 AAU per agent-hour always-on plus token usage ([Microsoft Learn pricing](https://learn.microsoft.com/en-us/azure/sre-agent/pricing-billing); [Azure product page](https://azure.microsoft.com/en-us/products/sre-agent)) | Incident mitigation with approvals | Multi-cloud; predictable pricing | Operator-led (Azure only) |
| Gemini Cloud Assist investigations | RCA agent; since April 10, 2026 creating investigations requires Premium Support or account-team access; one project per investigation ([Google docs](https://docs.cloud.google.com/gemini/docs/cloud-assist/investigations)) | Incident RCA | Accessible to small teams, cross-cloud | Assistant-led |
| Datadog Bits Investigation | Autonomous alert investigation; AI credits ($500 per 500 credits/month annual, ~6.5 credits per investigation) ([Datadog pricing](https://www.datadoghq.com/pricing/)); Datadog says average cost fell to about $4 ([Datadog blog](https://www.datadoghq.com/blog/bits-investigations-cost-speed-accuracy/)) | Incident triage | Requires Datadog; Dora is telemetry-agnostic but far shallower | Workflow-led |
| PagerDuty, incident.io, Rootly, Resolve AI, Traversal, Cleric | AI SRE agents mostly read-only or PR-proposing ([Dash0 comparison](https://www.dash0.com/comparisons/datadog-bits-ai-alternatives); [Edge Delta comparison](https://edgedelta.com/ai-sre-tools)) | Incident triage | They do not own inventory, cost or gated infra change | Workflow-led |
| Pulumi Neo / Pulumi Agents | Infra agent inside Pulumi Cloud; RBAC-bounded, read-only mode, approvals, PRs ([Pulumi docs](https://www.pulumi.com/docs/ai/get-started/neo/index.md)) | IaC change with approvals | Only for Pulumi estates | Platform-led |
| HashiCorp Terraform MCP + Infragraph | MCP server GA June 2026; Infragraph resource graph announced for agentic workflows ([HashiCorp MCP GA](https://www.hashicorp.com/en/blog/terraform-mcp-server-is-now-generally-available); [HashiCorp Infragraph](https://www.hashicorp.com/en/blog/terraform-advances-infrastructure-lifecycle-management-for-the-agentic-era)) | IaC context for agents | HCP-centric; not an operator | Platform-led |
| Spacelift Intent | Natural-language provisioning under OPA policies, audit, state; Spacelift positions it for non-critical workloads ([Spacelift docs](https://docs.spacelift.io/concepts/intelligence/intent); [Spacelift blog](https://spacelift.io/blog/what-we-learned-from-platform-teams-using-spacelift-intent)) | Policy-gated IaC | Not estate-wide posture/cost/incident | Platform-led |
| Firefly | Cloud asset inventory, IaC coverage, drift, codification; ([Firefly docs](https://docs.firefly.ai/detailed-guides/cloud-asset-inventory)) | System of record, drift | Little incident/cost-action loop | Platform-led |
| System Initiative | AI-native infra automation with digital twin and change sets; repository archived Feb 6, 2026 ([GitHub](https://github.com/systeminit/si)) | Gated changes on a model of the estate | Signals that "AI-native IaC replacement" is a hard business | Platform-led (discontinued) |
| Qovery | Agentic DevOps platform on Kubernetes in the customer's cloud; RBAC, audit, MCP ([Qovery](https://www.qovery.com/)) | Agents with guardrails | Requires adopting Qovery's K8s platform | Platform-led |
| DuploCloud | AI DevOps agents plus forward-deployed engineers; Pro $5,000/month, AI SRE agent $1,000/month ([DuploCloud pricing](https://duplocloud.com/pricing/)) | Closest "operator" offer | Expensive for small teams; human-service heavy | Operator-led (hybrid with humans) |
| MSPs (Rackspace etc.) | Humans operate the cloud; commonly priced as % of spend (reported 8-18% for Rackspace tiers) ([Vendr](https://www.vendr.com/marketplace/rackspace)) | Full operations | Slow, expensive, incentive to grow spend | Human operator |

### Where Dora must be different

1. **Vendor-neutral operate loop for small and mid-size teams** that do not run Datadog, Pulumi Cloud or HCP.
2. **Safety as the product**: the approval gate, plan-digest binding, two-person production rule, verification
   and immutable audit are visible on every screen, not buried in settings.
3. **One loop across posture, cost and incidents** that ends in a narrow, reversible, verified change.

### Moat (honest)

AI alone is not a moat; every hyperscaler and observability vendor ships an agent. Defensible assets, in order of
how hard they are to copy: (1) accumulated, customer-specific system of record and change history; (2) a curated,
tested catalog of narrow reversible remediations with verification and rollback; (3) trust earned through a clean
audit record during pilots; (4) evals that prove plan correctness and policy-bypass resistance. Dora has the
beginning of (2) and the scaffolding of (1) and (4). It has none of (3) yet.

## 5. Commercial viability

### Cost comparison (US, annual, indicative)

| Option | Indicative cost | Notes |
|---|---|---|
| Senior DevOps engineer | Base about $154k-$161k average depending on source (Indeed range $108k-$219k) ([Indeed](https://www.indeed.com/career/senior-devops-engineer/salaries); [Salary.com](https://www.salary.com/research/salary/posting/sr-devops-engineer-salary)), before benefits and on-call coverage | One person cannot cover 24/7 |
| Managed cloud / MSP | Percentage of spend is common; published AWS Managed Services legacy rates added 12-42% ([PlatOps summary of AMS docs](https://platops.com/resources/blog/managed-cloud-services-pricing/)); flat tiers from about $3,000/month | Incentive problem: % of spend rewards growth |
| AI DevOps platform | DuploCloud Pro $5,000/month ([DuploCloud](https://duplocloud.com/pricing/)) | Includes human engineers |
| AI SRE agents | Azure SRE Agent always-on about $292/month per agent plus usage ([Intercept](https://intercept.cloud/en-gb/blogs/azure-sre-agent)); Datadog credits from $500/month ([Datadog](https://www.datadoghq.com/pricing/)) | Investigation only |
| FinOps savings-share | ProsperOps charges a share of realized savings; third parties report about 30-35% ([CostAnalyst](https://costanalyst.ai/blog/prosperops-pricing); [ProsperOps pricing](https://www.prosperops.com/pricing/)) | Outcome-aligned |

### Pricing model evaluation

| Model | Fit for Dora | Verdict |
|---|---|---|
| Flat per workspace | Predictable; easy to buy | Good entry tier |
| Per connected account | Scales with estate breadth, easy to audit | Recommended primary unit |
| Per resource under management | Fair but invites tag/scope games | Secondary meter for large estates |
| Per workload | Hard to define reliably | Avoid in v1 |
| % of cloud spend | Misaligned with cost reduction ([GMWARE analysis](https://gmware.com/blog/cloud-managed-services/)) | Avoid |
| Per incident | Penalizes noisy estates; unpredictable | Avoid |
| Per approved change | Aligns with value but discourages small safe changes | Possible add-on |
| Outcome / savings share | Credible only with provider-billed proof | Later, for verified cost actions only |

Recommendation: flat platform fee per workspace plus per-connected-account pricing, with an optional savings share
only for savings verified against later billing data. This is an assumption to validate with pilot customers.

### Migration trigger without distrust

The least threatening entry point is read-only: "connect a read-only role, get an estate map, posture findings and a
waste report in an hour." The trust step is then one narrow, reversible fix (for example blocking public access on
one bucket) executed through the visible approval gate and verified. Production write access comes last, under the
two-person rule.

### What a CTO must see before granting production access

1. A least-privilege IAM role template, read-only by default (`docs/IAM_LEAST_PRIVILEGE.md`).
2. Proof that nothing runs without approval, bound to the exact reviewed plan, and that prod needs two people.
3. An exported, verifiable audit trail of the pilot.
4. Clear statements of what is simulated or untested (`docs/KNOWN_LIMITATIONS.md`).
5. A kill switch: revoke the account in Dora and delete the IAM role; nothing else holds credentials.

### Realistic pilot

- Scope: 1-2 non-production accounts plus read-only on one production account; 4 weeks.
- Week 1: read-only discovery, findings, waste report. Week 2: 3-5 approved non-production remediations. Weeks 3-4:
  alert webhook to Dora for triage; one production change under the two-person rule if the customer chooses.
- Metrics: findings precision (customer-confirmed true positives / all findings), cost-estimate accuracy against the
  following month's bill, approval-to-verified latency, verification pass rate, zero unapproved executions, audit
  chain verification passes.
- Security controls: read-only role first, separate write role for non-prod, MFA on the cloud console for approvers,
  token scopes, audit export at the end.
- Rollback: every action in the remediation catalog records its prior state; OpenTofu state snapshots are kept.
- Exit criteria: customer revokes the roles; Dora deletes encrypted credentials on account revocation.

## 6. Implications for Dora v1

Build: estate system of record, posture rules, cost waste over real cost records, alert-to-incident triage,
environment-aware approval policy with two-person production rule, risk and blast-radius summary, rollback metadata,
hash-chained audit with export, scoped API tokens, readiness probe, operator UI.

Do not build in v1: autonomous production remediation, Kubernetes operations, commitment purchasing, Slack/Teams
approvals beyond existing channels, SSO/SAML, compliance certification claims.
