"""Cloud connection setup (spec PART 3-6 and 13).

Each provider has its own connection methods, setup material and verification. A connection is created in the
``connecting`` state; it only becomes ``connected`` after a real verification against the provider. Setup material
is public (templates, trust policies, gcloud/az commands); secrets stay in the encrypted ``creds_enc`` column.
"""
import json
import secrets
import uuid

from . import catalogs, contexts, mailer, models, terms
from .config import settings


class ConnectionError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


LABELS = {"aws": "AWS", "gcp": "Google Cloud", "azure": "Azure"}

# Fields the wizard asks for, per provider + method. Kept declarative so the UI renders one form from the server.
FIELDS = {
    ("aws", "fast"): [("role_arn", "IAM role ARN (optional)", "text", "Created by the stack. Leave empty until after deployment."),
                      ("region", "Region", "region", "The default region for chats on this connection.")],
    ("aws", "secure"): [("role_arn", "IAM role ARN", "text", "The role you created with the Dora trust policy."),
                        ("region", "Region", "region", "The default region for chats on this connection.")],
    ("aws", "organization"): [("management_account_id", "AWS Organization management account ID", "text", "12-digit account ID."),
                              ("accounts", "Accounts or OU IDs (comma separated, optional)", "text", "Leave empty to verify every account in scope."),
                              ("role_arn", "Role name or ARN (optional)", "text", "Defaults to DoraOrganizationRole in each account."),
                              ("region", "Region", "region", "The default region for chats.")],
    ("gcp", "fast"): [("service_account_json", "Service account key (JSON)", "secret", "Created with the commands shown."),
                      ("project_id", "Project ID", "text", "The project this connection works in.")],
    ("gcp", "secure"): [("project_id", "Project ID", "text", "The project the service account lives in."),
                        ("project_number", "Project number", "text", "Used by the workload identity provider."),
                        ("service_account", "Service account email", "text", "The account Dora impersonates."),
                        ("access_token", "One-time access token (optional)", "secret", "Used once to verify and never stored.")],
    ("gcp", "organization"): [("scope_type", "Scope", "choice:organization,folder", "Organization or folder."),
                              ("scope_id", "Organization or folder ID", "text", "Numeric ID."),
                              ("service_account", "Service account email", "text", "The account Dora impersonates."),
                              ("access_token", "One-time access token (optional)", "secret", "Used once for verification.")],
    ("azure", "fast"): [("tenant_id", "Tenant ID", "text", ""), ("client_id", "Application (client) ID", "text", ""),
                        ("client_secret", "Client secret", "secret", "Stored encrypted and never shown again."),
                        ("subscription_id", "Subscription ID", "text", "")],
    ("azure", "secure"): [("tenant_id", "Tenant ID", "text", ""), ("client_id", "Application (client) ID", "text", ""),
                          ("subscription_id", "Subscription ID", "text", ""),
                          ("access_token", "One-time access token (optional)", "secret", "Used once for verification.")],
    ("azure", "organization"): [("tenant_id", "Customer tenant ID", "text", ""),
                                ("managing_tenant_id", "Dora (managing) tenant ID", "text", "Provided in the setup instructions."),
                                ("subscription_id", "Subscription ID (optional)", "text", "Leave empty to verify all delegated subscriptions."),
                                ("access_token", "One-time access token (optional)", "secret", "Used once for verification.")],
}


def _clean(value) -> str:
    return str(value or "").strip()


def external_id() -> str:
    return "dora-" + secrets.token_hex(12)


def _principal() -> str:
    return settings.dora_aws_principal_arn or "<DORA_AWS_PRINCIPAL_ARN>"


def _policy_arns(keys) -> list[str]:
    return [e["identifier"] for e in catalogs.selections("aws", keys)]


def _permission_report(provider: str, keys, *, level: str, checked=(), unverified=(), reason: str = "",
                       note: str = "", verified: bool | None = None) -> dict:
    """Identity verification and permission verification are different facts, so they are reported separately.

    ``identity_verified`` means the provider accepted the identity Dora will use. ``permissions_verified`` means the
    complete selected set was actually inspected and found granted. ``level`` says how deep that inspection went:
    attached policies / probed IAM permissions / role assignments / none.
    """
    entries = catalogs.selections(provider, keys)
    checked_set, unverified_set = set(checked), set(unverified)
    total = len(entries)
    if verified is None:
        verified = bool(total) and checked_set == {e["key"] for e in entries} and not unverified_set
    return {"identity_verified": True, "permissions_verified": verified, "level": level,
            "method": level, "selected": total, "checked": sorted(checked_set),
            "unverified": sorted(unverified_set), "reason": reason, "note": note,
            "catalog_version": catalogs.CATALOG_VERSION, "at": models.now().isoformat()}


def _all_unverified(provider: str, keys, level: str, reason: str, note: str = "") -> dict:
    return _permission_report(provider, keys, level=level, unverified=[e["key"] for e in catalogs.selections(provider, keys)],
                              reason=reason, note=note)


def _owner_allowed(db, user, a: models.CloudAccount) -> bool:
    """Private connections belong to the person who created them; shared ones are managed by the organization."""
    if a.shared or a.owner_user_id in (None, user.id):
        return True
    return contexts.role_of(db, user, a.org_id) in ("owner", "admin")


