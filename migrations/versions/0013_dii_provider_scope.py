"""Fence inventory against a cloud connection being rebound to another native account.

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import hashlib
import json
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _native_account_key(provider, account):
    normalized = account.lower() if provider == "azure" else account
    return hashlib.sha256(json.dumps([provider, normalized]).encode()).hexdigest()


def upgrade():
    op.add_column("graph_observed_resources", sa.Column("native_account_key", sa.String(64), nullable=True))
    # Observations written before this revision already belong to the account's verified native identity.
    # Backfill them so upgrading does not hide an existing inventory until the next discovery.
    bind = op.get_bind()
    accounts = bind.execute(sa.text(
        "SELECT id, provider, provider_account_id FROM cloud_accounts")).mappings().all()
    for account in accounts:
        if not account["provider_account_id"]:
            continue
        bind.execute(sa.text("UPDATE graph_observed_resources SET native_account_key = :key WHERE account_id = :id"),
                     {"key": _native_account_key(account["provider"], account["provider_account_id"]),
                      "id": account["id"]})


def downgrade():
    op.drop_column("graph_observed_resources", "native_account_key")
