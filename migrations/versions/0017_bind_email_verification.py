"""Bind verification links to their destination and invalidate older links.

Revision ID: 0017
Revises: 0016
"""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("email_tokens", sa.Column("issued_email", sa.String(255), nullable=True))
    tokens = sa.table("email_tokens", sa.column("kind"), sa.column("used", sa.Boolean))
    op.execute(tokens.update().where(tokens.c.kind == "verify", tokens.c.used.is_(False)).values(used=True))


def downgrade():
    # Older app versions cannot enforce the issued address.
    tokens = sa.table("email_tokens", sa.column("kind"), sa.column("used", sa.Boolean))
    op.execute(tokens.update().where(tokens.c.kind == "verify", tokens.c.used.is_(False)).values(used=True))
    op.drop_column("email_tokens", "issued_email")
