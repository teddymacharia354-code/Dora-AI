"""Permission handling: turn raw cloud 'AccessDenied' output into a friendly, actionable fix card, and (best effort)
check permissions BEFORE apply. Pure parsing helpers have no dependencies; cloud calls import their SDKs lazily.
Honest limit: for arbitrary resources an exact pre-apply check is impossible; preflight covers what the AI declared
as required_permissions (AWS: IAM policy simulation, GCP: testIamPermissions). Azure is reactive (parsed from errors)."""
import json
import re

_AWS_ACTION = re.compile(r"not authorized to perform:?\s+([a-z0-9\-]+:[A-Za-z0-9*]+)", re.I)
_AWS_ACTION2 = re.compile(r"\b(?:Action|action)\s*[:=]\s*\"?([a-z0-9\-]+:[A-Za-z0-9*]+)\"?")
_AWS_DENY = re.compile(r"AccessDenied|UnauthorizedOperation|AuthFailure|is not authorized to perform|"
                       r"explicit deny|AccessDeniedException|status code: 403", re.I)
_AZ_ACTION = re.compile(r"authorization to perform action '([^']+)'", re.I)
_AZ_DENY = re.compile(r"AuthorizationFailed|AuthorizationPermissionMismatch|does not have authorization|"
                      r"Authorization.*failed|StatusCode=403", re.I)
_GCP_PERM = re.compile(r"[Pp]ermission '([a-z0-9_.\-]+)' denied|does not have ([a-z0-9_.\-]+) access|"
                       r"requires? ([a-z]+\.[a-z0-9_.\-]+) permission", re.I)
_GCP_DENY = re.compile(r"Error 403|PERMISSION_DENIED|forbidden|insufficientPermissions|accessNotConfigured", re.I)
_ARN = re.compile(r"arn:aws[a-z\-]*:(?:iam|sts)::\d{12}:(user|role|assumed-role)/([A-Za-z0-9+=,.@_/\-]+)")
_PERM_OK = re.compile(r"^[A-Za-z0-9\-_.:*/]{3,120}$")


def looks_denied(text: str, provider: str) -> bool:
    rx = {"aws": _AWS_DENY, "azure": _AZ_DENY, "gcp": _GCP_DENY}[provider]
    return bool(rx.search(text or ""))


def parse_denied(text: str, provider: str) -> list[str]:
    """Permissions named in the error text (unique, in order of appearance). May be empty for a bare AccessDenied."""
    text = text or ""
    out: list[str] = []
    if provider == "aws":
        found = _AWS_ACTION.findall(text) + _AWS_ACTION2.findall(text)
    elif provider == "azure":
        found = _AZ_ACTION.findall(text)
    else:
        found = [a or b or c for a, b, c in _GCP_PERM.findall(text)]
    for f in found:
        if f and f not in out and _PERM_OK.match(f):
            out.append(f)
    return out[:40]


def aws_principal(text: str) -> tuple[str, str] | None:
    """-> (kind, name) from an ARN found in an error, e.g. ('user', 'dora-bot')."""
    m = _ARN.search(text or "")
    if not m:
        return None
    kind, name = m.group(1), m.group(2)
    if kind == "assumed-role":
        kind, name = "role", name.split("/")[0]
    return kind, name.split("/")[-1]


