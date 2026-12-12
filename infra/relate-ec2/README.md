# Dora Relate on the existing EC2 host

This release reuses the current PostgreSQL cluster, Nginx, certificate and Firebase Hosting site. The API and the Relate worker share a private on-disk graph directory. Only the worker mounts it writeable. PostgreSQL observations and outbox rows are authoritative and the worker's `--verify` and `--reconcile` operations compare or rebuild the projection. The normal infrastructure executor stays paused in this profile.

The API listens on `/run/dora-relate/api.sock`. The existing Nginx server routes to this socket. The API's second Docker bridge allows TLS provider traffic and the existing cloud DNS resolver. The egress guard blocks instance metadata and private-network destinations before the API can start. The graph worker only uses the internal database bridge.

The existing host uses protected environment files under `/srv/dora-relate-release`. Runtime and worker logins use the restricted PostgreSQL role. The migration login can apply the release schema and is never passed to either permanent service. `DORA_DIAGNOSTICS_EMAILS` is an optional exact allowlist of verified Dora operator addresses. Ordinary organisation admins do not automatically become operators.

The hosted entry point is `/infrastructure`. A signed-in user can choose a connected account, discover its supported resource categories, inspect scoped Relate dependency paths and their evidence, and run a bounded, read-only change-impact assessment. Ask Dora binds a normal chat to that account and prepares an editable question. The user submits it themselves.

Live cloud discovery requires a verified connection owned by or shared with the user in the active organisation. The host's AWS role is only used from the host for isolated capacity testing. It is blocked from the product containers. SMTP delivery requires operator-provided `SMTP_USER` and `SMTP_PASSWORD` in the restricted runtime environment. Gmail uses `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, and `SMTP_TLS=starttls`.

Email verification changes require Alembic revision `0017` before starting the new API. The migration invalidates outstanding verification links because their original addresses cannot be recovered. Password reset links and verified-account status are preserved. Unverified users can request a fresh link once delivery is enabled.

At deployment, install [verification-limits.conf](nginx/verification-limits.conf) in the Nginx `http` context and include [verification-locations.inc](nginx/verification-locations.inc) in the existing Dora HTTPS `server` block, alongside its auth routes. The locations use the server's existing proxy headers and `dora_api` Unix socket upstream. Validate with `sudo nginx -t` before reloading. The API independently limits verification and resend by client address. The database enforces a 60-second per-account resend cooldown even across API processes.
