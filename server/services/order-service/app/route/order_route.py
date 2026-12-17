from math import ceil

from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, timezone, timedelta
import uuid
import logging
from decimal import Decimal

from app.db.database import get_db
from app.model.order import Order, OrderItem, PaymentStatus
from app.schema.order import (
    OrderCreate,
    OrderResponse,
    OrderCreateResponse,
    OrderStatusUpdate,
    PaymentStatusCallback,
    AdminOrderResponse,
    AdminOrderSummaryPage,
    OrderHistoryResponse,
    OrderHistoryItemResponse,
    OrderHistoryAddressSchema,
)
from app.core.http_client import post, PRODUCT, CART, PAYMENT
from shared.internal import require_service
from shared.dependencies import get_current_user, TokenData

logger = logging.getLogger("order_service")

router = APIRouter()
internal = APIRouter(prefix="/internal", dependencies=[Depends(require_service("PAYMENT"))])


def generate_order_number() -> str:
    today_str = datetime.utcnow().strftime("%Y%m%d")
    unique_suffix = uuid.uuid4().hex[:6].upper()
    return f"ORD-{today_str}-{unique_suffix}"


@router.post(
    "",
    response_model=OrderCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create Order and Initiate Payment",
    description="Validates product pricing from Product Service, creates Order and OrderItems, and calls Payment Service."
)
@router.post(
    "/",
    response_model=OrderCreateResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False
)
def create_order(
    order_data: OrderCreate,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    if not current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User identity could not be verified from token"
        )

    if not order_data.items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Order must contain at least one item"
        )

    quantities = {}
    for item in order_data.items:
        quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity
    sa = order_data.shipping_address
    if sa and sa.address_line2:
        sa.address_line1 = f"{sa.address_line1}, {sa.address_line2}"
        sa.address_line2 = None
    # Resume the same checkout after a network error without holding stock twice.
    recent = db.query(Order).filter(
        Order.user_id == current_user.user_id, Order.status == "pending",
        Order.created_at >= datetime.now(timezone.utc) - timedelta(minutes=15)
    ).order_by(Order.created_at.desc()).first()
    if recent and {i.product_id: i.quantity for i in recent.items} == quantities:
        if (recent.shipping_address or {}) == (sa.model_dump() if sa else {}):
            try:
                hold = post(PRODUCT, f"reservations/{recent.id}", {"quantities": quantities})
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
            else:
                return start_payment(recent, current_user, hold["expires_at"])

    order_id = str(uuid.uuid4())
    hold = post(PRODUCT, f"reservations/{order_id}", {"quantities": quantities})
    validated_items = hold["items"]
    total_amount = Decimal("0.00")
    for item in validated_items:
        price = Decimal(str(item["price"])).quantize(Decimal("0.01"))
        if price <= 0:
            post(PRODUCT, f"reservations/{order_id}/release")
            raise HTTPException(409, "Product pricing unavailable")
        item["price"] = price
        item["subtotal"] = price * item["quantity"]
        total_amount += item["subtotal"]

    order_number = generate_order_number()

    try:
        new_order = Order(
            id=order_id,
            user_id=current_user.user_id,
            order_number=order_number,
            total_amount=total_amount,
            payment_status=PaymentStatus.PENDING,
            status="pending",
            shipping_name=sa.name if sa else None,
            shipping_address1=sa.address_line1 if sa else None,
            shipping_city=sa.city if sa else None,
            shipping_state=sa.state if sa else None,
            shipping_postal_code=sa.postal_code if sa else None,
            shipping_country=sa.country if sa else "India",
            shipping_phone=sa.phone if sa else None,
            shipping_email=sa.email if sa else None,
        )
        db.add(new_order)
        db.flush()  # Populates new_order.id

        # Create OrderItem records
        for v_item in validated_items:
            order_item = OrderItem(
                order_id=new_order.id,
                product_id=v_item["product_id"],
                product_name=v_item["product_name"],
                product_image=v_item["product_image"],
                price=v_item["price"],
                quantity=v_item["quantity"],
                subtotal=v_item["subtotal"]
            )
            db.add(order_item)

        db.commit()
        db.refresh(new_order)
        logger.info(f"Order created successfully: id={new_order.id}, order_number={order_number}")

    except Exception as e:
        db.rollback()
        post(PRODUCT, f"reservations/{order_id}/release")
        logger.error(f"Failed to create order transaction: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save order to database"
        )

    return start_payment(new_order, current_user, hold["expires_at"])


