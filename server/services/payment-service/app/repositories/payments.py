from datetime import datetime, timedelta

from shared.observability import reference
from sqlalchemy.dialects.postgresql import insert

from app.model.payment import AttemptEvent, CheckoutJob, Payment, PaymentStatus


def find(db, order_id, *, lock=False):
    query = db.query(Payment).filter_by(order_id=order_id)
    return (query.with_for_update() if lock else query).one_or_none()


def stage_checkout(db, order_id, payload):
    payment = Payment(order_id=order_id, user_id=payload.user_id, amount=payload.amount,
                      provider="cashfree", status=PaymentStatus.PENDING)
    db.add(payment)
    db.add(CheckoutJob(order_id=order_id, request_id=reference.get(), due_at=datetime.utcnow() + timedelta(minutes=1)))
    return payment


def record_attempt(db, order_id, event):
    attempt_id, status = event.get("cf_payment_id"), event.get("payment_status")
    if attempt_id and status:
        db.execute(insert(AttemptEvent).values(
            order_id=order_id, attempt_id=str(attempt_id), status=str(status)
        ).on_conflict_do_nothing())


def queue_result(db, payment, status):
    payment.status = status
    now = datetime.utcnow()
    job = db.get(CheckoutJob, payment.order_id)
    if job:
        job.result_since = job.result_since or now
        job.due_at = now
    else:
        db.add(CheckoutJob(order_id=payment.order_id, request_id=reference.get() or None,
                           result_since=now, due_at=now))