def aws_fast_template(keys, ext_id: str, region: str = "us-east-1") -> str:
    """The CloudFormation stack the customer reviews and deploys. Nothing here is applied by Dora."""
    arns = "\n".join(f"        - {a}" for a in _policy_arns(keys)) or "        - arn:aws:iam::aws:policy/ReadOnlyAccess"
    return f"""AWSTemplateFormatVersion: '2010-09-09'
Description: Dora connection role. It trusts only Dora's AWS principal for this connection and requires the ExternalId below.
Parameters:
  DoraExternalId:
    Type: String
    Default: {ext_id}
    Description: Unique ExternalId for this Dora connection. Do not change it.
  DoraPrincipal:
    Type: String
    Default: {_principal()}
    Description: The AWS principal Dora uses to assume this role.
Resources:
  DoraConnectionRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: !Sub 'DoraConnection-${{AWS::AccountId}}'
      MaxSessionDuration: 3600
      AssumeRolePolicyDocument:
        Version: '2012-10-17'
        Statement:
          - Effect: Allow
            Principal:
              AWS: !Ref DoraPrincipal
            Action: sts:AssumeRole
            Condition:
              StringEquals:
                sts:ExternalId: !Ref DoraExternalId
      ManagedPolicyArns:
{arns}
Outputs:
  RoleArn:
    Description: Paste this role ARN into Dora.
    Value: !GetAtt DoraConnectionRole.Arn
  ExternalId:
    Value: !Ref DoraExternalId
"""


def aws_org_template(keys, ext_id: str) -> str:
    arns = "\n".join(f"        - {a}" for a in _policy_arns(keys)) or "        - arn:aws:iam::aws:policy/ReadOnlyAccess"
    return f"""AWSTemplateFormatVersion: '2010-09-09'
Description: Dora organization connection role. Deploy with StackSets to the OUs or accounts you choose.
Parameters:
  DoraExternalId:
    Type: String
    Default: {ext_id}
  DoraPrincipal:
    Type: String
    Default: {_principal()}
Resources:
  DoraOrganizationRole:
    Type: AWS::IAM::Role
    Properties:
      RoleName: DoraOrganizationRole
      MaxSessionDuration: 3600
      AssumeRolePolicyDocument:
        Version: '2012-10-17'
        Statement:
          - Effect: Allow
            Principal:
              AWS: !Ref DoraPrincipal
            Action: sts:AssumeRole
            Condition:
              StringEquals:
                sts:ExternalId: !Ref DoraExternalId
      ManagedPolicyArns:
{arns}
Outputs:
  RoleArn:
    Value: !GetAtt DoraOrganizationRole.Arn
"""


def aws_secure_trust(ext_id: str) -> str:
    issuer = settings.dora_oidc_issuer or "<DORA_OIDC_ISSUER>"
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Federated": f"arn:aws:iam::<YOUR_ACCOUNT_ID>:oidc-provider/{issuer.replace('https://', '')}"},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {
                "StringEquals": {f"{issuer.replace('https://', '')}:aud": settings.dora_oidc_audience},
                "StringLike": {f"{issuer.replace('https://', '')}:sub": f"dora:connection:{ext_id}"},
            },
        }],
    }, indent=2)


def gcp_role_bindings(keys, member: str, scope: str = "project", scope_id: str = "<PROJECT_ID>") -> list[str]:
    roles = [e["identifier"] for e in catalogs.selections("gcp", keys)]
    flag = "--project" if scope == "project" else f"--{scope}"
    return [f"gcloud {scope}s add-iam-policy-binding {scope_id} {flag}={scope_id} --member={member} --role={r}"
            for r in roles]


def azure_role_commands(keys, assignee: str, scope: str = "/subscriptions/<SUBSCRIPTION_ID>") -> list[str]:
    return [f"az role assignment create --assignee {assignee} --role \"{e['name']}\" --scope {scope}"
            for e in catalogs.selections("azure", keys)]


def _public_account(a: models.CloudAccount) -> dict:
    return {"id": a.id, "provider": a.provider, "name": a.name, "region": a.region,
            "provider_account_id": a.provider_account_id, "status": a.status,
            "connection_state": state_of(a), "connection_method": a.connection_method,
            "permissions": a.permissions or [], "permission_summary": a.permission_summary,
            "permission_meta": a.permission_meta or {}, "scope": a.scope or {},
            "permission_verification": (a.permission_meta or {}).get("verification"),
            "verified_at": a.verified_at.isoformat() if a.verified_at else None,
            "verified_identity": a.verified_identity or {}, "last_checked": a.last_checked.isoformat() if a.last_checked else None,
            "owner_user_id": a.owner_user_id, "shared": a.shared, "workspace_id": a.workspace_id,
            "created": a.created.isoformat() if a.created else None}


def state_of(a: models.CloudAccount) -> str:
    if a.status == "revoked":
        return "revoked"
    return a.connection_state or "connected"  # legacy rows predate the lifecycle column


