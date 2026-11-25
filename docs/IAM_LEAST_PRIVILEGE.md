# Least-privilege cloud permissions

Recommendation: give Dora **two** identities per account. Start with read-only only. Add the narrow write identity
later, per environment, once you trust the approval flow. These templates list what the current code calls; they
were derived by reading `app/aws.py`, `app/actions.py`, `app/azure_cloud.py` and `app/gcp_cloud.py`, and have
**not** been validated against real accounts (requires real-cloud validation, see `TESTING_AND_EVALUATION.md`).

## AWS

Read-only (discovery and findings):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "DoraInventoryRead", "Effect": "Allow", "Resource": "*",
     "Action": [
       "s3:ListAllMyBuckets", "s3:GetBucketPublicAccessBlock", "s3:GetEncryptionConfiguration",
       "s3:GetBucketVersioning",
       "ec2:DescribeInstances", "ec2:DescribeSecurityGroups",
       "sts:GetCallerIdentity"
     ]}
  ]
}
```

Narrow write for the v1 remediation action (`s3_block_public_access`, and re-applying prior settings), scoped to buckets you
choose:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "DoraS3PublicAccessBlock", "Effect": "Allow",
     "Action": ["s3:PutBucketPublicAccessBlock", "s3:GetBucketPublicAccessBlock"],
     "Resource": "arn:aws:s3:::YOUR-BUCKET-PREFIX-*"}
  ]
}
```

Other existing actions and OpenTofu applies need permissions for the resources they manage. Grant those per
environment, never `AdministratorAccess`, and prefer a role assumed with an external ID over long-lived keys.
Alternative for broad read: AWS managed `SecurityAudit` or `ReadOnlyAccess` (broader than Dora needs).

## Azure

Read-only: built-in **Reader** role at subscription or resource-group scope covers resource groups, storage
accounts, VMs and NSGs as listed by the inspector. Write for existing actions: a custom role limited to the
specific `Microsoft.Storage/storageAccounts/write` or `Microsoft.Network/networkSecurityGroups/*` operations you
plan to approve, scoped to a resource group. Use a service principal with a certificate or federated credential.

## GCP

Read-only: `roles/viewer` is broad; narrower: `roles/storage.objectViewer` is **not** enough for bucket
metadata, use a custom role with `storage.buckets.list`, `storage.buckets.get`, `compute.instances.list`,
`compute.firewalls.list`, `compute.zones.list`. Write: custom role per action, scoped to the project, using a
dedicated service account with short-lived credentials (workload identity federation where possible).

## Kubernetes

Not supported by Dora v1 (out of scope). No kubeconfig should be given to Dora.
