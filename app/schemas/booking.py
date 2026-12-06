from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class HoldBookingRequest(BaseModel):
    slot_id: int = Field(..., gt=0)


class BookingResponse(BaseModel):
    id: int
    booking_code: str
    user_id: int
    slot_id: int
    venue_id: int
    venue_name: str
    sport: str
    city: str
    start_time: datetime
    end_time: datetime
    amount: Decimal
    status: str
    hold_expires_at: datetime | None
    created_at: datetime