def start_payment(order, user, expires_at):
    # Only this authenticated, owner-scoped order can supply a payment snapshot.
    result = post(PAYMENT, "payments", {
        "order_id": order.id, "user_id": user.user_id,
        "amount": str(order.total_amount), "expires_at": expires_at,
        "customer_name": order.shipping_name or user.email,
        "customer_email": order.shipping_email or user.email,
        "customer_phone": order.shipping_phone or "9999999999",
    })
    return OrderCreateResponse(
        message="Checkout ready", order=order,
        payment_session_id=result["payment_session_id"], payment_mode=result["payment_mode"]
    )


@router.get(
    "",
    response_model=List[OrderResponse],
    summary="Get User Orders",
    description="Retrieve all orders for the currently logged-in user."
)
@router.get(
    "/",
    response_model=List[OrderResponse],
    include_in_schema=False
)
async def get_orders(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    orders = db.query(Order).filter(Order.user_id == current_user.user_id).order_by(Order.created_at.desc()).all()
    return orders


@router.get(
    "/history",
    response_model=List[OrderHistoryResponse],
    summary="Get User Order History for UI",
    description="Retrieve order history formatted specifically for the client Profile OrderHistoryList component."
)
async def get_user_order_history(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    if not current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User identity could not be verified from token"
        )

    orders = db.query(Order).filter(Order.user_id == current_user.user_id).order_by(Order.created_at.desc()).all()

    result = []
    for order in orders:
        formatted_items = []
        for item in order.items:
            img_url = item.product_image or "https://images.unsplash.com/photo-1505740420928-5e560c06d30e?auto=format&fit=crop&q=80&w=400"
            sub = float(item.subtotal) if item.subtotal else float(item.price * item.quantity)
            cat = getattr(item, "category", None) or "Electronics & Tech"
            var = getattr(item, "variant", None)
            sku_val = getattr(item, "sku", None) or f"SKU-{item.product_id[:8].upper()}"

            formatted_items.append(
                OrderHistoryItemResponse(
                    id=item.id,
                    order_id=item.order_id,
                    product_id=item.product_id,
                    name=item.product_name,
                    image=img_url,
                    price=float(item.price),
                    quantity=item.quantity,
                    category=cat,
                    variant=var,
                    sku=sku_val,
                    subtotal=sub,
                )
            )

        item_count = sum(it.quantity for it in order.items)
        date_str = order.created_at.strftime("%B %d, %Y") if order.created_at else "Unknown Date"

        raw_pay_status = str(order.payment_status.value if hasattr(order.payment_status, "value") else order.payment_status).upper()
        if raw_pay_status in ("CONFIRMED", "SUCCESS"):
            pay_status = "SUCCESS"
        elif raw_pay_status in ("CANCELLED", "FAILED"):
            pay_status = "FAILED"
        else:
            pay_status = "PENDING"

        shipping_addr = OrderHistoryAddressSchema(
            name=order.shipping_name or "Customer",
            street=order.shipping_address1 or "",
            city=order.shipping_city or "",
            state=order.shipping_state or "",
            zipCode=order.shipping_postal_code or "",
            country=order.shipping_country or "United States",
            phone=order.shipping_phone,
            email=order.shipping_email
        )

        pay_provider = getattr(order, "payment_provider", None) or "Cashfree Payment Gateway"

        result.append(
            OrderHistoryResponse(
                id=order.id,
                orderNumber=order.order_number,
                date=date_str,
                totalAmount=float(order.total_amount),
                itemCount=item_count,
                paymentStatus=pay_status,
                paymentProvider=pay_provider,
                orderStatus=order.status.lower() if order.status else "pending",
                items=formatted_items,
                shippingAddress=shipping_addr
            )
        )

    return result


@router.get('/total-orders')

async def get_total_orders(request: Request, db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if current_user.role != "ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    total_orders = db.query(Order).count()
    return {"total_orders": total_orders}


@router.get("/user-total-orders", summary="Get Total Orders for Current User", description="Retrieve the total number of orders placed by the currently logged-in user.")
async def get_user_total_orders(request: Request, db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if not current_user.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User identity could not be verified from token")

    total_orders = db.query(Order).filter(Order.user_id == current_user.user_id).count()
    return {"total_orders": total_orders}



@router.get(
    "/admin",
    response_model=List[OrderResponse],
    summary="Admin: Get All Orders",
    description="Retrieve all system orders (Admin role required)."
)
async def get_admin_orders(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    if current_user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )

    orders = db.query(Order).order_by(Order.created_at.desc()).all()
    return orders

@router.get("/admin/lastest-orders", response_model=List[AdminOrderResponse], summary="Admin: Get Latest Orders", description="Retrieve the 5 most recent orders for admin dashboard.")
async def get_latest_orders(request: Request, db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if current_user.role != 'ADMIN':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    latest_orders = db.query(Order).order_by(Order.created_at.desc()).limit(5).all()

    return [
        AdminOrderResponse(
            order_id=order.id,
            order_number=order.order_number,
            date=order.created_at,
            customer_name=order.shipping_name,
            items=len(order.items),
            status=order.status,
            total=order.total_amount,
        )
        for order in latest_orders
    ]


@router.get("/admin/summary", response_model=AdminOrderSummaryPage, summary="Admin: Get Orders Summary", description="Retrieve a summary of all orders for admin dashboard.")
async def get_admin_orders_summary(request: Request, page: int = Query(1, ge=1), limit: int = Query(10, ge=1, le=100), db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if current_user.role != 'ADMIN':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    total = db.query(Order).count()

    orders = (db.query(Order).order_by(Order.created_at.desc()).offset((page - 1) * limit).limit(limit).all())

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": ceil(total / limit),
        "orders": [
            AdminOrderResponse(
                order_id=order.id,
                order_number=order.order_number,
                date=order.created_at,
                customer_name=order.shipping_name,
                items=len(order.items),
                status=order.status,
                total=order.total_amount,
            )
            for order in orders
        ],
    }

@router.get(
    "/user/{user_id}",
    response_model=List[OrderResponse],
    summary="Get Orders By User ID",
    description="Fetch orders for a specific user ID."
)
async def get_orders_by_user_id(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    # Allow user to view their own orders, or admin to view any user's orders
    if current_user.user_id != user_id and current_user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )

    orders = db.query(Order).filter(Order.user_id == user_id).order_by(Order.created_at.desc()).all()
    return orders


@router.get(
    "/{id}",
    response_model=OrderResponse,
    summary="Get Order Details By Order ID",
    description="Fetch single order details."
)
async def get_order_by_id(
    id: str,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    order = db.query(Order).filter(Order.id == id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != current_user.user_id and current_user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )

    return order


@internal.post("/orders/{id}/payment-status")
def update_payment_status(id: str, payload: PaymentStatusCallback, db: Session = Depends(get_db)):
    order = db.query(Order).filter_by(id=id).with_for_update().one_or_none()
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


@router.patch(
    "/{id}/cancel",
    response_model=OrderResponse,
    summary="Cancel Order",
    description="Cancel an existing pending order."
)
def cancel_order(
    id: str,
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    order = db.query(Order).filter(Order.id == id).with_for_update().first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    if order.user_id != current_user.user_id and current_user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied"
        )

    if order.status != "pending":
        raise HTTPException(409, "Only pending orders can be cancelled")
    post(PRODUCT, f"reservations/{order.id}/release")

    order.status = "cancelled"
    order.payment_status = PaymentStatus.CANCELLED

    try:
        db.commit()
        db.refresh(order)
        logger.info(f"Order cancelled: id={id}")
        return order
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to cancel order_id={id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to cancel order"
        )
