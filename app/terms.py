"""Terms & Conditions: the document, versioning and acceptance records (spec PART 2).

The document lives in code so it is versioned with the product and always available at /terms and in the app. An
acceptance record is immutable and binds a person, a context (personal or organization), a Terms version, an event
and, for elevated cloud access, the exact permission configuration that was approved.
"""
from datetime import datetime, timezone

from . import models

TERMS_VERSION = "2026-11-26"
TERMS_EFFECTIVE = "26 November 2026"
TERMS_TITLE = "Dora Terms & Conditions"

# Every section the specification requires the document to cover. Plain language, but complete.
SECTIONS = [
    ("1. Who we are and what these Terms cover",
     ["These Terms are an agreement between you and Dora (the \"Service\") covering your use of Dora's AI cloud "
      "engineering platform. Dora lets you describe cloud work in conversation; Dora prepares a plan, you review and "
      "approve it, and Dora executes the approved plan through OpenTofu in the cloud account you connected.",
      "By creating an account, accepting these Terms, or using the Service, you agree to them. If you do not agree, "
      "do not use the Service."]),
    ("2. Accounts, eligibility and registration",
     ["You must be old enough to form a binding contract in your jurisdiction and must provide accurate registration "
      "information. You are responsible for the activity on your account and for keeping your credentials secure.",
      "You may register with an email address and password, Google, or GitHub. Email registrations require email "
      "verification before you can connect cloud accounts, accept organization invitations or approve changes. "
      "Google and GitHub sign-in follow the identity and verification rules of those providers."]),
    ("3. Personal accounts and Organizations",
     ["A personal account is your own environment. An Organization is a separate shared environment with its own "
      "members, teams, workspaces, cloud connections and policies. The two contexts are isolated: chats, files, "
      "memory, cloud connections and audit records are not mixed between them.",
      "The creator of an Organization is its initial owner and is responsible for the Organization's settings, "
      "members and use of the Service. Organization owners and administrators can invite, change the role of and "
      "remove members, subject to the permissions enforced by the Service."]),
    ("4. Cloud provider connections",
     ["Dora can connect to Amazon Web Services, Google Cloud and Microsoft Azure. Each provider has its own "
      "connection methods, permission model and setup. A connection is only considered verified after Dora checks "
      "it against the provider.",
      "You choose the permissions Dora receives. You must have the authority to grant them. Depending on the "
      "connection method, Dora stores either encrypted credentials or a federated trust configuration. Disconnecting "
      "stops Dora from using a connection; it does not necessarily remove the role, service principal, trust "
      "relationship or permissions that exist in your cloud account."]),
    ("5. Permissions granted to Dora",
     ["Dora acts only within the permissions attached to the connection it uses and the policies you selected. The "
      "permission summary shown before you connect describes what the selected configuration covers. Actions "
      "available to a cloud identity outside Dora are outside Dora's control.",
      "Broad administrative permissions can allow Dora to create, modify and delete resources. When you select them, "
      "you must acknowledge these Terms and the permissions you are granting. That acknowledgement is recorded with "
      "the Terms version and the permission configuration."]),
    ("6. Infrastructure changes, plans and human approval",
     ["Dora's AI does not have authority to change infrastructure. It can inspect (read-only), ask questions, "
      "interpret files and prepare plans. A human must approve a plan before it runs. The approval is bound to the "
      "exact plan you reviewed; if the plan changes materially, approval is required again.",
      "Dora executes approved plans through OpenTofu against the account, project or subscription bound to that "
      "plan. Dora reports what actually happened, including failures and partial results. A request is not a "
      "change, an approval is not an execution, and an execution attempt is not a successful outcome."]),
    ("7. AI-generated recommendations, code and infrastructure",
     ["AI output can be wrong, incomplete or out of date. Dora may propose configurations, code, commands or "
      "architecture that do not fit your requirements, your compliance obligations or current provider behaviour. "
      "You are responsible for reviewing plans and understanding their cost and security implications before "
      "approving them. Dora validates plans with real infrastructure and security mechanisms, but that is not a "
      "substitute for your own review."]),
    ("8. Cloud charges and costs",
     ["Creating, changing or keeping cloud resources can incur charges from AWS, Google Cloud or Microsoft Azure. "
      "Those charges are between you and your cloud provider. Cost estimates shown by Dora are approximate and based "
      "on stated assumptions; they are not a quote and not a guarantee.",
      "Dora's own billing, where a paid plan exists, is separate from your cloud provider charges."]),
    ("9. Data, files, chats and memory",
     ["Dora stores the chats, files, memories, plans, approvals and infrastructure records needed to provide the "
      "Service, scoped to the context in which they were created. Personal files and memories are not automatically "
      "visible to Organization members. Files are scanned for secrets, and blocked files are not stored.",
      "You are responsible for the content you upload and for having the right to use it. Do not upload secrets, "
      "credentials or personal data you are not permitted to process."]),
    ("10. Security and credentials",
     ["Cloud credentials are encrypted at rest with keys held by the deployment. Infrastructure state, saved plans "
      "and artifacts are encrypted. You must protect your Dora account and your cloud accounts, and tell us promptly "
      "if you believe either has been compromised.",
      "No system is perfectly secure. You are responsible for the permissions you grant and for removing access you "
      "no longer want, including in the cloud provider's own console."]),
    ("11. Acceptable use",
     ["Do not use Dora to break the law, to access accounts or data you are not authorized to access, to attack or "
      "disrupt systems, to distribute malware, or to circumvent a cloud provider's terms. Do not attempt to bypass "
      "Dora's approval, permission or context-isolation controls."]),
    ("12. Service availability and limitations",
     ["Dora is provided as-is. Features may be unavailable, change, or be withdrawn. AI providers and cloud APIs may "
      "be slow, rate-limited or unavailable; Dora may fall back to another configured AI provider or tell you it "
      "cannot continue. Fallback never changes the cloud account, permissions or approval requirements.",
      "Some features described in the product are not yet generally available; the product tells you what is "
      "implemented rather than pretending otherwise."]),
    ("13. Third-party providers",
     ["Dora relies on third parties, including AWS, Google Cloud, Microsoft Azure and AI model providers. Their "
      "terms and privacy policies apply to your use of them. Dora is not responsible for third-party services, "
      "outages, model output or charges."]),
    ("14. Disconnecting, revoking and account deletion",
     ["Disconnecting makes Dora stop using a connection. Revoking invalidates the access mechanism Dora controls and "
      "tells you what remains in your cloud account. Deleting your Dora account starts a deletion period (currently "
      "30 days) during which you may cancel; afterwards the applicable data is permanently deleted, subject to "
      "legally required retention.",
      "Deleting your Dora account does not delete cloud resources you created. Infrastructure is only destroyed by a "
      "separate, clearly approved destroy operation."]),
    ("15. Suspension and termination",
     ["We may suspend or terminate an account that violates these Terms, creates a security risk, or is used to "
      "harm others or the Service. Where reasonable, we will explain why. You may stop using the Service at any time "
      "and delete your account."]),
    ("16. Disclaimers and liability",
     ["To the maximum extent permitted by law, the Service is provided without warranties of any kind, and Dora is "
      "not liable for indirect, incidental, special or consequential damages, loss of profits, data loss, or cloud "
      "provider charges. Nothing in these Terms excludes liability that cannot lawfully be excluded."]),
    ("17. Changes to these Terms",
     ["We may update these Terms. When a revision is material, we ask you to accept the new version before "
      "continuing to use the affected features, and we record that acceptance. The current version and its effective "
      "date are shown on this page."]),
    ("18. Contact and applicable law",
     ["Questions about these Terms: support@dora.ai. These Terms are governed by the laws applicable to the operator "
      "of the Service, without regard to conflict-of-law rules. Mandatory consumer protections in your country of "
      "residence still apply."]),
]


