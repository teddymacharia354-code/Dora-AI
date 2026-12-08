# Dora on the existing Free Tier EC2 host

## Scope and present state

Use the running PostgreSQL 16 container `dora-ai-v2-db-1`, its existing `dora-ai-v2_pgdata`
volume, and database `dora`. The release migrated this database from Alembic `0007` to `0013`.
The five users, four organizations, and all legacy columns in the 19 existing application tables
matched the pre-migration fingerprints. The original backups and the fresh release dump are in
the restricted recovery directory recorded by `.dora/recovery-path`. The historical
`dora-ai_pgdata` volume is outside this deployment.

The database has no host port mapping. The release attaches it as `db` to the internal
`dora-existing-ec2-private` bridge, while retaining its legacy network attachment. Each of the
two separate database roles authenticates with SCRAM over the internal bridge. PostgreSQL TLS
is off locally. The API and migrator use only the internal bridge. A connectivity probe verified
the database was reachable and EC2 instance metadata was inaccessible.

The 15 GiB root disk has about 4 GiB free. PostgreSQL and the API run on the current `t3.micro`.
The existing Nginx service and TLS certificate are in place. Before cutover Nginx still returns
502 because its original upstream, `127.0.0.1:8000`, has no listener. The private API staging
socket is in the release directory recorded by `.dora/release-path`. Use the current certificate
and renewal timer with the final socket at `/run/dora/api.sock`. This keeps the API and PostgreSQL
off host TCP ports and avoids Docker 25's behavior around loopback-published ports.
[Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

The release consists of the API and an on-demand migrator. OpenTofu planning, approval submission,
and infrastructure execution are paused in this configuration. The general worker and DII worker
are deferred. The API supports password sign-in, teams, conversation history, and PostgreSQL
snapshot storage. Outbound OAuth, cloud provider calls, and backend AI calls are unavailable on
the internal bridge. Restore outbound integrations only through egress controls that continue to
deny instance metadata access. Preserve historical plans for review. On a future isolated runner,
regenerate and reapprove any still-needed plans made with the old OpenTofu binary.

## Cost and security limits

- The configuration creates no new AWS infrastructure. Existing EC2 runtime, the attached root disk,
  public IPv4, transfer, and use of existing AWS services are subject to the account's Free Tier or
  credits. The instance profile cannot read the account plan or allowances.
  [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html)
- The instance is a `t3.micro` in Unlimited mode. CPU above baseline can create surplus-credit charges.
  The Compose settings cap API and migration CPU. They do not cap this entire host. Check
  `CPUSurplusCreditBalance` and account coverage before an image rebuild or public cutover. An
  authorized operator can consider Standard mode after checking for an existing balance, since
  switching modes can settle accrued surplus credits.
  [AWS CPU-credit billing](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-unlimited-mode-concepts.html)
- The initial configuration sends no S3 requests. New snapshots use Fernet-encrypted PostgreSQL
  storage. The existing bucket has one referenced snapshot, one attachment, and four referenced
  plan artifacts. Preserve the references and stored objects. The current snapshot was previously
  verified against the recovered key. Before users save new snapshots, either recover that snapshot
  to PostgreSQL with an authorized read and update. The API refuses to overwrite an S3-backed
  snapshot reference while storage is disabled. Uploads and historical S3-backed downloads need approved
  access to the existing bucket. Verify allowance before enabling S3, since requests and storage are
  metered. Backend AI provider calls, SMTP and messaging are disabled in this profile. Separately
  verify existing Firebase plan and quotas before enabling public browser use.
  [S3 pricing](https://aws.amazon.com/s3/pricing/)
- The root disk and root-backed swap are unencrypted. Fernet protects stored cloud credentials,
  OpenTofu payloads and database snapshots. PostgreSQL table contents, local backups and process
  memory written to swap remain subject to host access. Maintain restricted files and an encrypted
  copy of the backups on a destination the operator already controls. This is a limited deployment
  with an at-rest encryption gap.
- The EC2 instance role, Internet-facing management ingress, and lack of separate OpenTofu execution
  isolation remain security gaps. The API's internal network blocks outbound routes, including EC2
  metadata. Deployment leaves AWS permissions and ingress untouched. Public cutover needs a privileged
  operator to install the socket directory and validate Nginx. Customer-cloud operations remain paused.

## 1. Check and stage locally

The primary database and release image are already prepared. Skip the migration steps below
for the live release at `0013`. Complete the proxy handoff from an SSH session with host sudo:

```bash
cd /home/ec2-user/Dora-Ai
bash infra/ec2/cutover-existing.sh
```

The helper verifies the existing certificate, checks the new socket as the Nginx user, validates
and reloads Nginx, and checks HTTPS health. If a proxy check fails it restores the prior configuration.

```bash
cd /home/ec2-user/Dora-Ai
git branch --show-current
git diff --check
df -h . /var/lib/docker
docker inspect dora-ai-v2-db-1 --format '{{json .NetworkSettings.Ports}}'
backup_dir=$(cat .dora/recovery-path)
( cd "$backup_dir" && sha256sum -c SHA256SUMS )
dc() { docker compose --env-file .dora/existing-ec2/compose.env -f compose.existing-ec2.yml "$@"; }
dc --profile ops config --quiet
```

The staged files under `.dora/existing-ec2` are mode 0600 and preserve the recovered JWT and
Fernet values. The live release already has separate provisioned `DATABASE_URL` values. For a
fresh recovery, enter replacement credentials only through a local editor. In runtime use
`postgresql+psycopg2://dora_runtime:<encoded-password>@db:5432/dora`. In the migration file use
the same form with `dora_owner` and its separate password. The service checks the host, database,
port, and login before connecting. The profile uses an explicit image tag and the running
database network. Complete the image build and tag after verifying Free Tier and CPU-credit headroom:

```bash
export BUILDX_CONFIG="$(mktemp -d /tmp/dora-buildx.XXXXXXXX)"
docker build --pull=false -f Dockerfile.production -t dora-backend:ec2-existing .
docker image inspect dora-backend:ec2-existing --format '{{.Id}}'
```

## 2. Back up and migrate after approval

Approve an in-place change to `dora` only, including role creation, ownership changes and Alembic
`0007` to `0013`. Stop Dora writers for the release window. The existing cluster dump and historical
volume archive must remain intact. Create a distinct custom archive of the main database and
check it. For a final restore rehearsal use a disposable PostgreSQL 16 instance with no external
network and a separate data directory. The previous rehearsal verified the full cluster dump
restore and matched the main database's column layout against an isolated `0007` migration.

```bash
umask 077
release_dump="$backup_dir/dora-before-release-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker exec dora-ai-v2-db-1 sh -ec '
  PGOPTIONS="-c default_transaction_read_only=on" exec pg_dump -Fc -U "$POSTGRES_USER" -d dora
' > "${release_dump}.part" &&
docker exec -i dora-ai-v2-db-1 pg_restore --list < "${release_dump}.part" > /dev/null &&
mv "${release_dump}.part" "$release_dump" &&
sha256sum "$release_dump" > "${release_dump}.sha256" &&
sha256sum -c "${release_dump}.sha256" &&
docker exec -it dora-ai-v2-db-1 sh -ec 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d dora'
```

At the PostgreSQL prompt, apply these commands only after confirming database name, revision, and
row counts. Set unique passwords through `\password`. The table ownership transfer is confined
to ordinary tables currently owned by the legacy role in `dora.public`. Their owned sequences
follow the table ownership. Keep the existing administrator and extension ownership.

```sql
SELECT current_database(), version_num FROM public.alembic_version;
SELECT (SELECT count(*) FROM public.users), (SELECT count(*) FROM public.orgs);
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $$
BEGIN
    IF current_database() <> 'dora'
       OR (SELECT version_num FROM public.alembic_version) IS DISTINCT FROM '0007'
       OR (SELECT count(*) FROM public.users) <> 5
       OR (SELECT count(*) FROM public.orgs) <> 4 THEN
        RAISE EXCEPTION 'Source database does not match the release rehearsal';
    END IF;
END;
$$;
CREATE ROLE dora_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE dora_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
\password dora_owner
\password dora_runtime
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE dora TO dora_owner, dora_runtime;
GRANT USAGE, CREATE ON SCHEMA public TO dora_owner;
GRANT USAGE ON SCHEMA public TO dora_runtime;
SELECT format('ALTER TABLE %I.%I OWNER TO dora_owner', schemaname, tablename)
FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user
ORDER BY tablename \gexec
ALTER DEFAULT PRIVILEGES FOR ROLE dora_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dora_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE dora_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO dora_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO dora_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO dora_runtime;
REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM dora_runtime;
REVOKE UPDATE, DELETE ON public.audit FROM dora_runtime;
GRANT UPDATE (user_id) ON public.audit TO dora_runtime;
COMMIT;
```

```bash
dc --profile ops run --rm --no-deps migrate
docker exec -i dora-ai-v2-db-1 sh -ec '
  PGOPTIONS="-c default_transaction_read_only=on" exec psql -Xq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d dora
' <<'SQL'
SELECT version_num, (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM orgs) AS orgs
FROM alembic_version;
SQL
```

Require `0013`, five users, and four organizations before startup. Verify the final dump and the
original manifest. If Alembic fails, leave the API stopped and diagnose from the read-only
inspection and backup. A migration rollback cannot be assumed safe after users have written data.
Any corrective restore requires its own approval and a verified copy. No restore operation needs
the historical Jarvis volume.

## 3. Validate privately and reconnect Nginx after approval

```bash
sudo install -m 0644 infra/ec2/dora-tmpfiles.conf /etc/tmpfiles.d/dora.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/dora.conf
dc up -d --wait api
sudo -u nginx curl --fail --unix-socket /run/dora/api.sock http://localhost/health
sudo -u nginx curl --fail --unix-socket /run/dora/api.sock http://localhost/ready
dc logs --tail=50 api
```

Confirm real sign-in and tenant isolation privately. GitHub OAuth credentials and frontend origins
were recovered. Provider callbacks require outbound access and are deferred in this profile. Legacy
password users who still need email verification can sign in. Verification and invitations require
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, and `SMTP_TLS` from an authorized
mailer. Keep public traffic gated until the operator confirms account coverage. For the approved proxy
change, keep the current certificate paths and renewal timer:

```bash
sudo install -m 0600 /etc/nginx/conf.d/dora.conf "$backup_dir/nginx-dora.pre-cutover.conf"
sudo install -m 0644 infra/ec2/nginx-dora.conf /etc/nginx/conf.d/dora.conf
sudo nginx -t
sudo systemctl reload nginx
curl --fail https://54.237.29.24/health
curl --fail https://54.237.29.24/api/auth/providers
```

If the syntax test or public health check fails, restore the saved vhost and validate and reload
Nginx. Stop the candidate with `dc stop api`. The existing PostgreSQL container remains up.
