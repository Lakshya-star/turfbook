from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.booking import Booking
from app.models.payment import Payment
from app.models.refund import Refund
from app.models.slot import Slot
from app.models.user import User
from app.schemas.refund import CancelBookingResponse
from app.services.payment_service import cashfree_create_refund


def calculate_refund_percentage(slot_start_time: datetime, now: datetime | None = None) -> int:
    """Apply configured cancellation policy based on hours remaining before slot start.

    - > 24 hours before slot: 100%
    - 2 to 24 hours before slot: 50% (REFUND_PARTIAL_PERCENT)
    - < 2 hours before slot: 0%
    """
    current_time = now or datetime.now(timezone.utc)
    hours_remaining = (slot_start_time - current_time).total_seconds() / 3600

    if hours_remaining > settings.REFUND_FULL_HOURS:
        return 100
    if hours_remaining >= settings.REFUND_PARTIAL_HOURS:
        return settings.REFUND_PARTIAL_PERCENT
    return 0


def calculate_refund_amount(paid_amount: Decimal, refund_percent: int) -> Decimal:
    """Compute exact INR refund amount rounded to 2 decimal places."""
    if refund_percent <= 0:
        return Decimal("0.00")
    raw = Decimal(paid_amount) * Decimal(refund_percent) / Decimal(100)
    return raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cancel_booking(
    db: Session,
    current_user: User,
    booking_code: str,
    reason: str | None = None,
) -> CancelBookingResponse:
    """Cancel a held or paid booking, issue Cashfree refund if applicable, and release the slot."""
    now = datetime.now(timezone.utc)
    normalized_code = booking_code.strip().upper()
    clean_reason = (reason or "Cancelled by user").strip()[:255]

    lookup = db.scalar(select(Booking).where(Booking.booking_code == normalized_code))
    if lookup is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )
    if lookup.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to cancel this booking",
        )

    # Strict lock order: Slot -> Booking -> Payment (prevents deadlocks across concurrent ops).
    slot = db.scalar(select(Slot).where(Slot.id == lookup.slot_id).with_for_update())
    booking = db.scalar(select(Booking).where(Booking.id == lookup.id).with_for_update())

    if booking.status in {"cancelled", "expired"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Booking is already {booking.status}",
        )

    if slot.start_time <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot cancel a booking after the slot has started",
        )

    # Unpaid held booking: simply release the hold with no refund needed.
    if booking.status == "held":
        booking.status = "cancelled"
        booking.hold_expires_at = None
        if slot.status == "held":
            slot.status = "available"
        db.commit()
        return CancelBookingResponse(
            booking_code=booking.booking_code,
            booking_status=booking.status,
            slot_status=slot.status,
            refund_percent=0,
            refund_amount=Decimal("0.00"),
            refund_status=None,
            message="Unpaid hold cancelled and slot released",
        )

    # Paid booking: locate paid Payment row and apply refund policy.
    payment = db.scalar(
        select(Payment)
        .where(Payment.booking_id == booking.id, Payment.status == "paid")
        .with_for_update()
    )
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No paid payment found for this booking",
        )

    refund_percent = calculate_refund_percentage(slot.start_time, now)
    refund_amount = calculate_refund_amount(payment.amount, refund_percent)

    if refund_amount > Decimal("0.00"):
        # Deterministic refund_id per booking guarantees Cashfree won't duplicate on retry.
        refund_id = f"RF_{booking.booking_code.replace('-', '')}_{booking.id}"
        try:
            refund_status = cashfree_create_refund(
                order_id=payment.gateway_order_id,
                refund_id=refund_id,
                amount=refund_amount,
                reason=clean_reason,
            )
        except Exception as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Cashfree refund failed; booking was not cancelled: {exc}",
            ) from exc
    else:
        refund_status = "processed"
        clean_reason = f"{clean_reason} (0% refund: under {settings.REFUND_PARTIAL_HOURS}h before slot)"

    refund = Refund(
        payment_id=payment.id,
        amount=refund_amount,
        status=refund_status,
        reason=clean_reason[:255],
    )
    booking.status = "cancelled"
    slot.status = "available"

    db.add(refund)
    db.commit()

    return CancelBookingResponse(
        booking_code=booking.booking_code,
        booking_status=booking.status,
        slot_status=slot.status,
        refund_percent=refund_percent,
        refund_amount=refund_amount,
        refund_status=refund_status,
        message=f"Booking cancelled with {refund_percent}% refund (INR {refund_amount})",
    )