def setup_payload(a: models.CloudAccount) -> dict:
    """Everything the customer needs to complete setup in their own cloud console. Contains no secrets."""
    keys = a.permissions or []
    meta = a.connection_meta or {}
    label = LABELS[a.provider]
    out = {"connection_id": a.id, "provider": a.provider, "provider_label": label, "method": a.connection_method,
           "identity": catalogs.PROVIDER_INFO[a.provider]["identity"], "warnings": [], "server_configured": True}
    if a.provider == "aws":
        ext = meta.get("external_id") or "<EXTERNAL_ID>"
        principal_ok = bool(settings.dora_aws_principal_arn)
        out["server_configured"] = principal_ok
        if not principal_ok:
            out["warnings"].append("Dora's AWS principal is not configured on this server yet "
                                   "(DORA_AWS_PRINCIPAL_ARN). The template below uses a placeholder.")
        if a.connection_method == "fast":
            out["template_format"] = "yaml"
            out["template"] = aws_fast_template(keys, ext, a.region)
            out["console_url"] = (f"https://{a.region}.console.aws.amazon.com/cloudformation/home?"
                                  f"region={a.region}#/stacks/create")
            out["steps"] = ["Review the stack below. It creates one IAM role that trusts only Dora's principal, "
                            "requires this connection's ExternalId, and attaches exactly the policies you selected.",
                            "Open CloudFormation, choose Create stack, With new resources, and upload the template.",
                            "Keep the ExternalId parameter as it is, acknowledge the IAM resource notice, and create the stack.",
                            "Copy the RoleArn output and return here. AWS performs the approval; Dora never claims it happened inside Dora.",
                            "Press Verify connection."]
        elif a.connection_method == "secure":
            out["template_format"] = "json"
            out["template"] = aws_secure_trust(ext)
            out["steps"] = [f"Create an OIDC identity provider in IAM for issuer {settings.dora_oidc_issuer or '<DORA_OIDC_ISSUER>'} with audience {settings.dora_oidc_audience}.",
                            "Create a role whose trust policy is the JSON below.",
                            "Attach the policies you selected to that role.",
                            "Paste the role ARN here and press Verify connection. Dora checks the trust configuration and assumes the role through federation; no long-lived AWS keys are stored."]
            if not settings.dora_oidc_issuer:
                out["warnings"].append("This server has no DORA_OIDC_ISSUER configured, so Secure Connect cannot be verified yet.")
        else:
            out["template_format"] = "yaml"
            out["template"] = aws_org_template(keys, ext)
            out["steps"] = ["Review the StackSets template below. It grants nothing beyond the policies you selected.",
                            "In AWS Organizations, open CloudFormation StackSets and create a stack set with service-managed permissions.",
                            "Choose only the OUs or accounts Dora should reach. Accounts added later are included only if you enable automatic deployment.",
                            "Deploy, then return here and press Verify connection. Dora checks every account in the scope and reports each one separately.",
                            "Pick the account you want to work in from the AWS chat context bar."]
        out["external_id"] = ext
        out["role_name"] = meta.get("role_name") or ("DoraOrganizationRole" if a.connection_method == "organization" else "DoraConnection-<account id>")
    elif a.provider == "gcp":
        member = f"serviceAccount:{meta.get('service_account') or 'dora@<PROJECT_ID>.iam.gserviceaccount.com'}"
        scope, scope_id = ("organization", meta.get("scope_id", "<ORG_ID>")) if meta.get("scope_type") == "organization" \
            else (("folder", meta.get("scope_id")) if meta.get("scope_type") == "folder" else ("project", a.scope.get("project_id", "<PROJECT_ID>")))
        if a.connection_method == "fast":
            out["steps"] = [f"Create a service account in project {a.scope.get('project_id', '<PROJECT_ID>')}.",
                            "Grant it the roles you selected with the commands below.",
                            "Create a JSON key for it, paste the key below, and press Verify connection.",
                            "Dora stores the key encrypted and uses it only for this connection. Delete the downloaded key file."]
            out["commands"] = gcp_role_bindings(keys, member, "project", a.scope.get("project_id", "<PROJECT_ID>"))
            out["commands"].insert(0, f"gcloud iam service-accounts create dora --project {a.scope.get('project_id', '<PROJECT_ID>')}")
            out["commands"].append(f"gcloud iam service-accounts keys create dora-key.json --iam-account {member.replace('serviceAccount:', '')}")
        elif a.connection_method == "secure":
            pool, provider = meta.get("pool", "dora-pool"), meta.get("provider", "dora-provider")
            out["steps"] = [f"Create a workload identity pool and provider for issuer {settings.dora_oidc_issuer or '<DORA_OIDC_ISSUER>'}.",
                            "Grant your service account roles/iam.workloadIdentityUser to the Dora principal set.",
                            "Grant the service account the roles you selected.",
                            "Return the project, service account and provider details, then verify. No service-account key is stored."]
            out["commands"] = [
                f"gcloud iam workload-identity-pools create {pool} --project {a.scope.get('project_id', '<PROJECT_ID>')} --location global",
                f"gcloud iam workload-identity-pools providers create-oidc {provider} --project {a.scope.get('project_id', '<PROJECT_ID>')} --location global --workload-identity-pool {pool} --issuer-uri {settings.dora_oidc_issuer or '<DORA_OIDC_ISSUER>'} --allowed-audiences {settings.dora_oidc_audience} --attribute-mapping google.subject=assertion.sub",
                f"gcloud iam service-accounts add-iam-policy-binding {member.replace('serviceAccount:', '')} --project {a.scope.get('project_id', '<PROJECT_ID>')} --role roles/iam.workloadIdentityUser --member 'principalSet://iam.googleapis.com/projects/{meta.get('project_number', '<PROJECT_NUMBER>')}/locations/global/workloadIdentityPools/{pool}/*'",
            ] + gcp_role_bindings(keys, member, "project", a.scope.get("project_id", "<PROJECT_ID>"))
            if not settings.dora_oidc_issuer:
                out["warnings"].append("This server has no DORA_OIDC_ISSUER configured, so Workload Identity Federation cannot be verified yet.")
        else:
            out["steps"] = [f"Decide the {scope} scope: {scope_id}.",
                            "Grant the service account the roles below at that scope.",
                            "Dora discovers the projects inside the scope and reports which ones it can and cannot access.",
                            "Choose the project you want to work in from the GCP chat context bar."]
            out["commands"] = gcp_role_bindings(keys, member, scope, scope_id)
    else:
        sub = a.scope.get("subscription_id", "<SUBSCRIPTION_ID>")
        if a.connection_method == "fast":
            out["steps"] = ["Create a Microsoft Entra application and service principal for Dora.",
                            "Assign exactly the RBAC roles you selected at the subscription scope.",
                            "Paste the tenant, client, secret and subscription below, then verify.",
                            "The secret is stored encrypted and never shown again."]
            out["commands"] = [f"az ad sp create-for-rbac --name dora-{a.id} --query '{{tenant:tenant,client:appId,secret:password}}' --scopes /subscriptions/{sub} --role Reader"] + azure_role_commands(keys, "<CLIENT_ID>", f"/subscriptions/{sub}")
        elif a.connection_method == "secure":
            out["steps"] = ["Create an app registration and a federated identity credential for Dora's issuer.",
                            "Assign the RBAC roles you selected at the subscription scope.",
                            "Paste the tenant, client and subscription below, then verify. No client secret is stored."]
            out["commands"] = [f"az ad app credential federated-identity list --id <CLIENT_ID>",
                               f"# federated credential: issuer={settings.dora_oidc_issuer or '<DORA_OIDC_ISSUER>'} audience={settings.dora_oidc_audience} subject=dora:connection:{meta.get('external_id', '<ID>')}"] + azure_role_commands(keys, "<PRINCIPAL_ID>", f"/subscriptions/{sub}")
        else:
            out["steps"] = ["Deploy an Azure Lighthouse delegation from Dora's managing tenant to the customer tenant.",
                            "Scope it to the subscriptions or resource groups you intend.",
                            "Dora verifies the delegation and lists the subscriptions it can reach.",
                            "Choose the delegated subscription from the Azure chat context bar."]
            out["commands"] = [f"az deployment sub create --location westeurope --template-file dora-lighthouse.json --parameters customerTenantId={a.scope.get('tenant_id', '<TENANT_ID>')}"] + azure_role_commands(keys, "<PRINCIPAL_ID>", f"/subscriptions/{sub}")
        out["managing_tenant_id"] = settings.dora_azure_tenant_id or "<DORA_TENANT_ID>"
        out["dora_client_id"] = settings.dora_azure_client_id or "<DORA_CLIENT_ID>"
    out["fields"] = [{"name": n, "label": l, "type": t, "hint": h} for n, l, t, h in FIELDS.get((a.provider, a.connection_method), [])]
    return out


