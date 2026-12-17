"""Track checkout work in the owning service."""
from alembic import op
import sqlalchemy as sa

revision = "ee7163eca5d8"
down_revision = "1c36352b4653"


def upgrade():
    op.create_table("checkout_jobs",
        sa.Column("order_id", sa.String(), primary_key=True),
        sa.Column("due_at", sa.DateTime(), nullable=False))
    op.create_index("ix_checkout_jobs_due_at", "checkout_jobs", ["due_at"])


def downgrade():
    op.drop_table("checkout_jobs")
