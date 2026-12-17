from decimal import Decimal
from uuid import UUID
from datetime import datetime
from typing import List, Optional, Any
from pydantic import AwareDatetime, BaseModel, Field
from app.model.payment import PaymentStatus


class PaymentCreate(BaseModel):
    order_id: UUID
    user_id: str = Field(min_length=1)
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    customer_name: str
    customer_email: str
    customer_phone: str
    expires_at: AwareDatetime


class PaymentOut(BaseModel):
    id: str
    order_id: str
    user_id: str
    amount: float
    provider: str
    transaction_id: Optional[str] = None
    status: PaymentStatus
    created_at: datetime

    class Config:
        from_attributes = True


class CreatePaymentResponse(BaseModel):
    payment_session_id: str
    payment_mode: str
    order_id: str
    transaction_id: Optional[str] = None
    status: PaymentStatus
    payment_record: Optional[Any] = None


class PaymentHistoryResponse(BaseModel):
    count: int
    payments: list[PaymentOut]


class MonthlyRevenue(BaseModel):
    month: str
    revenue: float

class RevenueOverviewResponse(BaseModel):
    current_year: int
    total_revenue: float
    data: List[MonthlyRevenue]

class GetUserTotalRevenueResponse(BaseModel):
    total_revenue: float
    average_transaction_value: float