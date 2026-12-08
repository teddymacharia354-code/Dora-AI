# Dora on EC2

The [Free Tier runbook](free-tier.md) supersedes this document's deployment and storage choices for
the existing host. The discovery, recovery evidence and previous validation results below still apply.

## Discovery on 8 December 2026

Dora serves the FastAPI app at `app.main:app`. Its PostgreSQL schema covers users, organizations, memberships,
teams and workspaces, scoped cloud accounts, conversations and memory, attachments and snapshots,
approved plans, jobs, audit, and automation. Firebase Hosting can serve the same browser client. Firebase
AI Logic, Remote Config and App Check support browser AI. Dora issues its own HS256 bearer sessions
for password and Google/GitHub OAuth sign-in.

The job worker leases PostgreSQL records. It runs approved actions, executes OpenTofu against the exact
approved plan digest, and records state and verification results. An interrupted apply goes to human
review. The worker also handles chat channels, notification delivery, scheduling and automation leases.
The optional graph worker projects observations from the PostgreSQL outbox into per-organization Relate
stores. Keep its writable mount private and share it read-only with the API.

The host runs Amazon Linux 2023 on an x86-64 `t3.micro` with two vCPUs, 913 MiB available to Linux before
workloads, 2 GiB swap, and about 5 GiB free at discovery. Docker Engine is 25.0.18, Compose is 5.7.0,
and Nginx is 1.30.6. PostgreSQL 16.16 is running inside the legacy database container. Nginx has a
Let's Encrypt IP certificate for `54.237.29.24` through December 12, 2026 UTC and a twice-daily renewal
timer. The local TLS health request returned HTTP 502 because there was no API upstream. The instance
has no Elastic IP association. Preserve its current address and TLS renewal path during preparation.

| Volume and database | Evidence | Release disposition |
| --- | --- | --- |
| `dora-ai-v2_pgdata/dora` | Running PostgreSQL 16, 13,974,551 bytes, Alembic `0007`, 5 users, 4 orgs, 5 cloud accounts, 25 conversations, 65 messages, 9 plans, 13 terminal jobs and 1 snapshot | Canonical candidate. Restore into a separate target with a schema owner and runtime role. |
| `dora-ai-v2_pgdata/dora_backup_check` | Running cluster, 9,632,791 bytes, Alembic `0005`, 2 users and 2 orgs | Preserved with the full cluster backup. |
| `dora-ai_pgdata/jarvis` | PostgreSQL 16, 8,143,375 bytes, 1 user, 1 org, 10 application tables including `org_members`, `projects` and `audit_logs`, and no Alembic version table | Separate historical application schema. Any import needs a deliberate mapping and ownership review. |

Recovery files are in the Git-ignored `.dora/` directory, with the location in `.dora/recovery-path`.
The backup directory is mode 0700 and the archives and checksums are mode 0600. The live cluster SQL
dump restored into an isolated PostgreSQL container and returned matching revisions and user/org counts.
The second volume's physical archive opened in an isolated copy and returned the historical schema.
The backups share the existing unencrypted root disk. Move durable backups and production secret files
to approved encrypted storage and keep a separately recoverable copy.

The old runtime Fernet key decrypted all five database-stored credential blobs, two workspace states,
and three database-stored OpenTofu plans. Keep it byte-for-byte. The live database uses a PostgreSQL
superuser login, and the active EC2 role (`JarvisEC2Role`) has IAM and S3 full-access policies.
The EBS root and the root-backed swap file are unencrypted. The EC2 query returned no available encrypted
EBS volume in the current Availability Zone.
The security group allows internet traffic on TCP 22, 80, 443, 8000, 8080 and 8082. IMDSv2 is required and
the metadata response hop limit is two. The old S3 bucket has public access blocked, versioning and SSE-S3.
All six referenced S3 objects responded to a read-only HEAD with the instance profile. The existing S3
snapshot decrypted with the recovered key. All five customer connections use their own encrypted direct
AWS credentials.
IAM permissions prevented listing existing RDS instances. Several legacy environment files are mode 0644.
Handle their permissions and any rotation through the operator. Rotating the signing key ends existing
sessions. Rotating Fernet requires a dedicated re-encryption migration covering PostgreSQL and S3 data.

## Previous database deployment evaluation

Use the existing EC2 host with PostgreSQL 16 on an approved encrypted filesystem for the lowest initial
cost. For scale, a 20-GiB gp3 EBS volume at $0.08/GiB-month adds $1.60/month before backups and any compute
resize. EC2, disk and database share a failure domain. The operator owns patching, backup retention,
restore rehearsals, CPU-credit monitoring, and recovery. The 1-GiB instance is suitable for smoke testing.
Budget more RAM before accepting sustained concurrent API, OpenTofu and graph load.

