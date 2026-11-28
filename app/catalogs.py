"""Provider-specific permission catalogs (spec PART 4, 5, 6).

One catalog per provider, grouped by service category (never alphabetically). A catalog entry is one permission
configuration Dora can actually offer: an AWS managed policy, a Google Cloud predefined role, or an Azure built-in
role. Entries carry a risk level (read / write / admin) and an `elevated` flag for broad administrative access, which
is what triggers the Terms & Conditions acknowledgement before a connection can be created.

The rest of the product (connection setup, summaries, approvals) reads this module and never hard-codes a provider's
terminology anywhere else. Adding a new service means adding an entry here.
"""

CATALOG_VERSION = "2026-11-26"

RISK_LABELS = {"read": "View only", "write": "Can modify resources", "admin": "Administrative access"}

CATEGORY_LABELS = [
    ("01", "Administration", "Broad administrative permissions and account-wide access."),
    ("02", "Compute", "Virtual machines, serverless functions and compute services."),
    ("03", "Storage", "Object, block and file storage and backup."),
    ("04", "Databases", "Managed relational, NoSQL and data warehouse services."),
    ("05", "Networking", "Networks, DNS, load balancing and content delivery."),
    ("06", "Application Integration", "Queues, topics, events and messaging."),
    ("07", "Containers", "Container registries, orchestration and cluster infrastructure."),
    ("08", "Security and Identity", "Identity, access, secrets, certificates and security services."),
    ("09", "Monitoring and Observability", "Metrics, logs, alarms and application monitoring."),
    ("10", "Management and Governance", "Infrastructure as code, tags, inventory and organization controls."),
    ("11", "Analytics", "Analytics engines, ETL, streaming and data processing."),
    ("12", "AI and Machine Learning", "Model training, hosted models and AI services."),
    ("13", "Developer Tools", "Build, test, deploy and release tooling."),
    ("14", "Cost and Billing", "Cost visibility, budgets, billing and usage reports."),
    ("15", "Other Services", "Supported services that do not fit the primary categories."),
]

