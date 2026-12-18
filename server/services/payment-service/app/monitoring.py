from datetime import datetime, timedelta
from app.db.database import SessionLocal
from app.model.payment import CheckoutJob, Payment, PaymentStatus


def snapshot():
    with SessionLocal() as db:
        overdue = db.query(Payment).join(CheckoutJob, Payment.order_id == CheckoutJob.order_id).filter(
            CheckoutJob.result_since < datetime.utcnow() - timedelta(minutes=2))
        return {"undelivered_results": overdue.count(),
                "paid_awaiting_ack": overdue.filter(Payment.status == PaymentStatus.SUCCESS).count()}
