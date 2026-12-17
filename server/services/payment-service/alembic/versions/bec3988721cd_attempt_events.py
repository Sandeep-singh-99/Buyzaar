"""Record provider attempts separately from the aggregate checkout result."""
from alembic import op
import sqlalchemy as sa

revision = "bec3988721cd"
down_revision = "ee7163eca5d8"


def upgrade():
    op.create_table("payment_attempt_events",
        sa.Column("order_id", sa.String(), primary_key=True),
        sa.Column("attempt_id", sa.String(), primary_key=True),
        sa.Column("status", sa.String(), primary_key=True),
        sa.Column("received_at", sa.DateTime(), nullable=False))


def downgrade():
    op.drop_table("payment_attempt_events")
