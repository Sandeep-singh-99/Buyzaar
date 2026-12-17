import hashlib
import json
import logging
from datetime import datetime, timezone

from fastapi import HTTPException

from app.core.http_client import post, PRODUCT, CART, PAYMENT
from app.model.order import Order, OrderItem, PaymentStatus
from app.repositories import orders
from app.schema.order import OrderCreateResponse
from shared.money import rupees

logger = logging.getLogger(__name__)


def request_identity(data):
    quantities = {}
    for line in data.items:
        quantities[line.product_id] = quantities.get(line.product_id, 0) + line.quantity
    address = data.shipping_address.model_dump() if data.shipping_address else None
    canonical = json.dumps([quantities, address], sort_keys=True, separators=(",", ":"))
    return quantities, hashlib.sha256(canonical.encode()).hexdigest()


def build_order(attempt, quantities, address, hold):
    items = []
    remaining = quantities.copy()
    for line in hold["items"]:
        product_id = line["product_id"]
        quantity = remaining.pop(product_id, None)
        if quantity is None or line["quantity"] != quantity:
            raise HTTPException(502, "Product quantities did not match the basket.")
        price = rupees(line["price"])
        if price <= 0:
            raise HTTPException(409, "Product pricing unavailable.")
        items.append(OrderItem(product_id=product_id, quantity=quantity, price=price,
                               product_name=line["product_name"], product_image=line.get("product_image"),
                               subtotal=price * quantity))
    if remaining:
        raise HTTPException(502, "Product service returned an incomplete basket.")
    attempt.expires_at = datetime.fromisoformat(hold["expires_at"])
    order = Order(id=attempt.order_id, user_id=attempt.user_id, items=items,
                  order_number=f"ORD-{datetime.now(timezone.utc):%Y%m%d}-{attempt.order_id[:12].upper()}",
                  total_amount=rupees(sum(item.subtotal for item in items)),
                  payment_status=PaymentStatus.PENDING, status="pending")
    if address:
        order.shipping_name = address.name
        order.shipping_address1 = ", ".join(filter(None, [address.address_line1, address.address_line2]))
        order.shipping_city = address.city
        order.shipping_state = address.state
        order.shipping_postal_code = address.postal_code
        order.shipping_country = address.country
        order.shipping_phone = address.phone
        order.shipping_email = address.email
    return order


def checkout(db, data, user, key):
    if not user.user_id:
        raise HTTPException(401, "User identity could not be verified")
    quantities, fingerprint = request_identity(data)
    attempt = orders.claim(db, user.user_id, key, fingerprint)
    if attempt.fingerprint != fingerprint:
        raise HTTPException(409, "This checkout key belongs to a different basket or address.")
    order = db.get(Order, attempt.order_id)
    if order is None:
        hold = post(PRODUCT, f"reservations/{attempt.order_id}", {"quantities": quantities})
        order = build_order(attempt, quantities, data.shipping_address, hold)
        db.add(order)
        db.commit()
        # The order must be durable before Payment can create a provider session.
        attempt = orders.lock_checkout(db, user.user_id, key)
    if order.status != "pending" or attempt.expires_at <= datetime.now(timezone.utc):
        return OrderCreateResponse(message="Check the existing payment status", order=order)
    if not attempt.session_id:
        result = post(PAYMENT, "payments", {
            "order_id": order.id, "user_id": user.user_id,
            "amount": str(order.total_amount), "expires_at": attempt.expires_at.isoformat(),
            "customer_name": order.shipping_name or user.email,
            "customer_email": order.shipping_email or user.email,
            "customer_phone": order.shipping_phone or "9999999999",
        })
        attempt.session_id = result["payment_session_id"]
        attempt.mode = result["payment_mode"]
        db.commit()
    return OrderCreateResponse(message="Checkout ready", order=order,
                               payment_session_id=attempt.session_id, payment_mode=attempt.mode)


def apply_payment(db, id, payload):
    order = orders.lock_order(db, id)
    if not order:
        raise HTTPException(404, "Order not found")
    if payload.amount != order.total_amount or payload.user_id != order.user_id:
        raise HTTPException(409, "Payment does not match order")
    if order.status == "payment_review":
        return {"state": "payment_review"}
    if payload.status == "FAILED":
        if order.status == "pending":
            post(PRODUCT, f"reservations/{id}/release")
            order.status = "payment_failed"
            order.payment_status = PaymentStatus.CANCELLED
            db.commit()
        return {"state": order.status}
    if order.status in ("shipped", "delivered"):
        return {"state": order.status}
    if order.payment_status != PaymentStatus.CONFIRMED:
        try:
            post(PRODUCT, f"reservations/{id}/confirm")
            order.status = "confirmed"
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            # A late payment must be visible to support, never silently fulfilled.
            order.status = "payment_review"
            logger.error("Paid order %s needs manual inventory/refund review", id)
        order.payment_status = PaymentStatus.CONFIRMED
        db.commit()
    if order.status == "confirmed":
        # A failed cart call leaves the payment outbox entry pending for redelivery.
        post(CART, f"purchases/{id}", {
            "user_id": order.user_id, "created_at": order.created_at.isoformat(),
            "quantities": {i.product_id: i.quantity for i in order.items},
        })
    return {"state": order.status}


def cancel(db, id, current_user):
    order = orders.lock_order(db, id)
    if not order:
        raise HTTPException(
            status_code=404,
            detail="Order not found"
        )

    if order.user_id != current_user.user_id and current_user.role != "ADMIN":
        raise HTTPException(
            status_code=403,
            detail="Access denied"
        )

    if order.status != "pending":
        raise HTTPException(409, "Only pending orders can be cancelled")
    post(PRODUCT, f"reservations/{order.id}/release")

    order.status = "cancelled"
    order.payment_status = PaymentStatus.CANCELLED

    db.commit()
    return order