def fix_card(provider: str, perms: list[str], *, principal: str | None = None, account: str = "",
             region: str = "", project: str = "", member: str = "") -> dict:
    """Friendly fix: {title, missing[], steps[], policy(text|None), policy_kind}. Never contains raw error text."""
    perms = [p for p in dict.fromkeys(perms) if _PERM_OK.match(p)]
    who = principal or ("the access key you connected" if provider == "aws" else "the credentials you connected")
    if provider == "aws":
        title = f"Missing {', '.join(perms[:3])}{' and more' if len(perms) > 3 else ''}" if perms else \
            "Your AWS access key isn't allowed to do this yet"
        steps = ["Open the AWS Console and go to IAM.",
                 f"Open the user or role: {who}.",
                 "Choose Add permissions, then Create inline policy, then the JSON tab.",
                 "Paste the policy below, save it, and come back here.",
                 "Press Retry. I'll prepare the plan again for your approval."]
        policy = None
        if perms:
            policy = json.dumps({"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": sorted(perms), "Resource": "*"}]}, indent=2)
        else:
            steps.insert(3, "I couldn't tell which exact permission is missing. Allow the service this plan uses "
                            "(for example s3:* for buckets), or share the details with your cloud admin.")
        return {"title": title, "missing": perms, "steps": steps, "policy": policy, "policy_kind": "aws-iam-policy",
                "provider": provider, "account": account, "region": region}
    if provider == "azure":
        title = f"Missing {', '.join(perms[:2])}{' and more' if len(perms) > 2 else ''}" if perms else \
            "Your Azure service principal isn't allowed to do this yet"
        steps = ["Open the Azure portal and go to Subscriptions, then your subscription.",
                 "Open Access control (IAM).",
                 f"Add a role (or a custom role with the actions below) for: {who}.",
                 "Wait a minute or two for Azure to apply it, then press Retry."]
        policy = json.dumps({"Name": "Dora extra permissions", "IsCustom": True,
                             "Description": "Extra actions Dora needs", "Actions": sorted(perms),
                             "NotActions": [], "AssignableScopes": ["/subscriptions/<YOUR_SUBSCRIPTION_ID>"]},
                            indent=2) if perms else None
        return {"title": title, "missing": perms, "steps": steps, "policy": policy, "policy_kind": "azure-custom-role",
                "provider": provider, "account": account, "region": region}
    title = f"Missing {', '.join(perms[:3])}{' and more' if len(perms) > 3 else ''}" if perms else \
        "Your Google Cloud service account isn't allowed to do this yet"
    steps = ["Open the Google Cloud Console and go to IAM & Admin, then IAM.",
             f"Find the service account: {member or who}.",
             "Edit it and add a role that includes the permissions below (or create a custom role with them).",
             "Save, wait a minute, then press Retry."]
    policy = None
    if perms:
        proj = project or "<PROJECT_ID>"
        sa = member or "serviceAccount:<SERVICE_ACCOUNT_EMAIL>"
        policy = (f"gcloud iam roles create doraExtra --project={proj} --title=\"Dora extra\" "
                  f"--permissions={','.join(sorted(perms))}\n"
                  f"gcloud projects add-iam-policy-binding {proj} --member={sa} --role=projects/{proj}/roles/doraExtra")
    return {"title": title, "missing": perms, "steps": steps, "policy": policy, "policy_kind": "gcloud-commands",
            "provider": provider, "account": account, "region": region}


def chat_text(fix: dict) -> str:
    """Plain-text version for WhatsApp/Telegram/Slack (no raw errors)."""
    lines = [fix["title"] + ".", "How to fix it:"] + [f"{i}. {s}" for i, s in enumerate(fix["steps"], 1)]
    if fix.get("policy"):
        lines += ["Policy to add:", fix["policy"][:1200]]
    lines.append("The full card with a Retry button is in the Dora web app.")
    return "\n".join(lines)


# ---------------- best-effort preflight (never raises; None = could not check) ----------------
def preflight_aws(creds: dict, actions: list[str]) -> list[str] | None:
    actions = [a for a in dict.fromkeys(actions) if re.match(r"^[a-z0-9\-]+:[A-Za-z0-9*]+$", a)][:200]
    if not actions:
        return None
    try:
        import boto3
        from . import cloudauth
        creds = cloudauth.aws(creds)
        kw = dict(aws_access_key_id=creds["access_key_id"], aws_secret_access_key=creds["secret_access_key"],
                  region_name=creds.get("region") or "us-east-1")
        if creds.get("session_token"):
            kw["aws_session_token"] = creds["session_token"]
        arn = boto3.client("sts", **kw).get_caller_identity()["Arn"]
        m = re.match(r"arn:(aws[a-z\-]*):sts::(\d{12}):assumed-role/([^/]+)/", arn)
        if m:
            arn = f"arn:{m.group(1)}:iam::{m.group(2)}:role/{m.group(3)}"
        iam, missing = boto3.client("iam", **kw), []
        for i in range(0, len(actions), 50):
            chunk = actions[i:i + 50]
            r = iam.simulate_principal_policy(PolicySourceArn=arn, ActionNames=chunk)
            for ev in r.get("EvaluationResults", []):
                if ev.get("EvalDecision") != "allowed":
                    missing.append(ev["EvalActionName"])
        return missing
    except Exception:
        return None  # e.g. no iam:SimulatePrincipalPolicy: fall back to reactive handling


def preflight_gcp(creds: dict, perms: list[str]) -> list[str] | None:
    perms = [p for p in dict.fromkeys(perms) if re.match(r"^[a-z0-9_.\-]+\.[a-z0-9_.\-]+$", p)][:100]
    if not perms:
        return None
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import AuthorizedSession
        info = creds["service_account_info"]
        c = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
        r = AuthorizedSession(c).post(
            f"https://cloudresourcemanager.googleapis.com/v1/projects/{info['project_id']}:testIamPermissions",
            json={"permissions": perms}, timeout=30)
        if r.status_code != 200:
            return None
        granted = set(r.json().get("permissions", []))
        return [p for p in perms if p not in granted]
    except Exception:
        return None


def preflight(provider: str, creds: dict, required: list[str]) -> list[str] | None:
    if provider == "aws":
        return preflight_aws(creds, required)
    if provider == "gcp":
        return preflight_gcp(creds, required)
    return None  # azure: reactive only
