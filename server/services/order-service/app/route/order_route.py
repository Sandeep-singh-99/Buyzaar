from math import ceil

from fastapi import Header, APIRouter, Depends, HTTPException, status, Request, Query
from sqlalchemy.orm import Session
from typing import List
from uuid import UUID

from app.db.database import get_db
from app.model.order import Order
from app.schema.order import (
    OrderCreate,
    OrderResponse,
    OrderCreateResponse,
    PaymentStatusCallback,
    AdminOrderResponse,
    AdminOrderSummaryPage,
    OrderHistoryResponse,
    OrderHistoryItemResponse,
    OrderHistoryAddressSchema,
)
from app.services import checkout
from shared.internal import require_service
from shared.dependencies import get_current_user, TokenData


router = APIRouter()
internal = APIRouter(prefix="/internal", dependencies=[Depends(require_service("PAYMENT"))])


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
    checkout_key: UUID = Header(alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    return checkout.checkout(db, order_data, current_user, str(checkout_key))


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
    return checkout.apply_payment(db, id, payload)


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
    return checkout.cancel(db, id, current_user)
