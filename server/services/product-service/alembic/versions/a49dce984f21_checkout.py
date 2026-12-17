"""Track checkout work in the owning service."""
from alembic import op
import sqlalchemy as sa

revision = "a49dce984f21"
down_revision = "c2d398e86ab0"


def upgrade():
    op.create_table("inventory",
        sa.Column("product_id", sa.String(), sa.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("on_hand", sa.Integer(), nullable=False),
        sa.CheckConstraint("on_hand >= 0"), if_not_exists=True)
    op.create_table("reservations",
        sa.Column("order_id", sa.String(), primary_key=True),
        sa.Column("product_id", sa.String(), sa.ForeignKey("inventory.product_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.CheckConstraint("quantity > 0"), if_not_exists=True)
    op.create_index("ix_active_holds", "reservations", ["product_id", "state", "expires_at"], if_not_exists=True)


def downgrade():
    op.drop_table("reservations")
    op.drop_table("inventory")
