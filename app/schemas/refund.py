from decimal import Decimal

from pydantic import BaseModel, Field


class CancelBookingRequest(BaseModel):
    reason: str | None = Field(default="Cancelled by user", max_length=255)


class CancelBookingResponse(BaseModel):
    booking_code: str
    booking_status: str
    slot_status: str
    refund_percent: int
    refund_amount: Decimal
    refund_status: str | None
    message: str
