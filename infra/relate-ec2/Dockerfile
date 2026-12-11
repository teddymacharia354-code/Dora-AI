# Reuse the already installed, locked EC2 runtime and the pinned OpenTofu binary.
ARG DORA_RUNTIME_IMAGE=dora-backend:ec2-existing
FROM ${DORA_RUNTIME_IMAGE}
WORKDIR /srv/dora
COPY --chown=10001:10001 app ./app
COPY --chown=10001:10001 migrations ./migrations
COPY --chown=10001:10001 alembic.ini ./alembic.ini
USER 10001:10001
