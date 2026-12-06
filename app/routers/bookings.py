from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.schemas.booking import BookingResponse, HoldBookingRequest
from app.schemas.refund import CancelBookingRequest, CancelBookingResponse
from app.services.booking_service import (
    get_booking_by_code,
    hold_slot,
    list_user_bookings,
    to_booking_response,
)
from app.services.refund_service import cancel_booking
from app.utils.dependencies import get_current_user

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.post("/hold", response_model=BookingResponse, status_code=status.HTTP_201_CREATED)
def create_hold(
    payload: HoldBookingRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BookingResponse:
    """Hold an available slot for 10 minutes before payment."""
    booking = hold_slot(db, current_user, payload.slot_id)
    return to_booking_response(booking)


@router.get("/my", response_model=list[BookingResponse])
def get_my_bookings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[BookingResponse]:
    """List all bookings belonging to the current user."""
    bookings = list_user_bookings(db, current_user.id)
    return [to_booking_response(b) for b in bookings]


@router.get("/{booking_code}", response_model=BookingResponse)
def get_booking(
    booking_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BookingResponse:
    """Fetch a single booking by booking_code (owner or admin only)."""
    booking = get_booking_by_code(db, booking_code, current_user)
    return to_booking_response(booking)


@router.post("/{booking_code}/cancel", response_model=CancelBookingResponse)
def cancel_user_booking(
    booking_code: str,
    payload: CancelBookingRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CancelBookingResponse:
    """Cancel a booking, apply the refund policy via Cashfree, and release the slot."""
    reason = payload.reason if payload else None
    return cancel_booking(db, current_user, booking_code, reason=reason)
