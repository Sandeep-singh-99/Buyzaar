"""Scope checkout keys to a customer."""
from alembic import op
import sqlalchemy as sa

revision = "cac9238dd217"
down_revision = "39190f687338"


def upgrade():
    op.create_table("checkouts",
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("order_id", sa.String(), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("session_id", sa.String()),
        sa.Column("mode", sa.String()), if_not_exists=True)


def downgrade():
    op.drop_table("checkouts")