def document() -> dict:
    return {"title": TERMS_TITLE, "version": TERMS_VERSION, "effective": TERMS_EFFECTIVE,
            "sections": [{"heading": h, "paragraphs": p} for h, p in SECTIONS]}


def record(db, user, *, org_id=None, context_type="personal", event="signup", scope="general",
           connection_id=None, permission_config_hash=None, request=None) -> models.TermsAcceptance:
    """Store one immutable acceptance. Never deduplicated: every acceptance is its own record."""
    row = models.TermsAcceptance(
        user_id=user.id, org_id=org_id, context_type=context_type, terms_version=TERMS_VERSION, event=event,
        scope=scope, connection_id=connection_id, permission_config_hash=permission_config_hash,
        ip=(request.client.host if request and request.client else "")[:64] or "",
        user_agent=(request.headers.get("user-agent", "") if request else "")[:300])
    db.add(row)
    db.flush()
    db.add(models.Audit(org_id=org_id or user.org_id, user_id=user.id, event="terms.accepted",
                        detail={"version": TERMS_VERSION, "event": event, "scope": scope,
                                "acceptance_id": row.id, "connection_id": connection_id}))
    if context_type == "personal":
        user.terms_version = TERMS_VERSION
    return row


def accepted(db, user, *, org_id=None, context_type="personal", version=None, connection_id=None,
             permission_config_hash=None, scope="general") -> bool:
    version = version or TERMS_VERSION
    q = db.query(models.TermsAcceptance).filter_by(user_id=user.id, terms_version=version, context_type=context_type,
                                                   scope=scope)
    if org_id is not None:
        q = q.filter(models.TermsAcceptance.org_id == org_id)
    if connection_id is not None:
        q = q.filter(models.TermsAcceptance.connection_id == connection_id)
    if permission_config_hash is not None:
        q = q.filter(models.TermsAcceptance.permission_config_hash == permission_config_hash)
    return q.first() is not None


def latest_acceptance(db, user, *, org_id=None, context_type=None):
    q = db.query(models.TermsAcceptance).filter_by(user_id=user.id)
    if org_id is not None:
        q = q.filter(models.TermsAcceptance.org_id == org_id)
    if context_type:
        q = q.filter(models.TermsAcceptance.context_type == context_type)
    return q.order_by(models.TermsAcceptance.id.desc()).first()


def needs_renewal(db, user, *, org_id=None, context_type="personal") -> bool:
    return not accepted(db, user, org_id=org_id, context_type=context_type)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None
