from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class CreateOrderRequestSchema(BaseModel):
    booking_code: str = Field(..., min_length=4, max_length=20)
    customer_phone: str = Field(
        default="9999999999",
        pattern=r"^\d{10}$",
        description="10-digit customer phone required by Cashfree Checkout",
    )


class CreateOrderResponseSchema(BaseModel):
    payment_id: int
    booking_code: str
    gateway_order_id: str
    payment_session_id: str
    amount: Decimal
    currency: str = "INR"
    status: str
    cashfree_env: str


class VerifyPaymentRequestSchema(BaseModel):
    order_id: str = Field(..., min_length=4, max_length=100)


class PaymentResultResponseSchema(BaseModel):
    booking_code: str
    booking_status: str
    slot_status: str
    gateway_order_id: str
    gateway_payment_id: str | None
    payment_status: str
    amount: Decimal
    message: str
    created_at: datetime | None = None