# (policy name, description, risk, elevated)
_AWS = {
    "01": [
        ("AdministratorAccess", "Full access to every AWS service and resource. Broadest possible permission.", "admin", True),
        ("PowerUserAccess", "Full access to all services except IAM and Organizations management.", "admin", True),
        ("ReadOnlyAccess", "Read-only access to all AWS services and resources.", "read", False),
    ],
    "02": [
        ("AmazonEC2FullAccess", "Create, modify and terminate EC2 instances, volumes and related resources.", "write", False),
        ("AmazonEC2ReadOnlyAccess", "View EC2 instances, images, volumes and security groups.", "read", False),
        ("AWSLambda_FullAccess", "Create, update, invoke and delete Lambda functions.", "write", False),
        ("AWSLambda_ReadOnlyAccess", "View Lambda functions, versions and configurations.", "read", False),
        ("AWSElasticBeanstalkFullAccess", "Manage Elastic Beanstalk applications and environments.", "write", False),
    ],
    "03": [
        ("AmazonS3FullAccess", "Create, read, modify and delete S3 buckets and objects.", "write", False),
        ("AmazonS3ReadOnlyAccess", "List buckets and read objects. Cannot change anything.", "read", False),
        ("AmazonElasticFileSystemFullAccess", "Manage EFS file systems, mounts and access points.", "write", False),
        ("AmazonElasticFileSystemReadOnlyAccess", "View EFS file systems and mount targets.", "read", False),
        ("AWSBackupFullAccess", "Manage backup plans, vaults, jobs and restores.", "write", False),
    ],
    "04": [
        ("AmazonRDSFullAccess", "Create and manage RDS databases, snapshots and parameter groups.", "write", False),
        ("AmazonRDSReadOnlyAccess", "View RDS instances, clusters and snapshots.", "read", False),
        ("AmazonDynamoDBFullAccess", "Create and manage DynamoDB tables, indexes and data.", "write", False),
        ("AmazonDynamoDBReadOnlyAccess", "Read DynamoDB tables and metadata.", "read", False),
        ("AmazonRedshiftFullAccess", "Manage Redshift clusters, snapshots and data warehouse resources.", "write", False),
        ("AmazonElastiCacheFullAccess", "Manage ElastiCache clusters and replication groups.", "write", False),
    ],
    "05": [
        ("AmazonVPCFullAccess", "Manage VPCs, subnets, route tables, gateways and security groups.", "write", False),
        ("AmazonVPCReadOnlyAccess", "View VPC networking configuration.", "read", False),
        ("AmazonRoute53FullAccess", "Manage hosted zones, DNS records and health checks.", "write", False),
        ("AmazonRoute53ReadOnlyAccess", "View hosted zones and DNS records.", "read", False),
        ("ElasticLoadBalancingFullAccess", "Manage load balancers, target groups and listeners.", "write", False),
        ("CloudFrontFullAccess", "Manage CloudFront distributions, origins and invalidation.", "write", False),
    ],
    "06": [
        ("AmazonSQSFullAccess", "Create and manage queues and messages.", "write", False),
        ("AmazonSNSFullAccess", "Create and manage topics, subscriptions and publishes.", "write", False),
        ("AmazonEventBridgeFullAccess", "Manage event buses, rules and schedules.", "write", False),
        ("AmazonMQFullAccess", "Manage Amazon MQ brokers and configurations.", "write", False),
    ],
    "07": [
        ("AmazonECS_FullAccess", "Manage ECS clusters, services, tasks and task definitions.", "write", False),
        ("AmazonEKSClusterPolicy", "Cluster-role permissions EKS needs; it does not let Dora create or manage clusters on its own.", "read", False),
        ("AmazonEC2ContainerRegistryFullAccess", "Push, pull and manage container images in ECR.", "write", False),
        ("AmazonEC2ContainerRegistryReadOnly", "Pull container images from ECR.", "read", False),
    ],
    "08": [
        ("IAMFullAccess", "Create and manage IAM users, roles, policies and credentials.", "admin", True),
        ("IAMReadOnlyAccess", "View IAM users, roles, groups and policies.", "read", False),
        ("AmazonGuardDutyFullAccess", "Manage GuardDuty detectors, findings and filters.", "write", False),
        ("AWSConfigFullAccess", "Manage AWS Config rules, recorders and compliance.", "write", False),
        ("SecretsManagerReadWrite", "Create and manage secrets stored in Secrets Manager.", "write", False),
        ("AWSCertificateManagerFullAccess", "Request and manage TLS certificates in ACM.", "write", False),
    ],
    "09": [
        ("CloudWatchFullAccess", "Manage metrics, dashboards, alarms and CloudWatch resources.", "write", False),
        ("CloudWatchReadOnlyAccess", "View metrics, dashboards and alarms.", "read", False),
        ("CloudWatchLogsFullAccess", "Create and manage log groups, streams and subscriptions.", "write", False),
        ("CloudWatchLogsReadOnlyAccess", "View logs and log groups.", "read", False),
    ],
    "10": [
        ("AWSCloudFormationFullAccess", "Create and manage CloudFormation stacks and templates.", "write", False),
        ("AWSCloudFormationReadOnlyAccess", "View CloudFormation stacks and templates.", "read", False),
        ("AmazonSSMFullAccess", "Manage Systems Manager documents, parameters and sessions.", "write", False),
        ("ResourceGroupsandTagEditorFullAccess", "Manage resource groups and tags.", "write", False),
        ("AWSOrganizationsFullAccess", "Manage AWS Organizations, accounts and organizational units.", "admin", True),
    ],
    "11": [
        ("AmazonAthenaFullAccess", "Run queries in Athena and manage workgroups and data catalogs.", "write", False),
        ("AWSGlueConsoleFullAccess", "Manage Glue jobs, crawlers and data catalogs.", "write", False),
        ("AmazonKinesisFullAccess", "Manage Kinesis streams, firehose and analytics.", "write", False),
        ("AmazonEMRFullAccessPolicy_v2", "Manage EMR clusters and jobs.", "write", False),
    ],
    "12": [
        ("AmazonSageMakerFullAccess", "Manage SageMaker notebooks, training jobs and endpoints.", "write", False),
        ("AmazonBedrockFullAccess", "Manage Bedrock models, agents, knowledge bases and invocations.", "write", False),
        ("ComprehendFullAccess", "Use Amazon Comprehend natural language services.", "write", False),
    ],
    "13": [
        ("AWSCodeCommitFullAccess", "Manage CodeCommit repositories and branches.", "write", False),
        ("AWSCodeBuildAdminAccess", "Manage CodeBuild projects and builds.", "write", False),
        ("AWSCodeDeployFullAccess", "Manage CodeDeploy applications and deployments.", "write", False),
        ("AWSCodePipeline_FullAccess", "Manage CodePipeline pipelines and executions.", "write", False),
    ],
    "14": [
        ("AWSBillingReadOnlyAccess", "View billing information and cost summaries.", "read", False),
        ("AWSAccountUsageReportAccess", "View AWS account usage reports.", "read", False),
        ("AWSPriceListServiceFullAccess", "Query AWS Price List service data.", "read", False),
    ],
    "15": [
        ("AWSSupportAccess", "Open and manage AWS Support cases.", "write", False),
        ("AmazonConnectFullAccess", "Manage Amazon Connect instances and contact flows.", "write", False),
        ("AmazonWorkSpacesAdmin", "Manage WorkSpaces directories and desktops.", "write", False),
        ("AWSMarketplaceFullAccess", "Manage AWS Marketplace subscriptions.", "write", False),
    ],
}

