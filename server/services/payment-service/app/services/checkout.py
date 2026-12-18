import json
from shared.observability import logger, reference
from app.model.payment import CheckoutJob
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.core.cashfree import CashfreeClient
from app.core.config import CASHFREE_BASE_URL
from app.core.recovery import reconcile
from app.model.payment import PaymentStatus
from app.repositories import payments
from app.schema.payment import CreatePaymentResponse


async def start(db, payload):
    order_id = str(payload.order_id)
    if payload.expires_at.astimezone(timezone.utc) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Inventory reservation expired. Restart checkout.")
    payment = payments.find(db, order_id)
    if not payment:
        payment = payments.stage_checkout(db, order_id, payload)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Checkout already started. Retry shortly.")
    if payment.user_id != payload.user_id or payment.amount != payload.amount:
        raise HTTPException(409, "Payment details do not match this order")
    if payment.status != PaymentStatus.PENDING:
        raise HTTPException(409, "Payment is closed. Check your order history.")
    if not payment.payment_session_id:
        db.rollback()
        expiry = max(
            payload.expires_at.astimezone(timezone.utc),
            datetime.now(timezone.utc) + timedelta(minutes=16),
        )
        result = await CashfreeClient.create_order(
            order_id=order_id, user_id=payload.user_id, amount=payload.amount,
            expires_at=expiry.strftime("%Y-%m-%dT%H:%M:%SZ"),
            customer_name=payload.customer_name, customer_email=payload.customer_email,
            customer_phone=payload.customer_phone)
        payment = payments.find(db, order_id, lock=True)
        if payment.status != PaymentStatus.PENDING or result["order_status"] != "ACTIVE":
            raise HTTPException(409, "Payment session unavailable. Check order history.")
        payment.transaction_id = result["cf_order_id"]
        payment.payment_session_id = result["payment_session_id"]
        db.commit()
    return CreatePaymentResponse(
        payment_session_id=payment.payment_session_id, order_id=order_id,
        payment_mode="sandbox" if "sandbox" in CASHFREE_BASE_URL.lower() else "production",
        transaction_id=payment.transaction_id, status=payment.status)


async def webhook(db, raw, headers):
    if not CashfreeClient.verify_signature(raw, headers.get("x-webhook-timestamp"),
                                            headers.get("x-webhook-signature")):
        raise HTTPException(401, "Invalid webhook signature")
    try:
        data = json.loads(raw)["data"]
        order_id = str(UUID(data["order"]["order_id"]))
        event = data.get("payment") or {}
        if not isinstance(event, dict):
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Invalid payment notification")
    if not payments.find(db, order_id):
        raise HTTPException(404, "Unknown payment")
    job = db.get(CheckoutJob, order_id)
    if job and job.request_id:
        logger.info(json.dumps({"event": "cashfree_webhook", "request_id": reference.get(),
                                "checkout_reference": job.request_id}))
    payments.record_attempt(db, order_id, event)
    db.commit()
    # The webhook triggers a server-to-server check of the full order and currency.
    await reconcile(order_id)
    return {"status": "PROCESSED"}


async def verify(db, order_id, user):
    payment = payments.find(db, order_id)
    if not payment or (payment.user_id != user.user_id and user.role != "ADMIN"):
        raise HTTPException(404, "Payment not found")
    if payment.status == PaymentStatus.PENDING:
        db.rollback()
        await reconcile(order_id)
        db.expire_all()
    return payment
