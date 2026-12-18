from alembic import op
import sqlalchemy as sa

revision = "e311cf14a672"
down_revision = "bec3988721cd"


def upgrade():
    op.add_column("checkout_jobs", sa.Column("request_id", sa.String(32)))
    op.add_column("checkout_jobs", sa.Column("result_since", sa.DateTime()))
    op.execute("""UPDATE checkout_jobs j SET result_since = CURRENT_TIMESTAMP AT TIME ZONE 'UTC'
                  FROM payments p WHERE p.order_id=j.order_id AND p.status IN ('SUCCESS','FAILED')""")


def downgrade():
    op.drop_column("checkout_jobs", "result_since")
    op.drop_column("checkout_jobs", "request_id")