Private RDS PostgreSQL 16 gives managed backups, point-in-time recovery and the option of Multi-AZ failover.
At US East (N. Virginia) on-demand rates, `db.t4g.medium` with 20 GiB gp3 is about $49.75/month Single-AZ
or $98.77/month with one Multi-AZ standby, before extra backup storage, burst credits and transfer.
The application still needs EC2 capacity and private TLS connectivity to RDS. The estimate uses 730 hours
and the [AWS regional RDS offer file](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonRDS/current/us-east-1/index.json)
and [AWS EBS pricing](https://aws.amazon.com/ebs/pricing/).

## Security review and release conditions

- Dora uses bcrypt and HS256 JWTs with required expiry. Password and OAuth flows share the same session
  model. The OAuth callback checks signed state, a short-lived cookie, PKCE and provider-verified email.
  Browser sessions are held in local storage. Keep frontend script origins under review. Legacy bcrypt
  hashes retain the 72-byte input limit and JWTs have no server-side revocation list.
- Organization membership and workspace visibility are checked in the API. Removed memberships override
  primary-organization fallback. The covered plan routes enforce workspace visibility and execution log
  permissions. OpenTofu state workspace IDs are resolved separately from organization workspaces when applying
  approval policies. Newly generated plan digests bind the organization workspace while existing digests
  remain readable. A queued execution checks the exact approved digest, current approver eligibility, and
  production quorum before provider access. Organization-wide production blocks apply inside each workspace.
  Project state, plan notifications and snapshot reads respect the authorized context.
  The audit table records approval and execution changes in PostgreSQL. Restricting database
  writes helps preserve it. A separately retained audit stream is needed for protection from a database
  administrator or compromised application.
- App sign-in rate limits are process-local and the template adds IP limits at the HTTPS edge. Exact CORS
  origins, verified provider webhooks, bounded HTTP request sizes, strict base64 parsing and attachment
  scanning apply at their respective boundaries. Secret-pattern scanning covers recognized plaintext
  patterns. Uploaded documents and binaries still need separate malware inspection if served to users.
- The reviewed SQL paths use SQLAlchemy bind parameters and static migration statements. OpenTofu
  launches with argument arrays and an explicit provider environment. HCL policy restricts modules,
  provisioners, provider sources and local file access. The worker and provider plugins still share a
  container and network. Before handling untrusted tenants, isolate OpenTofu execution from application
  secrets, PostgreSQL, IMDS and unrelated private destinations. Keep the existing human approval gates.
- The current profile grants IAM, S3 and CloudFormation broadly and is used by this host. Scope a
  replacement or constrain the existing profile after reviewing its other workloads and customer trusts.
  For the app's AWS storage, scope object access to `GetObject`, `PutObject` and `DeleteObject` under
  `arn:aws:s3:::<existing-bucket>/org/*`. Scope any customer role assumption independently to the approved
  roles and trust conditions. Use a scoped deployment role or a safe temporary verification environment
  for the write-side S3 check. Restrict the open management security-group rules first.
- Python dependencies are hash-locked. The image includes a checksum-verified OpenTofu security release.
  Review host and image OS advisories and monitor upstream security releases as part of deployment.
  Verify certificate renewal and address stability before any EC2 stop or resize.

## Configure the release

The commands below are for an approved cutover. Use a privileged operator for host directories, Nginx,
and mount configuration. Confirm the destination is on encrypted persistent storage, and arrange encrypted
swap or encrypted root storage before starting the production workloads. Leave both legacy volumes intact.

```bash
cd /home/ec2-user/Dora-Ai
git branch --show-current
export BUILDX_CONFIG="$(mktemp -d /tmp/dora-buildx.XXXXXXXX)"
docker build -f Dockerfile.production -t dora-backend:ec2-candidate .
docker image inspect dora-backend:ec2-candidate --format '{{.Id}}'

sudo install -d -m 0700 -o "$(id -u)" -g "$(id -g)" /srv/dora/secrets /srv/dora/backups
sudo install -d -m 0700 -o 70 -g 70 /srv/dora/postgres
sudo install -d -m 0700 -o 10001 -g 10001 /srv/dora/graphs /srv/dora/tofu-cache
sudo install -m 0644 infra/ec2/dora-tmpfiles.conf /etc/tmpfiles.d/dora.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/dora.conf
```

Use a mode-0600 runtime file, a migration file with only its `DATABASE_URL`, and a local database file with
`POSTGRES_DB=dora`, `POSTGRES_USER` and `POSTGRES_PASSWORD` for a separate database administrator. Write
raw `NAME=value` lines without shell quoting. Store the files on encrypted storage with access for the
deployment operator. The host's Docker access is privileged access to container environment variables.
Use URL encoding in `DATABASE_URL` for special characters in PostgreSQL passwords. Use `db` for local
PostgreSQL on the Compose internal network. For RDS use `sslmode=verify-full` and an `sslrootcert`
PEM mounted read-only into app and migration services. AWS publishes the RDS CA bundle.

The Git-ignored `.dora/production.runtime.env` preserves the recovered JWT/Fernet values, web origins,
Firebase web configuration, GitHub OAuth, Groq configuration and S3 bucket settings. It still needs
the approved PostgreSQL endpoint and credentials. The old S3 static keys are excluded. Use the instance profile
after replacing or appropriately constraining its broad access. Limit Dora's own S3 access to the existing
`org/` object prefix and scope customer role assumptions separately. A customer cloud connection's encrypted
credentials must retain their own account and permissions. Avoid enabling chat integrations before their
webhook verification variables are present.

For RDS, supply the verified [regional CA bundle](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html)
through a Compose override. Set `DORA_RDS_CA_FILE` in `compose.env`, add the override with `-f`, and use
`sslrootcert=/etc/dora/rds-ca.pem` in both database URLs. The hostname in each URL must match the certificate.

```yaml
x-rds-ca: &rds-ca
  type: bind
  source: ${DORA_RDS_CA_FILE:?set the approved RDS CA bundle path}
  target: /etc/dora/rds-ca.pem
  read_only: true
  bind: {create_host_path: false}
services:
  api:
    volumes: [*rds-ca]
  worker:
    volumes: [*rds-ca]
  graph-worker:
    volumes: [*rds-ca]
  migrate:
    volumes: [*rds-ca]
```

For example, create a Compose interpolation file containing paths and switches only. The runtime file
above contains secrets and is passed via the service's `env_file`.

```dotenv
DORA_IMAGE=dora-backend:ec2-candidate
DORA_RUNTIME_ENV_FILE=/srv/dora/secrets/runtime.env
DORA_MIGRATION_ENV_FILE=/srv/dora/secrets/migrate.env
DORA_DB_ENV_FILE=/srv/dora/secrets/db.env
DORA_PGDATA_DIR=/srv/dora/postgres
DORA_GRAPH_DIR=/srv/dora/graphs
DORA_TOFU_CACHE_DIR=/srv/dora/tofu-cache
# Enable together with --profile dii.
# DORA_GRAPH_ROOT=/var/lib/dora/graphs
```

Select optional integrations from `.env.example`. Verify existing GitHub callbacks and Firebase CORS
against their configured origins. Configure SMTP with TLS if email verification or invitations are in scope.
Legacy password users remain unverified after migration until they complete verification. Existing Telegram
configuration lacks `TELEGRAM_WEBHOOK_SECRET`. Google OAuth, Slack, WhatsApp and additional AI providers
can stay unset. Firebase's recorded App Check setting is `unenforced`. Verify the actual console state
and obtain `APPCHECK_RECAPTCHA_ENTERPRISE_KEY` before enabling enforcement. AWS Secure Connect and
Azure/GCP federation additionally need their configured verification identities. Confirm the intended
federation flows before enabling them.

## Restore and migrate

Use a cutover window and a private destination. Quiesce writers, check for queued/running jobs and automation
runs, then take a final backup and rehearse restoration. Retain the full cluster backup as well as a custom
dump of the canonical database. The current OpenTofu binary is newer than the historical runner. Keep the
three historical proposed plans for review and create fresh plans and approvals before applying their changes.

```bash
umask 077
release_dump="/srv/dora/backups/dora-cutover-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker exec dora-ai-v2-db-1 sh -ec '
  PGOPTIONS="-c default_transaction_read_only=on" exec pg_dump -Fc --no-owner --no-acl --no-comments \
    -U "$POSTGRES_USER" -d "${POSTGRES_DB:-$POSTGRES_USER}"
' > "${release_dump}.part" &&
docker run --rm -i --network none --entrypoint pg_restore postgres:16-alpine --list \
  < "${release_dump}.part" > /dev/null &&
mv "${release_dump}.part" "$release_dump" &&
sha256sum "$release_dump" > "${release_dump}.sha256"

dc() { docker compose --env-file /srv/dora/secrets/compose.env -f compose.production.yml "$@"; }
dc --profile local-db --profile dii --profile ops config --quiet
dc --profile local-db up -d --wait db
```

On RDS, omit the local-db block and run equivalent administrator commands through a private PostgreSQL 16
client. Configure authentication through its password prompt or a mode-0600 pgpass file. For local PostgreSQL:

```bash
dc exec db sh -ec 'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -v ON_ERROR_STOP=1 \
  -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
CREATE ROLE dora_owner LOGIN;
CREATE ROLE dora_runtime LOGIN;
\password dora_owner
\password dora_runtime
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO dora_owner;
GRANT USAGE ON SCHEMA public TO dora_runtime;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
ALTER DEFAULT PRIVILEGES FOR ROLE dora_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dora_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE dora_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO dora_runtime;
```

In the fresh destination, restore as the schema owner. For local Compose, connect an ephemeral PostgreSQL
16 client to the private network and enter the new schema owner's password at the prompt:

```bash
docker run --rm -it --network dora-production_database --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$release_dump,dst=/dora.dump,readonly" --entrypoint pg_restore \
  postgres:16.16-alpine@sha256:f377d590e5474681d4d7838635031a2b50647923b7abfa803ce9b5ff35d5c663 \
  --exit-on-error --single-transaction --no-owner --no-acl -h db -U dora_owner -d dora -W /dora.dump
dc --profile ops run --rm --no-deps migrate
```

Verify the target revision is `0013`; compare user, organization, job, conversation and snapshot counts
against the source, and check legacy organization access, application privileges and encrypted object references.
Restrict the version table and retain the audit redaction permission needed by account deletion:

```sql
REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM dora_runtime;
REVOKE UPDATE, DELETE ON audit FROM dora_runtime;
GRANT UPDATE (user_id) ON audit TO dora_runtime;
```

Run the migration only through the release service with the schema owner credentials. PostgreSQL takes
an advisory transaction lock before Alembic reads the revision. API and worker startup require this release's
head. Take a fresh backup and drain work before future migrations. Local Docker handles crashes via restart
policies. Alert on unhealthy containers, worker lease failures, graph outbox backlog, disk and memory pressure,
certificate expiry, HTTP error rate, and backup age. Container health alone does not trigger a Docker restart.

For recurring local backups, run the same custom-dump and archive validation steps from the cutover
procedure with `dc exec -T db` in place of `docker exec dora-ai-v2-db-1`. Supply a fresh timestamped path
for each backup under the encrypted backup directory. Verify the manifest before copying to an approved,
independent encrypted destination. Rehearse restoration into a separate PostgreSQL 16 instance and
compare the schema revision and application counts. Retain the Fernet key outside the backup location.
For RDS, test restoration from an automated backup and retain an independent logical export.

## Private startup, HTTPS and rollback

```bash
dc up -d --wait api worker
# If DII is enabled in compose.env:
dc --profile dii up -d --wait graph-worker
dc ps
sudo -u nginx curl --fail --unix-socket /run/dora/api.sock http://localhost/health
sudo -u nginx curl --fail --unix-socket /run/dora/api.sock http://localhost/ready
```

The API binds a Unix socket with no Docker-published ports. Only the Nginx host user/group and trusted
operators should traverse its directory. After private validation and operator approval, replace the old
`/etc/nginx/conf.d/dora.conf` with [nginx-dora.conf](nginx-dora.conf), keeping the previous file outside
the Nginx include directory. Its existing certificate paths stay in use.

```bash
sudo install -m 0600 /etc/nginx/conf.d/dora.conf /srv/dora/backups/nginx-dora.pre-cutover.conf
sudo install -m 0644 infra/ec2/nginx-dora.conf /etc/nginx/conf.d/dora.conf
sudo nginx -t && sudo systemctl reload nginx
curl --fail https://54.237.29.24/health
curl --fail https://54.237.29.24/api/auth/providers
dc logs --tail=50 api worker
```

Test login with an authorized account, verify organization isolation, and verify read-only object access,
successful snapshot restoration and graph projection before opening user traffic. Keep provider mutation
tests in a dedicated approved account. Preserve a copy of the original Nginx file, release image ID, database
dump and encryption key in the recovery record. Before accepting writes, rollback can restore the prior Nginx
config and previous private upstream. After accepting writes, quiesce both deployments and preserve the
new database and object versions before choosing a replay or recovery path. An Alembic downgrade could
discard new product data.

## Validation checkpoint

The untouched branch passed 335 non-browser tests on Python 3.12. The updated branch passed 350
non-browser tests, a separately run snapshot context regression, and all 66 Chromium tests. The Python
dependency audit returned no known advisories for the lockfile, and the Firebase Hosting bundle built
locally.

An isolated PostgreSQL 16 database with the same public column layout as the legacy `0007` database
migrated to `0013`. Two migration processes completed without racing the schema. The PostgreSQL
authorization rehearsal confirmed that a user with active membership could use the organization workspace
while their primary context was elsewhere, that two simultaneous approvals queued one job, and that an
organization-wide production block stopped the queued change before provider access.

The isolated API, worker and graph worker passed container health checks. Local Nginx HTTPS returned
HTTP 200 for `/health`. During a PostgreSQL outage `/ready` returned 503 while `/health` returned 200.
An interrupted OpenTofu apply went to human review, and a Relate outbox event was projected and read
from the API's read-only mount. Live validation covered read-only S3 access and snapshot decryption.
Live OAuth, SMTP, customer-cloud execution, S3 writes and production load remain release checks.
The isolated stack was removed after validation. The existing TLS endpoint still returns HTTP 502.