# ---------------------------------------------------------------- verification

def _aws_base_available() -> bool:
    return bool(settings.dora_aws_access_key_id)


def _verify_aws(a: models.CloudAccount, values: dict) -> dict:
    from . import cloudauth
    meta = dict(a.connection_meta or {})
    ext = meta.get("external_id", "")
    region = _clean(values.get("region")) or a.region or "us-east-1"
    role_arn = _clean(values.get("role_arn")) or meta.get("role_arn", "")
    if a.connection_method == "organization":
        role = _clean(values.get("role_arn")) or meta.get("role_name") or "DoraOrganizationRole"
        accounts = [x for x in (_clean(values.get("accounts")) or ",".join((a.scope or {}).get("accounts") or [])).split(",") if x.strip()]
        if not _aws_base_available():
            raise ConnectionError(409, "verification_unavailable",
                                  "Dora's verification identity is not configured on this server "
                                  "(DORA_AWS_ACCESS_KEY_ID / DORA_AWS_SECRET_ACCESS_KEY). The setup is saved; "
                                  "verify after the server is configured.")
        if not accounts:
            raise ConnectionError(422, "accounts_required",
                                  "List the AWS account IDs in scope, or deploy with StackSets first and enter them here.")
        results = []
        for acc in accounts:
            arn = role if role.startswith("arn:") else f"arn:aws:iam::{acc.strip()}:role/{role}"
            try:
                creds = cloudauth.assume_role(arn, ext, region)
                import boto3
                ident = boto3.Session(aws_access_key_id=creds["access_key_id"],
                                      aws_secret_access_key=creds["secret_access_key"],
                                      aws_session_token=creds["session_token"], region_name=region
                                      ).client("sts").get_caller_identity()
                results.append({"account": ident["Account"], "role_arn": arn, "ok": True})
            except Exception as e:
                results.append({"account": acc.strip(), "role_arn": arn, "ok": False,
                                "error": f"{type(e).__name__}: {str(e)[:140]}"})
        ok = [r for r in results if r["ok"]]
        if not ok:
            raise ConnectionError(409, "verification_failed", "No account in scope could assume the Dora role. "
                                 "Check the StackSet deployment and the ExternalId.")
        report = _all_unverified(
            "aws", a.permissions or [], "identity_only", "organization_role_policies_not_inspected",
            "Each account's role was assumed, but the attached policies were not read for an organization connection.")
        return {"accounts": results, "provider_account_id": ok[0]["account"], "region": region,
                "permissions_checked": False, "permission_verification": report,
                "identity": {"accounts": [r["account"] for r in ok]},
                "creds": {"role_arn": role if role.startswith("arn:") else ok[0]["role_arn"],
                          "external_id": ext, "region": region}, "group": True}
    if not role_arn or not role_arn.startswith("arn:aws:iam::"):
        raise ConnectionError(422, "role_arn_required", "Paste the IAM role ARN that the setup created.")
    if a.connection_method == "secure":
        if not _aws_base_available():
            raise ConnectionError(409, "verification_unavailable",
                                  "Secure Connect needs Dora's verification identity configured on this server. "
                                  "The configuration is saved; no long-lived AWS keys were stored.")
        import boto3
        iam = boto3.Session(aws_access_key_id=settings.dora_aws_access_key_id,
                            aws_secret_access_key=settings.dora_aws_secret_access_key,
                            region_name=region).client("iam")
        try:
            role = iam.get_role(RoleName=role_arn.split("/")[-1])["Role"]
        except Exception as e:
            raise ConnectionError(409, "verification_failed", f"Could not read that role: {type(e).__name__}. "
                                                                  "Check its name and that plan execution is allowed.")
        doc = json.dumps(role.get("AssumeRolePolicyDocument", {}))
        issuer_host = (settings.dora_oidc_issuer or "").replace("https://", "")
        if not issuer_host or issuer_host not in doc or settings.dora_oidc_audience not in doc:
            raise ConnectionError(409, "verification_failed",
                                  "The role's trust policy does not match Dora's OIDC issuer and audience. "
                                  "Use the trust policy from the setup instructions.")
        account = role_arn.split(":")[4]
        report = _all_unverified(
            "aws", a.permissions or [], "trust_only", "federated_trust_not_assumed",
            "The role's trust policy matches Dora's OIDC issuer, but Dora cannot assume it without a request token, "
            "so the attached policies were not inspected.")
        return {"provider_account_id": account, "region": region, "permissions_checked": False,
                "permission_verification": report,
                "identity": {"role": role_arn, "trust": "validated", "long_lived_keys_stored": False},
                "creds": {"role_arn": role_arn, "external_id": ext, "region": region}}
    # Fast Connect
    if not _aws_base_available():
        raise ConnectionError(409, "verification_unavailable",
                              "Dora's verification identity is not configured on this server "
                              "(DORA_AWS_ACCESS_KEY_ID / DORA_AWS_SECRET_ACCESS_KEY). The setup is saved; "
                              "verify after the server is configured.")
    import boto3
    creds = cloudauth.assume_role(role_arn, ext, region)
    s = boto3.Session(aws_access_key_id=creds["access_key_id"], aws_secret_access_key=creds["secret_access_key"],
                      aws_session_token=creds["session_token"], region_name=region)
    ident = s.client("sts").get_caller_identity()
    entries = catalogs.selections("aws", a.permissions or [])
    try:
        attached = {p["PolicyArn"] for p in s.client("iam").list_attached_role_policies(
            RoleName=role_arn.split("/")[-1]).get("AttachedPolicies", [])}
        missing = [p for p in _policy_arns(a.permissions or []) if p not in attached]
    except Exception:
        # The identity is verified, but the permission set is not. Say so instead of implying it was checked.
        report = _all_unverified(
            "aws", a.permissions or [], "identity_only", "iam_policy_inspection_failed",
            "The role was assumed, but its attached policies could not be read, so the selected permissions "
            "were not verified.")
        return {"provider_account_id": ident["Account"], "region": region, "permissions_checked": False,
                "permission_verification": report,
                "identity": {"arn": ident["Arn"], "account": ident["Account"]},
                "creds": {"role_arn": role_arn, "external_id": ext, "region": region}}
    if missing:
        raise ConnectionError(409, "permissions_incomplete",
                              "The role is reachable, but these selected policies are not attached: "
                              + ", ".join(x.split("/")[-1] for x in missing))
    report = _permission_report(
        "aws", a.permissions or [], level="attached_policies", checked=[e["key"] for e in entries],
        note="Attached managed policies were confirmed on the role. Effective actions can still be denied by "
             "other policies in the account.")
    return {"provider_account_id": ident["Account"], "region": region,
            "permissions_checked": report["permissions_verified"], "permission_verification": report,
            "identity": {"arn": ident["Arn"], "account": ident["Account"]},
            "creds": {"role_arn": role_arn, "external_id": ext, "region": region}}