# (role id, description, risk, elevated)
_GCP = {
    "01": [("roles/owner", "Full control of all resources in the project or organization.", "admin", True),
           ("roles/editor", "Create and modify most resources; cannot manage IAM policy.", "admin", True),
           ("roles/viewer", "View resources. Cannot change anything.", "read", False)],
    "02": [("roles/compute.admin", "Full control of Compute Engine resources.", "write", False),
           ("roles/compute.instanceAdmin.v1", "Manage VM instances and instance groups.", "write", False),
           ("roles/compute.viewer", "View Compute Engine resources.", "read", False),
           ("roles/appengine.deployer", "Deploy App Engine versions.", "write", False)],
    "03": [("roles/storage.admin", "Full control of Cloud Storage buckets and objects.", "write", False),
           ("roles/storage.objectAdmin", "Read, write and delete objects.", "write", False),
           ("roles/storage.objectViewer", "View and download objects.", "read", False)],
    "04": [("roles/cloudsql.admin", "Full control of Cloud SQL instances.", "write", False),
           ("roles/cloudsql.viewer", "View Cloud SQL instances.", "read", False),
           ("roles/spanner.admin", "Manage Spanner instances and databases.", "write", False),
           ("roles/datastore.user", "Read and write Firestore/Datastore data.", "write", False)],
    "05": [("roles/compute.networkAdmin", "Manage VPC networks, subnets, firewalls and routes.", "write", False),
           ("roles/dns.admin", "Manage Cloud DNS zones and records.", "write", False),
           ("roles/compute.loadBalancerAdmin", "Manage load balancers and backend services.", "write", False)],
    "06": [("roles/cloudfunctions.admin", "Manage Cloud Functions and their IAM policy.", "write", False),
           ("roles/run.admin", "Manage Cloud Run services and jobs.", "write", False)],
    "07": [("roles/container.admin", "Full control of GKE clusters and workloads.", "write", False),
           ("roles/artifactregistry.admin", "Manage Artifact Registry repositories and images.", "write", False),
           ("roles/artifactregistry.reader", "Read Artifact Registry repositories and images.", "read", False)],
    "08": [("roles/iam.securityAdmin", "Manage IAM policies and roles across the scope.", "admin", True),
           ("roles/iam.serviceAccountAdmin", "Create and manage service accounts and keys.", "admin", False),
           ("roles/iam.serviceAccountUser", "Act as a service account (impersonation/attachment).", "write", False),
           ("roles/iam.roleViewer", "View IAM roles and permissions.", "read", False)],
    "09": [("roles/monitoring.admin", "Manage monitoring dashboards, alerts and uptime checks.", "write", False),
           ("roles/monitoring.viewer", "View monitoring data.", "read", False),
           ("roles/logging.admin", "Manage logs, sinks and exclusions.", "write", False),
           ("roles/logging.viewer", "View logs.", "read", False)],
    "10": [("roles/resourcemanager.projectIamAdmin", "Manage IAM policy on projects.", "admin", True),
           ("roles/resourcemanager.folderAdmin", "Manage folders and their IAM policy.", "admin", False),
           ("roles/orgpolicy.policyAdmin", "Manage organization policies.", "admin", False)],
    "11": [("roles/bigquery.admin", "Full control of BigQuery datasets, tables and jobs.", "write", False),
           ("roles/bigquery.dataViewer", "View BigQuery datasets and tables.", "read", False),
           ("roles/dataflow.admin", "Manage Dataflow jobs and templates.", "write", False)],
    "12": [("roles/aiplatform.admin", "Manage Vertex AI resources and models.", "write", False),
           ("roles/aiplatform.user", "Use Vertex AI models and endpoints.", "write", False)],
    "13": [("roles/cloudbuild.builds.editor", "Run and manage Cloud Build builds.", "write", False),
           ("roles/clouddeploy.admin", "Manage Cloud Deploy pipelines and releases.", "write", False)],
    "14": [("roles/billing.viewer", "View billing accounts, budgets and costs.", "read", False),
           ("roles/billing.admin", "Manage billing accounts and budgets.", "admin", False)],
    "15": [("roles/secretmanager.admin", "Manage Secret Manager secrets, versions and their IAM policy (can grant access).", "admin", False),
           ("roles/cloudkms.admin", "Manage Cloud KMS keys and their IAM policy (can grant decryption access).", "admin", False),
           ("roles/pubsub.admin", "Manage Pub/Sub topics and subscriptions.", "write", False),
           ("roles/cloudtasks.admin", "Manage Cloud Tasks queues and tasks.", "write", False)],
}

