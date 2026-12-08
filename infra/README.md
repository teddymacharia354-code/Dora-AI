# Dora infrastructure

For the existing Free Tier host, use the [existing-resource deployment runbook](ec2/free-tier.md).
The managed architecture below is historical reference and is outside that deployment's budget.

Everything below is created by you; Dora only needs the connection details. For local development none of it is
needed: `docker compose up --build -d` starts Postgres for you. S3 is off by default (file uploads report that storage is not
configured and snapshots are stored in Postgres); set the `S3_*` variables to use a bucket.

## 1. RDS Postgres (chats, memories, plans, state, audit)
- Engine PostgreSQL 16, instance `db.t4g.medium` or larger, **Multi-AZ**, storage encrypted (KMS), gp3, autoscaling on.
- Automated backups 14+ days, deletion protection ON, private subnets only, security group allowing 5432 **only** from the
  API and worker security group.
- Create database and user:
  ```sql
  CREATE DATABASE dora;  CREATE USER dora WITH PASSWORD '<strong>';  GRANT ALL ON DATABASE dora TO dora;
  \c dora
  GRANT ALL ON SCHEMA public TO dora;
  CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fast chat/memory search (run as the RDS master user)
  ```
- `DATABASE_URL=postgresql+psycopg2://dora:<password>@<rds-endpoint>:5432/dora?sslmode=require`
- Run the migration once per release: `docker compose run --rm migrate` (= `alembic upgrade head`; includes 0005).

## 2. S3 bucket + KMS key (uploaded files, saved plans, build files, outputs)
```bash
REGION=us-east-1; BUCKET=dora-prod-files-<unique>
KEY_ARN=$(aws kms create-key --description "Dora files" --query KeyMetadata.Arn --output text)
aws kms enable-key-rotation --key-id "$KEY_ARN"
aws s3api create-bucket --bucket $BUCKET --region $REGION        # add --create-bucket-configuration LocationConstraint=$REGION outside us-east-1
aws s3api put-public-access-block --bucket $BUCKET --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket $BUCKET --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket $BUCKET --server-side-encryption-configuration \
 '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms","KMSMasterKeyID":"'$KEY_ARN'"},"BucketKeyEnabled":true}]}'
aws s3api put-bucket-policy --bucket $BUCKET --policy '{"Version":"2012-10-17","Statement":[{"Sid":"TLSOnly","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::'$BUCKET'","arn:aws:s3:::'$BUCKET'/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}'
```
Env: `S3_BUCKET=$BUCKET  S3_REGION=$REGION  S3_KMS_KEY_ID=$KEY_ARN` and leave `S3_ENDPOINT_URL`, `S3_SSE` empty.

## 3. IAM role for the API and worker hosts (attach to the EC2/ECS task; no access keys needed)
```json
{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:PutObject","s3:GetObject","s3:DeleteObject"],"Resource":"arn:aws:s3:::<BUCKET>/org/*"},
 {"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::<BUCKET>"},
 {"Effect":"Allow","Action":["kms:GenerateDataKey","kms:Decrypt","kms:Encrypt"],"Resource":"<KEY_ARN>"}]}
```
This is Dora's own storage access. It is unrelated to your customers' cloud accounts (their keys are encrypted in
Postgres and used only inside the worker).

## 4. Optional
- **Google / GitHub sign-in:** create OAuth apps; callback URLs `${PUBLIC_URL}/api/auth/google/callback` and
  `${PUBLIC_URL}/api/auth/github/callback`; set `GOOGLE_CLIENT_ID/SECRET`, `GITHUB_CLIENT_ID/SECRET`, `PUBLIC_URL=https://your.domain`.
- **Telegram / Slack / WhatsApp:** unchanged from v2 (see README); users generate link codes in the website (Channels).
- HTTPS in front of the API (ALB + ACM). Run 2+ API tasks and 2+ workers.
- Worker egress: it downloads OpenTofu providers from registry.opentofu.org and talks to cloud APIs, so allow outbound 443.

## 5. Test account permissions (AWS, so the demo works end to end)
For the static-site, EC2 and Lambda tests give the connected test user: `s3:*`, `cloudfront:*`, `acm:*`, `route53:*`,
`ec2:*`, `iam:CreateRole,DeleteRole,GetRole,PassRole,AttachRolePolicy,DetachRolePolicy,PutRolePolicy,DeleteRolePolicy,
ListRolePolicies,ListAttachedRolePolicies,TagRole`, `lambda:*`, `logs:*`, `ssm:GetParameter`, `sts:GetCallerIdentity`,
`iam:SimulatePrincipalPolicy` (lets Dora pre-check permissions). Remove one (for example `s3:CreateBucket`) to test the
friendly permission card.
