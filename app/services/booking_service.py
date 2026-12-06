import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models.booking import Booking
from app.models.slot import Slot
from app.models.user import User
from app.schemas.booking import BookingResponse


def _generate_booking_code() -> str:
    return f"TB-{secrets.token_hex(4).upper()}"


def to_booking_response(booking: Booking) -> BookingResponse:
    """Convert an ORM Booking (with slot & venue loaded) into BookingResponse."""
    slot = booking.slot
    venue = slot.venue
    return BookingResponse(
        id=booking.id,
        booking_code=booking.booking_code,
        user_id=booking.user_id,
        slot_id=booking.slot_id,
        venue_id=venue.id,
        venue_name=venue.name,
        sport=venue.sport,
        city=venue.city,
        start_time=slot.start_time,
        end_time=slot.end_time,
        amount=booking.amount,
        status=booking.status,
        hold_expires_at=booking.hold_expires_at,
        created_at=booking.created_at,
    )


def expire_stale_holds(db: Session, venue_id: int | None = None) -> int:
    """Expire overdue 'held' bookings and release their slots back to 'available'.

    Uses FOR UPDATE SKIP LOCKED ordered by slot_id so the background job never
    deadlocks or blocks an active checkout transaction.
    """
    now = datetime.now(timezone.utc)

    candidate_stmt = (
        select(Booking.id, Booking.slot_id)
        .join(Slot, Booking.slot_id == Slot.id)
        .where(
            Booking.status == "held",
            Booking.hold_expires_at.is_not(None),
            Booking.hold_expires_at <= now,
        )
        .order_by(Booking.slot_id.asc())
    )
    if venue_id is not None:
        candidate_stmt = candidate_stmt.where(Slot.venue_id == venue_id)

    candidates = db.execute(candidate_stmt).all()
    if not candidates:
        return 0

    slot_ids = sorted({row.slot_id for row in candidates})
    # Lock slots in deterministic ID order; skip any slot currently being checked out.
    locked_slots = {
        s.id: s
        for s in db.scalars(
            select(Slot)
            .where(Slot.id.in_(slot_ids))
            .order_by(Slot.id.asc())
            .with_for_update(skip_locked=True)
        ).all()
    }
    if not locked_slots:
        return 0

    expired_bookings = db.scalars(
        select(Booking)
        .where(
            Booking.slot_id.in_(locked_slots.keys()),
            Booking.status == "held",
            Booking.hold_expires_at.is_not(None),
            Booking.hold_expires_at <= now,
        )
        .with_for_update()
    ).all()

    expired_count = 0
    for booking in expired_bookings:
        booking.status = "expired"
        slot = locked_slots.get(booking.slot_id)
        if slot is not None and slot.status == "held":
            slot.status = "available"
        expired_count += 1

    if expired_count > 0:
        db.commit()
    return expired_count


def hold_slot(db: Session, current_user: User, slot_id: int) -> Booking:
    """Hold a slot for 10 minutes using PostgreSQL row-level locking (SELECT FOR UPDATE)."""
    now = datetime.now(timezone.utc)

    # Consistent lock order: always lock User first, then Slot, to prevent deadlocks
    # while enforcing both max active holds per user and single holder per slot.
    db.scalar(select(User.id).where(User.id == current_user.id).with_for_update())

    slot = db.scalar(
        select(Slot)
        .where(Slot.id == slot_id)
        .with_for_update()
    )
    if slot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Slot not found",
        )
    if not slot.venue.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This venue is currently inactive",
        )
    if slot.start_time <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot hold a slot that has already started",
        )

    # If this locked slot had an expired hold that APScheduler hasn't swept yet, release it now.
    stale_holds = db.scalars(
        select(Booking).where(
            Booking.slot_id == slot.id,
            Booking.status == "held",
            Booking.hold_expires_at.is_not(None),
            Booking.hold_expires_at <= now,
        )
    ).all()
    if stale_holds:
        for stale in stale_holds:
            stale.status = "expired"
        if slot.status == "held":
            slot.status = "available"
        # Flush so the partial unique index frees up before inserting the new hold.
        db.flush()

    if slot.status != "available":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Slot is already held or booked",
        )

    active_holds_count = db.scalar(
        select(func.count(Booking.id)).where(
            Booking.user_id == current_user.id,
            Booking.status == "held",
            Booking.hold_expires_at > now,
        )
    )
    if (active_holds_count or 0) >= settings.MAX_ACTIVE_HOLDS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You can have at most {settings.MAX_ACTIVE_HOLDS_PER_USER} active holds at a time",
        )

    booking = Booking(
        user_id=current_user.id,
        slot_id=slot.id,
        booking_code=_generate_booking_code(),
        amount=slot.price,
        status="held",
        hold_expires_at=now + timedelta(minutes=settings.HOLD_DURATION_MINUTES),
    )
    slot.status = "held"
    db.add(booking)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Slot is already held or booked",
        )

    db.refresh(booking)
    return booking


def list_user_bookings(db: Session, user_id: int) -> list[Booking]:
    """Return all bookings owned by user_id (newest first), expiring stale holds first."""
    expire_stale_holds(db)
    stmt = (
        select(Booking)
        .options(joinedload(Booking.slot).joinedload(Slot.venue))
        .where(Booking.user_id == user_id)
        .order_by(Booking.created_at.desc(), Booking.id.desc())
    )
    return list(db.scalars(stmt).all())


def get_booking_by_code(db: Session, booking_code: str, current_user: User) -> Booking:
    """Fetch a booking by code and enforce ownership (owner or admin only)."""
    expire_stale_holds(db)
    booking = db.scalar(
        select(Booking)
        .options(joinedload(Booking.slot).joinedload(Slot.venue))
        .where(Booking.booking_code == booking_code.strip().upper())
    )
    if booking is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )
    if booking.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this booking",
        )
    return booking