# (role name, role definition id, description, risk, elevated, plane)
_AZURE = {
    "01": [("Owner", "8e3af657-a8ff-443c-a75c-2fe8c4bcb635", "Full access including managing access for others.", "admin", True, "management"),
           ("Contributor", "b24988ac-6180-42a0-ab88-20f7382dd24c", "Create and manage all resource types; cannot grant access.", "admin", True, "management"),
           ("Reader", "acdd72a7-3385-48ef-bd42-f606fba81ae7", "View resources. Cannot change anything.", "read", False, "management")],
    "02": [("Virtual Machine Contributor", "9980e02c-c2be-4d73-94e8-173b1dc7cf3c", "Manage virtual machines and their disks.", "write", False, "management")],
    "03": [("Storage Account Contributor", "17d1049b-9a84-46fb-8f53-869881c3d3ab", "Manage storage accounts (management plane).", "write", False, "management"),
           ("Storage Blob Data Contributor", "ba92f5b4-2d11-453d-a403-e96b0029c9fe", "Read, write and delete blob data.", "write", False, "data"),
           ("Storage Blob Data Reader", "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1", "Read blob data.", "read", False, "data")],
    "04": [("SQL DB Contributor", "9b7fa17d-e63e-47b0-bb0a-15c516ac86ec", "Manage SQL databases and servers (not access).", "write", False, "management"),
           ("Cosmos DB Operator", "230815da-be43-4aae-9cb4-875f7bd000aa", "Manage Cosmos DB accounts and data.", "write", False, "management"),
           ("Cosmos DB Account Reader Role", "fbdf93bf-df7d-467e-a4d2-9458aa1360c8", "View Cosmos DB accounts and keys metadata.", "read", False, "management")],
    "05": [("Network Contributor", "4d97b98b-1d4f-4787-a291-c67834d212e7", "Manage networks, NSGs and load balancers.", "write", False, "management"),
           ("DNS Zone Contributor", "befefa01-2a29-4197-83a8-272ff33ce314", "Manage DNS zones and record sets.", "write", False, "management")],
    "06": [("Website Contributor", "de139f84-1756-47ae-9be6-808fbbe84772", "Manage Function Apps and App Service sites.", "write", False, "management")],
    "07": [("Azure Kubernetes Service Cluster Admin Role", "0ab0b1a8-8aac-4efd-b8c2-3ee1fb270be8", "Full control of AKS clusters and workloads.", "admin", False, "management"),
           ("AcrPush", "8311e382-0749-4cb8-b61a-304f252e45ec", "Push and pull container images.", "write", False, "data"),
           ("AcrPull", "7f951dda-4ed3-4680-a7ca-43fe172d538d", "Pull container images.", "read", False, "data")],
    "08": [("User Access Administrator", "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9", "Manage user access and role assignments.", "admin", True, "management"),
           ("Role Based Access Control Administrator", "f58310d9-a9f6-439a-9e8d-f62e7b41a168", "Assign roles, with conditions.", "admin", True, "management"),
           ("Security Reader", "39bc4728-0917-49c7-9d2c-d95423bc2eb4", "View security posture and recommendations.", "read", False, "management"),
           ("Key Vault Secrets User", "4633458b-17de-408a-b874-0445c86b69e6", "Read secret contents from Key Vault.", "read", False, "data")],
    "09": [("Monitoring Contributor", "749f88d5-cbae-40b8-bcfc-e573ddc772fa", "Manage monitoring settings, alerts and diagnostics.", "write", False, "management"),
           ("Monitoring Reader", "43d0d8ad-25c7-4714-9337-8ba259a9fe05", "View monitoring data and alerts.", "read", False, "management"),
           ("Log Analytics Reader", "73c42c96-874c-492b-b04d-ab87d138a893", "View Log Analytics workspaces and queries.", "read", False, "management")],
    "10": [("Resource Policy Contributor", "36243c78-bf99-498c-9df9-86d9f8d28608", "Create and manage resource policies.", "write", False, "management"),
           ("Management Group Contributor", "5d58bcaf-24a5-4b20-bdb6-eed9f69fbe4c", "Manage management groups and their contents.", "admin", False, "management")],
    "11": [("Data Factory Contributor", "673868aa-7521-48a0-acc6-0f60742d39f5", "Manage Data Factory pipelines and data flows.", "write", False, "management"),
           ("Azure Event Hubs Data Owner", "f526a384-b230-433a-b45c-95f59c4a2dec", "Full access to Event Hubs data.", "write", False, "data")],
    "12": [("Azure AI Developer", "64702f94-c441-49e6-a78b-ef80e0188fee", "Build and manage Azure AI resources and deployments.", "write", False, "management"),
           ("Cognitive Services Contributor", "25fbc0a9-bd7c-42a3-aa1a-3b75d497ee68", "Manage Cognitive Services accounts.", "write", False, "management")],
    "13": [("Deployment Environments User", "18e40d4e-8d2e-438d-97e1-9528336e149c", "Deploy to deployment environments.", "write", False, "management")],
    "14": [("Cost Management Reader", "72fafb9e-0641-4937-9268-a91bfd8191a3", "View cost data, budgets and recommendations.", "read", False, "management"),
           ("Billing Reader", "fa23ad8b-c56e-40d8-ac0c-ce449e1d2c64", "View billing accounts and invoices.", "read", False, "management")],
    "15": [("Key Vault Contributor", "f25e0fa2-a7c8-4377-a976-54943a77a395", "Manage Key Vaults and their contents.", "write", False, "management"),
           ("Service Bus Data Owner", "090c5cfd-751d-490a-894a-3ce6f1109419", "Full access to Service Bus data.", "write", False, "data")],
}

