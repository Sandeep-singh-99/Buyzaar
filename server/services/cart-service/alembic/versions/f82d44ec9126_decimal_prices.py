"""Align cached cart unit prices with Product."""
from alembic import op
import sqlalchemy as sa

revision = "f82d44ec9126"
down_revision = "d239da17c0ad"


def upgrade():
    op.alter_column("carts", "price", type_=sa.Numeric(10, 2),
                    postgresql_using="round(price::text::numeric, 2)")


def downgrade():
    op.alter_column("carts", "price", type_=sa.Float())
