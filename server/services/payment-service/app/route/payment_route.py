from datetime import datetime, timezone, timedelta
import json
import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import extract, func
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.model.payment import Payment, PaymentStatus
from app.schema.payment import PaymentCreate, PaymentOut, GetUserTotalRevenueResponse, CreatePaymentResponse, RevenueOverviewResponse, PaymentHistoryResponse
from app.core.cashfree import CashfreeClient
from app.core.recovery import reconcile
from app.model.payment import CheckoutJob
from shared.internal import require_service
from sqlalchemy.exc import IntegrityError
from uuid import UUID
from app.core.config import CASHFREE_BASE_URL
from shared.dependencies import TokenData, get_current_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["Payment Service"])
webhook_router = APIRouter(tags=["Cashfree Webhook"])


@router.get("/total-revenue")
async def get_total_revenue(request: Request, db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if current_user.role != "ADMIN":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    total_revenue = db.query(Payment).filter(Payment.status == PaymentStatus.SUCCESS).with_entities(
        func.sum(Payment.amount)
    ).scalar() or 0.0
    return {"total_revenue": float(total_revenue)}

@router.get("/user-total-revenue", response_model=GetUserTotalRevenueResponse, summary="total revenue and average", description="Get total revenue for a specific user and their average transaction value")
async def get_user_total_revenue(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    if not current_user.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    total_revenue = db.query(Payment).filter(
        Payment.user_id == current_user.user_id,
        Payment.status == PaymentStatus.SUCCESS
    ).with_entities(
        func.sum(Payment.amount)
    ).scalar() or 0.0

    avg_transaction_value = db.query(Payment).filter(
        Payment.user_id == current_user.user_id,
        Payment.status == PaymentStatus.SUCCESS
    ).with_entities(
        func.avg(Payment.amount)
    ).scalar() or 0.0

    return {
        "total_revenue": total_revenue,
        "average_transaction_value": avg_transaction_value
    }

@router.get("/user-revenue-summary", response_model=RevenueOverviewResponse, summary="user revenue summary", description="Get revenue summary for specific users")
async def get_user_revenue_summary(
    db: Session = Depends(get_db),
    current_user: TokenData = Depends(get_current_user)
):
    if not current_user.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    current_year = datetime.utcnow().year

    rows = (
        db.query(
            extract("month", Payment.created_at).label("month"),
            func.sum(Payment.amount).label("revenue"),
        ).filter(
            extract("year", Payment.created_at) == current_year,
            Payment.user_id == current_user.user_id,
            Payment.status == "SUCCESS",
        ).group_by(
            extract("month", Payment.created_at)
        ).all()
    )

    months = [
            "Jan","Feb","Mar","Apr","May","Jun",
            "Jul","Aug","Sep","Oct","Nov","Dec"
    ]

    revenue = [0] * 12
    
    for row in rows:
        revenue[int(row.month) - 1] = float(row.revenue)
    
    return {
        "current_year": current_year,
        "total_revenue": sum(revenue),
        "data": [
            {
                "month": months[i],
                "revenue": revenue[i]
            }
            for i in range(12)
        ]
    }

@router.get("/admin/revenue-overview", response_model=RevenueOverviewResponse, summary="Revenue Overview", description="Get revenue overview for the current year, this endpoint is restricted to admin users only")
async def revenue_overview(request: Request, db: Session = Depends(get_db), current_user: TokenData = Depends(get_current_user)):
    if current_user.role != 'ADMIN':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have permission to access this resource")

    current_year = datetime.utcnow().year

    rows = (
        db.query(
            extract("month", Payment.created_at).label("month"),
            func.sum(Payment.amount).label("revenue"),
        ).filter(
            extract("year", Payment.created_at) == current_year,
            Payment.status == "SUCCESS",
        ).group_by(
            extract("month", Payment.created_at)
        ).all()
    )

    months = [
        "Jan","Feb","Mar","Apr","May","Jun",
        "Jul","Aug","Sep","Oct","Nov","Dec"
    ]

    revenue = [0] * 12

    for row in rows:
        revenue[int(row.month) - 1] = float(row.revenue)

    return {
        "current_year": current_year,
        "total_revenue": sum(revenue),
        "data": [
            {
                "month": months[i],
                "revenue": revenue[i]
            }
            for i in range(12)
        ]
    }

@webhook_router.post("/internal/payments", response_model=CreatePaymentResponse,
                     dependencies=[Depends(require_service("ORDER"))])
async def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)):
    order_id = str(payload.order_id)
    if payload.expires_at.astimezone(timezone.utc) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Inventory reservation expired. Restart checkout.")
    payment = db.query(Payment).filter_by(order_id=order_id).first()
    if not payment:
        payment = Payment(order_id=order_id, user_id=payload.user_id, amount=payload.amount,
                          provider="cashfree", status=PaymentStatus.PENDING)
        db.add(payment)
        db.add(CheckoutJob(order_id=order_id, due_at=datetime.utcnow() + timedelta(seconds=60)))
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
        result = await CashfreeClient.create_order(
            order_id=order_id, user_id=payload.user_id, amount=float(payload.amount),
            expires_at=payload.expires_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
            customer_name=payload.customer_name, customer_email=payload.customer_email,
            customer_phone=payload.customer_phone)
        payment = db.query(Payment).filter_by(order_id=order_id).with_for_update().one()
        if payment.status != PaymentStatus.PENDING or result["order_status"] != "ACTIVE":
            raise HTTPException(409, "Payment session unavailable. Check order history.")
        payment.transaction_id = result["cf_order_id"]
        payment.payment_session_id = result["payment_session_id"]
        db.commit()
    return CreatePaymentResponse(
        payment_session_id=payment.payment_session_id, order_id=order_id,
        payment_mode="sandbox" if "sandbox" in CASHFREE_BASE_URL.lower() else "production",
        transaction_id=payment.transaction_id, status=payment.status)