GCP_PROBE = {"roles/viewer": "resourcemanager.projects.get", "roles/editor": "compute.instances.list",
             "roles/owner": "resourcemanager.projects.getIamPolicy", "roles/storage.admin": "storage.buckets.list",
             "roles/bigquery.admin": "bigquery.datasets.list", "roles/compute.admin": "compute.instances.list",
             "roles/iam.securityAdmin": "resourcemanager.projects.getIamPolicy",
             "roles/cloudfunctions.admin": "cloudfunctions.functions.list", "roles/run.admin": "run.services.list"}


def _gcp_probe(project: str, token: str, roles) -> tuple[bool, list]:
    import requests
    perms = sorted({GCP_PROBE[r] for r in roles if r in GCP_PROBE})[:20]
    if not perms:
        return False, []
    try:
        r = requests.post(f"https://cloudresourcemanager.googleapis.com/v1/projects/{project}:testIamPermissions",
                          headers={"Authorization": f"Bearer {token}"}, json={"permissions": perms}, timeout=20)
        if r.status_code != 200:
            return False, perms
        got = set(r.json().get("permissions", []))
        return True, [p for p in perms if p not in got]
    except Exception:
        return False, perms


def _gcp_sa_token(info: dict) -> str | None:
    """A short-lived token for a service-account key, used only to probe permissions once."""
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        cr = service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/cloud-platform"])
        cr.refresh(Request())
        return cr.token
    except Exception:
        return None


def _gcp_report(keys, roles, probe_ran: bool, missing_perms: list, reason: str = "") -> dict:
    mapped = [e["key"] for e in catalogs.selections("gcp", keys) if e["identifier"] in GCP_PROBE]
    unmapped = [e["key"] for e in catalogs.selections("gcp", keys) if e["identifier"] not in GCP_PROBE]
    if not probe_ran:
        return _all_unverified("gcp", keys, "identity_only", reason or "permission_probe_failed",
                               "The identity was verified, but the selected roles were not probed.")
    note = "testIamPermissions was used on a representative permission for each selected role."
    if unmapped:
        note += " Roles without a probe mapping were not checked."
    return _permission_report("gcp", keys, level="iam_permissions", checked=mapped, unverified=unmapped,
                              reason="no_probe_for_selected_roles" if unmapped else "", note=note)