PROVIDER_INFO = {
    "aws": {"label": "AWS", "scope_word": "account", "identity": "An IAM role assumed by Dora",
            "methods": [{"id": "fast", "name": "Fast Connect", "recommended": True,
                         "summary": "Automated setup with a guided CloudFormation stack and a pre-configured IAM role."},
                        {"id": "secure", "name": "Secure Connect", "recommended": False,
                         "summary": "Federated, keyless access through an OIDC identity provider. No long-lived AWS keys."},
                        {"id": "organization", "name": "Organization Connect", "recommended": False,
                         "summary": "Multi-account access through AWS Organizations and StackSets, scoped to the OUs you choose."}]},
    "gcp": {"label": "Google Cloud", "scope_word": "project", "identity": "A service account used by Dora",
            "methods": [{"id": "fast", "name": "Fast Connect", "recommended": True,
                         "summary": "Guided setup with a dedicated service account and the roles you select."},
                        {"id": "secure", "name": "Secure Connect", "recommended": False,
                         "summary": "Workload Identity Federation. No service-account private key is stored."},
                        {"id": "organization", "name": "Organization Connect", "recommended": False,
                         "summary": "Organization or folder level access across multiple projects."}]},
    "azure": {"label": "Azure", "scope_word": "subscription", "identity": "A service principal used by Dora",
            "methods": [{"id": "fast", "name": "Fast Connect", "recommended": True,
                         "summary": "Guided setup with a Microsoft Entra application and the RBAC roles you select."},
                        {"id": "secure", "name": "Secure Connect", "recommended": False,
                         "summary": "Federated identity credential. No client secret is stored."},
                        {"id": "organization", "name": "Organization Connect", "recommended": False,
                         "summary": "Delegated management across tenants and subscriptions through Azure Lighthouse."}]},
}

