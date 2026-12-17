"""Store INR prices and reservation snapshots in paise precision."""
from alembic import op
import sqlalchemy as sa

revision = "f10c15acbade"
down_revision = "a49dce984f21"


def upgrade():
    for name in ("product_price", "sales_price"):
        op.alter_column("products", name, type_=sa.Numeric(10, 2),
                        postgresql_using=f"round({name}::text::numeric, 2)")
    op.add_column("reservations", sa.Column("unit_price", sa.Numeric(10, 2)), if_not_exists=True)


def downgrade():
    op.drop_column("reservations", "unit_price")
    for name in ("product_price", "sales_price"):
        op.alter_column("products", name, type_=sa.Float())