def _verify_gcp(a: models.CloudAccount, values: dict) -> dict:
    keys = a.permissions or []
    roles = [e["identifier"] for e in catalogs.selections("gcp", keys)]
    project = _clean(values.get("project_id")) or (a.scope or {}).get("project_id", "")
    token = _clean(values.get("access_token"))
    if a.connection_method == "fast":
        raw = _clean(values.get("service_account_json"))
        if not raw:
            raise ConnectionError(422, "credentials_required", "Paste the service account key JSON to verify this connection.")
        from . import gcp_cloud
        try:
            info = json.loads(raw)
            ident = gcp_cloud.validate({"service_account_info": info})
        except Exception as e:
            raise ConnectionError(409, "verification_failed", f"Google Cloud rejected that key: {type(e).__name__}.")
        project = ident["project_id"]
        token = _gcp_sa_token(info)
        probe_ran, missing = _gcp_probe(project, token, roles) if token else (False, [])
        missing_roles = [r for r in roles if GCP_PROBE.get(r) in set(missing)]
        if probe_ran and missing_roles:
            raise ConnectionError(409, "permissions_incomplete",
                                  "The service account is valid but these selected roles are not granted: "
                                  + ", ".join(missing_roles[:6]))
        report = _gcp_report(keys, roles, probe_ran, missing)
        return {"provider_account_id": project, "region": "global",
                "permissions_checked": report["permissions_verified"], "permission_verification": report,
                "identity": {"project_id": project, "service_account": ident["client_email"]},
                "creds": {"service_account_info": info},
                "note": "The key was validated against Google Cloud and is stored encrypted for this connection."}
    if not project:
        raise ConnectionError(422, "project_required", "Enter the project ID (or organization/folder scope).")
    if not token:
        raise ConnectionError(409, "verification_unavailable",
                              "Secure Connect verifies with a one-time access token and stores no key. "
                              "Run `gcloud auth print-access-token` and paste it in the verification field.")
    checked, missing = _gcp_probe(project, token, roles)
    missing_roles = [r for r in roles if GCP_PROBE.get(r) in set(missing)]
    if checked and missing_roles:
        raise ConnectionError(409, "permissions_incomplete",
                              "The identity can reach the project but these selected roles are not granted: "
                              + ", ".join(missing_roles[:6]))
    report = _gcp_report(keys, roles, checked, missing)
    return {"provider_account_id": project, "region": "global", "permissions_checked": report["permissions_verified"],
            "permission_verification": report,
            "identity": {"project_id": project, "service_account": _clean(values.get("service_account")),
                         "federation": a.connection_method},
            "creds": {"project_id": project, "federated": True, "service_account": _clean(values.get("service_account"))},
            "note": "Verified with a one-time token; no service-account key was stored."}


def _azure_token(tenant: str, client: str, secret: str) -> str:
    import requests
    r = requests.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data={
        "client_id": client, "client_secret": secret, "grant_type": "client_credentials",
        "scope": "https://management.azure.com/.default"}, timeout=20)
    if r.status_code != 200:
        raise ConnectionError(409, "verification_failed", "Microsoft Entra rejected those credentials.")
    return r.json()["access_token"]


