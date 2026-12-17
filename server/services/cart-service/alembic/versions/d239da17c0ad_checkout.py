"""Track checkout work in the owning service."""
from alembic import op
import sqlalchemy as sa

revision = "d239da17c0ad"
down_revision = "5d77d7c55c0b"


def upgrade():
    op.create_table("applied_purchases",
        sa.Column("order_id", sa.String(), primary_key=True), if_not_exists=True)


def downgrade():
    op.drop_table("applied_purchases")