BUNDLES = {
    "aws": [
        ("view_only", "View-only audit", ["ReadOnlyAccess"], "Investigate what exists without changing anything."),
        ("static_site", "Static website", ["AmazonS3FullAccess", "CloudFrontFullAccess", "AmazonRoute53FullAccess", "AWSCertificateManagerFullAccess"], "Host a site on S3 + CloudFront with DNS and TLS."),
        ("data_platform", "Data platform", ["AmazonS3FullAccess", "AmazonRDSFullAccess", "AmazonAthenaFullAccess", "AWSGlueConsoleFullAccess"], "Storage, a managed database and analytics."),
        ("containers", "Containers", ["AmazonECS_FullAccess", "AmazonEC2ContainerRegistryFullAccess", "CloudWatchLogsFullAccess"], "Run containers with logs."),
    ],
    "gcp": [
        ("view_only", "View-only audit", ["roles/viewer"], "Investigate what exists without changing anything."),
        ("static_site", "Static website", ["roles/storage.admin", "roles/run.admin", "roles/dns.admin"], "Storage, Cloud Run and DNS."),
        ("data_platform", "Data platform", ["roles/storage.admin", "roles/bigquery.admin", "roles/dataflow.admin"], "Storage, BigQuery and Dataflow."),
    ],
    "azure": [
        ("view_only", "View-only audit", ["Reader"], "Investigate what exists without changing anything."),
        ("web_app", "Web application", ["Website Contributor", "Storage Account Contributor", "DNS Zone Contributor"], "App Service, storage and DNS."),
        ("containers", "Containers", ["AcrPush", "AcrPull", "Monitoring Contributor"], "Container registry and monitoring."),
    ],
}


def _arn(policy: str) -> str:
    return f"arn:aws:iam::aws:policy/{policy}"


def _entries(provider: str):
    """-> list of (category number, key, name, description, risk, elevated, identifier, plane)."""
    out = []
    if provider == "aws":
        for cat, items in _AWS.items():
            for name, desc, risk, elevated in items:
                out.append((cat, name, name, desc, risk, elevated, _arn(name), "management"))
    elif provider == "gcp":
        for cat, items in _GCP.items():
            for role, desc, risk, elevated in items:
                out.append((cat, role, role, desc, risk, elevated, role, "management"))
    elif provider == "azure":
        for cat, items in _AZURE.items():
            for name, rid, desc, risk, elevated, plane in items:
                out.append((cat, name, name, desc, risk, elevated, rid, plane))
    else:
        raise ValueError(f"unknown provider {provider!r}")
    return out


INDEX = {p: {e[1]: {"key": e[1], "name": e[2], "description": e[3], "risk": e[4], "elevated": e[5],
                     "identifier": e[6], "plane": e[7], "category": e[0]} for e in _entries(p)}
         for p in PROVIDER_INFO}