def _azure_role_assignments(token: str, sub: str) -> tuple[bool, set, str]:
    """Read the subscription's role assignments. Presence of a role definition is checked; the assignment target is not."""
    import requests
    try:
        r = requests.get(
            f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.Authorization/roleAssignments",
            params={"api-version": "2022-04-01"}, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        if r.status_code != 200:
            return False, set(), f"role_assignment_read_failed_{r.status_code}"
        ids = {str((x.get("properties") or {}).get("roleDefinitionId", "")).rstrip("/").split("/")[-1].lower()
               for x in r.json().get("value", [])}
        return True, ids, ""
    except Exception as e:
        return False, set(), f"role_assignment_read_failed_{type(e).__name__}"


def _verify_azure(a: models.CloudAccount, values: dict) -> dict:
    import requests
    tenant = _clean(values.get("tenant_id")) or (a.scope or {}).get("tenant_id", "")
    sub = _clean(values.get("subscription_id")) or (a.scope or {}).get("subscription_id", "")
    client = _clean(values.get("client_id"))
    secret = _clean(values.get("client_secret"))
    token = _clean(values.get("access_token"))
    if a.connection_method == "fast":
        if not (tenant and client and secret and sub):
            raise ConnectionError(422, "credentials_required", "Enter the tenant, application ID, secret and subscription.")
        token = _azure_token(tenant, client, secret)
        creds = {"tenant_id": tenant, "client_id": client, "client_secret": secret, "subscription_id": sub}
    else:
        if not (tenant and sub):
            raise ConnectionError(422, "scope_required", "Enter the tenant and subscription (or the delegated scope).")
        if not token:
            raise ConnectionError(409, "verification_unavailable",
                                  "Federated connections verify with a one-time access token and store no secret. "
                                  "Run `az account get-access-token` and paste it in the verification field.")
        creds = {"tenant_id": tenant, "client_id": client, "subscription_id": sub, "federated": True}
    r = requests.get(f"https://management.azure.com/subscriptions/{sub}?api-version=2022-12-01",
                     headers={"Authorization": f"Bearer {token}"}, timeout=20)
    if r.status_code != 200:
        raise ConnectionError(409, "verification_failed", "Azure did not allow reading that subscription with this identity.")
    data = r.json()
    entries = catalogs.selections("azure", a.permissions or [])
    listed, assigned, reason = _azure_role_assignments(token, sub)
    if listed:
        found = [e["key"] for e in entries if e["identifier"].lower() in assigned]
        missing = [e for e in entries if e["identifier"].lower() not in assigned]
        report = _permission_report(
            "azure", a.permissions or [], level="role_assignments", checked=found,
            unverified=[e["key"] for e in missing], verified=False,
            reason="role_not_assigned_at_subscription" if missing else "assignment_principal_not_verified",
            note="Role assignments at the subscription scope were read. Dora does not verify that each assignment "
                 "targets this service principal, and assignments inherited from a management group are not listed.")
    else:
        report = _all_unverified("azure", a.permissions or [], "identity_only", reason,
                                 "The subscription is readable, but its role assignments could not be read, so the "
                                 "selected roles were not verified.")
    return {"provider_account_id": sub, "region": "global",
            "permissions_checked": report["permissions_verified"], "permission_verification": report,
            "identity": {"subscription": data.get("displayName", ""), "subscription_id": sub,
                         "tenant_id": tenant, "state": data.get("state", "")},
            "creds": creds}


def verify(db, user, a: models.CloudAccount, values: dict | None = None, request=None) -> dict:
    values = dict(values or {})
    if not user.email_verified:
        raise ConnectionError(403, "email_not_verified", "Verify your email before connecting a cloud account.")
    contexts.require(db, user, "connect_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if not _owner_allowed(db, user, a):
        raise ConnectionError(404, "connection_not_found", "That connection was not found.")
    # Policies can change after the draft was created: a workspace or organization that no longer allows this
    # provider must not be able to finish verifying it.
    if not contexts.provider_allowed(db, a.org_id, a.provider, a.workspace_id):
        raise ConnectionError(403, "provider_not_allowed",
                              "This organization or workspace does not allow that cloud provider any more.")
    if state_of(a) == "revoked":
        raise ConnectionError(409, "revoked", "This connection was revoked. Create a new connection instead.")
    try:
        result = ({"aws": _verify_aws, "gcp": _verify_gcp, "azure": _verify_azure}[a.provider])(a, values)
    except ConnectionError as e:
        a.connection_state = "needs_attention"
        a.last_checked = models.now()
        models.audit(db, a.org_id, user.id, "cloud.verification_failed", account_id=a.id, provider=a.provider,
                     code=e.code, reason=e.message[:200])
        db.commit()
        raise
    from .security import encrypt_json
    a.creds_enc = encrypt_json(result["creds"])
    a.provider_account_id = result.get("provider_account_id", "")
    a.region = result.get("region") or a.region
    a.connection_state = "connected"
    a.verified_at = models.now()
    a.last_checked = a.verified_at
    a.verified_identity = result.get("identity") or {}
    meta = dict(a.connection_meta or {})
    meta.update({k: v for k, v in values.items() if k in ("role_arn", "project_id", "scope_type", "scope_id",
                                                          "service_account", "project_number") and v})
    report = result.get("permission_verification") or _all_unverified(
        a.provider, a.permissions or [], "identity_only", "not_reported",
        "This verification path did not report on permissions.")
    meta["permissions_checked"] = bool(report["permissions_verified"])
    meta["permissions_verified"] = bool(report["permissions_verified"])
    meta["permission_verification"] = report
    meta["verified_with"] = "provider_api"
    if result.get("note"):
        meta["verification_note"] = result["note"]
    a.connection_meta = meta
    a.permission_meta = {**(a.permission_meta or {}), "verification": report}
    scope = dict(a.scope or {})
    if result.get("accounts"):
        scope["accounts"] = [r["account"] for r in result["accounts"]]
        scope["account_results"] = result["accounts"]
        scope["group_only"] = True
    a.scope = scope
    models.audit(db, a.org_id, user.id, "cloud.connected", account_id=a.id, provider=a.provider,
                 account=a.provider_account_id, method=a.connection_method,
                 permissions_verified=bool(report["permissions_verified"]))
    db.commit()
    if result.get("group"):
        _materialize_children(db, user, a, result)
    return _public_account(a)


def _materialize_children(db, user, parent: models.CloudAccount, result: dict):
    """An organization connection is not one undifferentiated account: each verified account gets its own entry."""
    from .security import encrypt_json
    made = []
    for row in result.get("accounts", []):
        if not row.get("ok"):
            continue
        acc = row["account"]
        child = (db.query(models.CloudAccount).filter_by(org_id=parent.org_id, provider=parent.provider,
                                                         provider_account_id=acc, status="active").first())
        if child is None:
            child = models.CloudAccount(org_id=parent.org_id, provider=parent.provider,
                                         name=f"{parent.name} · {acc}"[:100], region=parent.region,
                                         provider_account_id=acc, owner_user_id=parent.owner_user_id, shared=True,
                                         connection_method=parent.connection_method, connection_state="connected",
                                         permissions=parent.permissions, permission_summary=parent.permission_summary,
                                         permission_meta=parent.permission_meta, status="active")
            db.add(child)
        child.creds_enc = encrypt_json({"role_arn": row["role_arn"],
                                        "external_id": (parent.connection_meta or {}).get("external_id", ""),
                                        "region": parent.region})
        child.verified_at = models.now()
        child.verified_identity = {"account": acc, "role_arn": row["role_arn"], "organization_connection": parent.id}
        child.connection_meta = {"organization_connection": parent.id, "link": row["role_arn"],
                                 "external_id": (parent.connection_meta or {}).get("external_id", "")}
        child.scope = {"organization_connection": parent.id, "account_id": acc}
        made.append(child)
    db.commit()
    return made


def disconnect(db, user, a: models.CloudAccount) -> dict:
    """Stop using the connection. The cloud-side role/trust is untouched and the UI says so."""
    contexts.require(db, user, "connect_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if not _owner_allowed(db, user, a):
        raise ConnectionError(404, "connection_not_found", "That connection was not found.")
    a.connection_state = "disconnected"
    models.audit(db, a.org_id, user.id, "cloud.disconnected", account_id=a.id, provider=a.provider)
    db.commit()
    child = db.query(models.CloudAccount).filter_by(status="active").filter(
        models.CloudAccount.org_id == a.org_id).all()
    for c in child:
        if (c.scope or {}).get("organization_connection") == a.id:
            c.connection_state = "disconnected"
    db.commit()
    return {"ok": True, "state": "disconnected", "cloud_side": _cleanup_hint(a)}


def revoke(db, user, a: models.CloudAccount) -> dict:
    """Invalidate the access mechanism Dora holds. Never claims cloud-side removal that did not happen."""
    contexts.require(db, user, "connect_cloud", org=a.org_id, workspace_id=a.workspace_id)
    if not _owner_allowed(db, user, a):
        raise ConnectionError(404, "connection_not_found", "That connection was not found.")
    a.creds_enc = None
    a.status = "revoked"
    a.connection_state = "revoked"
    for c in db.query(models.CloudAccount).filter_by(org_id=a.org_id, status="active").all():
        if (c.scope or {}).get("organization_connection") == a.id:
            c.creds_enc = None
            c.status = "revoked"
            c.connection_state = "revoked"
    models.audit(db, a.org_id, user.id, "cloud.revoked", account_id=a.id, provider=a.provider)
    db.commit()
    return {"ok": True, "state": "revoked", "cloud_side": _cleanup_hint(a)}


def _cleanup_hint(a: models.CloudAccount) -> str:
    if a.provider == "aws":
        return ("Dora deleted its stored access. The IAM role and trust policy still exist in AWS: delete the "
                "CloudFormation stack (or the DoraOrganizationRole role) to remove them.")
    if a.provider == "gcp":
        return ("Dora deleted its stored access. Remove the service account's role bindings, or delete the service "
                "account, in Google Cloud IAM to remove the access completely.")
    return ("Dora deleted its stored access. Remove the app registration, federated credential and role "
            "assignments (or the Lighthouse delegation) in Azure to remove the access completely.")


def create(db, user, *, provider: str, method: str, name: str, permissions, region: str = "", scope=None,
           values=None, request=None, accept_terms: bool = False) -> models.CloudAccount:
    """Build a connection draft. Never verified, never usable, until verify() succeeds."""
    if provider not in catalogs.PROVIDER_INFO:
        raise ConnectionError(422, "unknown_provider", "Choose AWS, Google Cloud or Azure.")
    if method not in ("fast", "secure", "organization"):
        raise ConnectionError(422, "unknown_method", "Choose Fast, Secure or Organization Connect.")
    workspace_id = (scope or {}).get("workspace_id")
    if not contexts.provider_allowed(db, user.org_id, provider, workspace_id):
        raise ConnectionError(403, "provider_not_allowed",
                              "This organization or workspace does not allow that cloud provider.")
    contexts.require(db, user, "connect_cloud", workspace_id=workspace_id)
    if not user.email_verified:
        raise ConnectionError(403, "email_not_verified", "Verify your email before connecting a cloud account.")
    p = contexts.policies(db, user.org_id, workspace_id)
    if provider == "azure" and not p["allow_data_plane_permissions"]:
        permissions = [k for k in (permissions or []) if catalogs.INDEX["azure"].get(k, {}).get("plane") != "data"]
    try:
        entries = catalogs.selections(provider, permissions)
    except ValueError as e:
        raise ConnectionError(422, "invalid_permission", str(e))
    if not entries:
        raise ConnectionError(422, "no_permissions", "Select at least one permission.")
    summary = catalogs.summary(provider, permissions)
    elevated = summary["elevated"]
    need_ack = bool(elevated and p["require_terms_for_elevated"])
    cfg = catalogs.config_hash(provider, permissions) if need_ack else None
    if need_ack:
        already = terms.accepted(db, user, org_id=user.org_id, scope="elevated_cloud_access",
                                 permission_config_hash=cfg)
        if not accept_terms and not already:
            raise ConnectionError(400, "terms_required",
                                  "You selected broad administrative permissions. Accept the Terms & Conditions and "
                                  "confirm the permissions you are granting before creating this connection.")
    scope = dict(scope or {})
    if provider == "gcp":
        scope.setdefault("project_id", _clean((values or {}).get("project_id")))
    if provider == "azure":
        scope.setdefault("subscription_id", _clean((values or {}).get("subscription_id")))
        scope.setdefault("tenant_id", _clean((values or {}).get("tenant_id")))
    if provider == "aws":
        scope.setdefault("accounts", [s.strip() for s in _clean((values or {}).get("accounts")).split(",") if s.strip()])
    meta = {"external_id": external_id(), "role_name": "DoraConnection"}
    if provider == "gcp":
        meta["service_account"] = _clean((values or {}).get("service_account"))
        meta["pool"] = "dora-pool"
        meta["provider"] = "dora-provider"
        meta["project_number"] = _clean((values or {}).get("project_number"))
        if _clean((values or {}).get("scope_type")):
            scope["scope_type"] = _clean(values.get("scope_type"))
        if _clean((values or {}).get("scope_id")):
            scope["scope_id"] = _clean(values.get("scope_id"))
    if provider == "azure":
        meta["managing_tenant_id"] = _clean((values or {}).get("managing_tenant_id")) or settings.dora_azure_tenant_id
    a = models.CloudAccount(org_id=user.org_id, provider=provider, name=name.strip()[:100], region=region or
                            ("us-east-1" if provider == "aws" else "global"),
                            provider_account_id="", creds_enc=None, owner_user_id=user.id, shared=True,
                            connection_method=method, connection_state="connecting", permissions=[e["key"] for e in entries],
                            permission_summary=summary["text"], permission_meta=summary, connection_meta=meta,
                            scope=scope, workspace_id=scope.get("workspace_id"), status="active")
    db.add(a)
    db.flush()
    if need_ack:
        org_obj = db.get(models.Org, user.org_id)
        acc = terms.record(db, user, org_id=user.org_id, context_type=(
            "organization" if org_obj and not org_obj.is_personal else "personal"),
            event="elevated_cloud_access", scope="elevated_cloud_access", connection_id=a.id,
            permission_config_hash=cfg, request=request)
        a.terms_acceptance_id = acc.id
    models.audit(db, user.org_id, user.id, "cloud.connection_started", account_id=a.id, provider=provider,
                 method=method, policies=[e["key"] for e in entries], elevated=elevated)
    db.commit()
    return a
