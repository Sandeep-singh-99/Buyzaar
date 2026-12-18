from datetime import datetime, timedelta, timezone
from app.db.database import SessionLocal
from app.model.order import Order


def snapshot():
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=20)
    with SessionLocal() as db:
        return {"long_pending_orders": db.query(Order).filter(
            Order.status == "pending", Order.created_at < cutoff).count(),
            "paid_orders_in_review": db.query(Order).filter_by(status="payment_review").count()}