def catalog(provider: str) -> dict:
    """Public catalog for one provider: categories in order, entries only for that provider."""
    if provider not in PROVIDER_INFO:
        raise ValueError(f"unknown provider {provider!r}")
    by_cat: dict[str, list] = {c[0]: [] for c in CATEGORY_LABELS}
    for e in _entries(provider):
        by_cat[e[0]].append({"key": e[1], "name": e[2], "description": e[3], "risk": e[4],
                             "risk_label": RISK_LABELS[e[4]], "elevated": e[5], "identifier": e[6], "plane": e[7]})
    cats = []
    for num, label, desc in CATEGORY_LABELS:
        items = sorted(by_cat[num], key=lambda x: (x["risk"] == "read", x["name"]))
        cats.append({"number": num, "id": f"{provider}-{num}", "name": label, "description": desc, "permissions": items})
    return {"provider": provider, "label": PROVIDER_INFO[provider]["label"], "catalog_version": CATALOG_VERSION,
            "methods": PROVIDER_INFO[provider]["methods"], "identity": PROVIDER_INFO[provider]["identity"],
            "categories": cats,
            "bundles": [{"id": b[0], "name": b[1], "keys": b[2], "description": b[3]} for b in BUNDLES.get(provider, [])],
            "risk_labels": RISK_LABELS}


def selections(provider: str, keys) -> list[dict]:
    """Validate selections and return their entries. Unknown keys are rejected, never silently dropped."""
    idx = INDEX.get(provider)
    if idx is None:
        raise ValueError(f"unknown provider {provider!r}")
    keys = [str(k).strip() for k in (keys or []) if str(k).strip()]
    if len(keys) > 60:
        raise ValueError("Select at most 60 permissions")
    unknown = [k for k in keys if k not in idx]
    if unknown:
        raise ValueError(f"Unknown {PROVIDER_INFO[provider]['label']} permission: {unknown[0]}")
    return [idx[k] for k in dict.fromkeys(keys)]


def is_elevated(provider: str, keys) -> bool:
    return any(e["elevated"] for e in selections(provider, keys))


def _policy_word(n: int) -> str:
    return "policy" if n == 1 else "policies"


def config_hash(provider: str, keys) -> str:
    import hashlib
    import json
    canon = json.dumps({"p": provider, "k": sorted({e["key"] for e in selections(provider, keys)}),
                        "v": CATALOG_VERSION}, sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()


def summary(provider: str, keys) -> dict:
    """A human-readable, accurate summary based on the selected entries (not on what the user clicked).

    It deliberately avoids absolute promises: anything outside the selected policies can still be granted in the
    cloud account itself, so the text says what this configuration covers, not what Dora is unable to see forever.
    """
    entries = selections(provider, keys)
    label = PROVIDER_INFO[provider]["label"]
    cats = {c[0] for c in CATEGORY_LABELS}
    cat_names = {c[0]: c[1] for c in CATEGORY_LABELS}
    services = sorted({cat_names[e["category"]] for e in entries if e["category"] in cats})
    levels = {"read": 0, "write": 0, "admin": 0}
    for e in entries:
        levels[e["risk"]] += 1
    sensitive = [e["name"] for e in entries if e["risk"] == "admin" or e["elevated"]]
    broad = levels["admin"] > 0
    if not entries:
        text = f"No {label} permissions are selected yet."
    else:
        access = []
        if levels["read"]:
            access.append(f"view resources ({levels['read']} {_policy_word(levels['read'])})")
        if levels["write"]:
            access.append(f"create and modify resources ({levels['write']} {_policy_word(levels['write'])})")
        if levels["admin"]:
            access.append(f"administrative operations ({levels['admin']} {_policy_word(levels['admin'])})")
        text = (f"Dora will be able to perform the operations covered by the {len(entries)} selected "
                f"{label} permission{'s' if len(entries) != 1 else ''}: " + ", ".join(access) + ".")
        text += " Services covered: " + ", ".join(services) + "."
        text += (" Billing permissions are not part of this selection. Permissions granted to this identity outside "
                 "Dora still apply to it.")
        if broad:
            text += " This selection is broad: it can change or delete resources across the account."
    return {"provider": provider, "catalog_version": CATALOG_VERSION, "count": len(entries),
            "policies": [{"key": e["key"], "name": e["name"], "risk": e["risk"], "elevated": e["elevated"],
                          "services": cat_names[e["category"]]} for e in entries],
            "services": services, "access_levels": levels, "sensitive": sensitive, "broad": broad,
            "elevated": any(e["elevated"] for e in entries), "text": text}

