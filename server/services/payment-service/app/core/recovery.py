import asyncio
import logging
from datetime import datetime, timedelta

from shared.observability import reference, request_id
from fastapi import HTTPException

from app.core.cashfree import CashfreeClient, validate_order
from app.core.http_client import deliver
from app.repositories import payments
from app.services.states import next_status
from app.db.database import SessionLocal
from app.model.payment import CheckoutJob, Payment, PaymentStatus

logger = logging.getLogger(__name__)


async def reconcile(order_id):
    # Never hold database locks across provider calls.
    try:
        data = await CashfreeClient.get_order(order_id)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        # A provider session may never have been created after a timeout.
        with SessionLocal() as db:
            payment = db.query(Payment).filter_by(order_id=order_id).with_for_update().one()
            if (payment.status != PaymentStatus.PENDING or payment.payment_session_id
                    or payment.created_at > datetime.utcnow() - timedelta(minutes=16)):
                raise
            payments.queue_result(db, payment, PaymentStatus.FAILED)
            db.commit()
            return
    with SessionLocal() as db:
        payment = db.query(Payment).filter_by(order_id=order_id).with_for_update().one_or_none()
        if not payment:
            raise HTTPException(404, "Unknown payment")
        validate_order(data, order_id, payment.amount)
        target = next_status(payment.status, data.get("order_status"))
        if target == payment.status:
            return
        provider_id = str(data["cf_order_id"])
        if payment.transaction_id and payment.transaction_id != provider_id:
            raise HTTPException(409, "Provider identifier does not match checkout")
        payment.transaction_id = provider_id
        payments.queue_result(db, payment, target)
        db.commit()


async def process_job(order_id):
    with SessionLocal() as db:
        job = db.get(CheckoutJob, order_id)
        token = reference.set(request_id(job.request_id if job else None))
    try:
        await run_job(order_id)
    except Exception as exc:
        logger.warning("Checkout retry request_id=%s error=%s", reference.get(), type(exc).__name__)
        raise
    finally:
        reference.reset(token)


async def run_job(order_id):
    with SessionLocal() as db:
        payment = db.query(Payment).filter_by(order_id=order_id).one()
        pending = payment.status == PaymentStatus.PENDING
    if pending:
        await reconcile(order_id)
    with SessionLocal() as db:
        payment = db.query(Payment).filter_by(order_id=order_id).one()
        if payment.status == PaymentStatus.PENDING:
            return
        result = dict(order_id=order_id, amount=str(payment.amount), user_id=payment.user_id,
                      status=payment.status.value, transaction_id=payment.transaction_id or order_id)
    await deliver(result)
    with SessionLocal() as db:
        current = db.query(Payment).filter_by(order_id=order_id).with_for_update().one()
        if current.status.value == result["status"]:
            db.query(CheckoutJob).filter_by(order_id=order_id).delete()
            db.commit()


async def run_worker():
    while True:
        try:
            with SessionLocal() as db:
                now = datetime.utcnow()
                jobs = db.query(CheckoutJob).filter(CheckoutJob.due_at <= now).order_by(
                    CheckoutJob.due_at).limit(5).with_for_update(skip_locked=True).all()
                ids = [j.order_id for j in jobs]
                for job in jobs:
                    job.due_at = now + timedelta(seconds=75)
                db.commit()
            results = await asyncio.gather(*(process_job(i) for i in ids), return_exceptions=True)
            for key, result in zip(ids, results):
                if isinstance(result, Exception):
                    logger.warning("Checkout %s will retry (%s)", key, type(result).__name__)
        except Exception:
            logger.exception("Checkout worker could not claim jobs")
        await asyncio.sleep(3)