@router.post("/webhook")
@webhook_router.post("/webhook/cashfree")
async def handle_cashfree_webhook(request: Request, db: Session = Depends(get_db)):
    raw = (await request.body()).decode()
    if not CashfreeClient.verify_signature(raw, request.headers.get("x-webhook-timestamp"),
                                            request.headers.get("x-webhook-signature")):
        raise HTTPException(401, "Invalid webhook signature")
    try:
        order_id = str(UUID(json.loads(raw)["data"]["order"]["order_id"]))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Invalid payment notification")
    if not db.query(Payment).filter_by(order_id=order_id).first():
        raise HTTPException(404, "Unknown payment")
    db.close()
    # The webhook triggers a server-to-server check of the full order and currency.
    await reconcile(order_id)
    return {"status": "PROCESSED"}


def owned(payment, user):
    if not payment or (payment.user_id != user.user_id and user.role != "ADMIN"):
        raise HTTPException(404, "Payment not found")
    return payment


@router.get("/history/{user_id}", response_model=PaymentHistoryResponse)
def history(user_id: str, user: TokenData = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.user_id != user_id and user.role != "ADMIN":
        raise HTTPException(403, "Access denied")
    rows = db.query(Payment).filter_by(user_id=user_id).order_by(Payment.created_at.desc()).all()
    return PaymentHistoryResponse(count=len(rows), payments=rows)


@router.get("/status/{transaction_id}", response_model=PaymentOut)
def by_transaction(transaction_id: str, user: TokenData = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    return owned(db.query(Payment).filter_by(transaction_id=transaction_id).first(), user)


@router.get("/{order_id}", response_model=PaymentOut)
def by_order(order_id: str, user: TokenData = Depends(get_current_user), db: Session = Depends(get_db)):
    return owned(db.query(Payment).filter_by(order_id=order_id).first(), user)


@router.post("/verify/{order_id}")
async def verify_payment(order_id: UUID, user: TokenData = Depends(get_current_user),
                         db: Session = Depends(get_db)):
    key = str(order_id)
    payment = by_order(key, user, db)
    if payment.status == PaymentStatus.PENDING:
        db.close()
        await reconcile(key)
        payment = by_order(key, user, db)
    return {"status": payment.status.value, "order_id": key,
            "transaction_id": payment.transaction_id, "amount": float(payment.amount),
            "sync_pending": db.get(CheckoutJob, key) is not None}
