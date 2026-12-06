from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.slot import Slot
from app.models.user import User
from app.models.venue import Venue
from app.schemas.slot import SlotGenerateRequest, SlotGenerateResponse, SlotResponse
from app.services.booking_service import expire_stale_holds
from app.services.pricing_service import calculate_slot_price
from app.utils.dependencies import require_admin

router = APIRouter(prefix="/venues", tags=["Slots"])


@router.post(
    "/{venue_id}/slots/generate",
    response_model=SlotGenerateResponse,
    status_code=status.HTTP_201_CREATED,
)
def generate_slots(
    venue_id: int,
    payload: SlotGenerateRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> SlotGenerateResponse:
    """Generate hourly slots for a venue across a date range (admin only)."""
    venue = db.get(Venue, venue_id)
    if venue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venue not found",
        )
    if not venue.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate slots for an inactive venue",
        )

    tz = ZoneInfo(settings.APP_TIMEZONE)
    range_start = datetime.combine(payload.start_date, time.min, tzinfo=tz)
    range_end = datetime.combine(payload.end_date + timedelta(days=1), time.min, tzinfo=tz)

    # Fetch already-generated start times in this window so re-running generation skips duplicates.
    existing_starts = set(
        db.scalars(
            select(Slot.start_time).where(
                Slot.venue_id == venue.id,
                Slot.start_time >= range_start,
                Slot.start_time < range_end,
            )
        ).all()
    )

    created_slots: list[Slot] = []
    skipped_count = 0

    current_day = payload.start_date
    while current_day <= payload.end_date:
        slot_start = datetime.combine(current_day, venue.open_time, tzinfo=tz)
        day_close = datetime.combine(current_day, venue.close_time, tzinfo=tz)

        while slot_start + timedelta(hours=1) <= day_close:
            slot_end = slot_start + timedelta(hours=1)
            if slot_start in existing_starts:
                skipped_count += 1
            else:
                slot = Slot(
                    venue_id=venue.id,
                    start_time=slot_start,
                    end_time=slot_end,
                    price=calculate_slot_price(venue.base_price, slot_start),
                    status="available",
                )
                db.add(slot)
                created_slots.append(slot)
                existing_starts.add(slot_start)
            slot_start = slot_end

        current_day += timedelta(days=1)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Some slots already exist for this venue and time range",
        )

    for slot in created_slots:
        db.refresh(slot)

    return SlotGenerateResponse(
        venue_id=venue.id,
        created_count=len(created_slots),
        skipped_count=skipped_count,
        slots=[SlotResponse.model_validate(s) for s in created_slots],
    )


@router.get("/{venue_id}/slots", response_model=list[SlotResponse])
def list_venue_slots(
    venue_id: int,
    slot_date: date = Query(..., alias="date", description="Date in YYYY-MM-DD format"),
    only_available: bool = Query(
        default=True,
        description="When true, return only available slots; set false to include held/booked slots",
    ),
    db: Session = Depends(get_db),
) -> list[Slot]:
    """List slots for an active venue on a given date."""
    venue = db.get(Venue, venue_id)
    if venue is None or not venue.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venue not found",
        )

    # Flush any expired holds for this venue before reading so a late job never hides available slots.
    expire_stale_holds(db, venue_id=venue_id)

    tz = ZoneInfo(settings.APP_TIMEZONE)
    day_start = datetime.combine(slot_date, time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    stmt = select(Slot).where(
        Slot.venue_id == venue_id,
        Slot.start_time >= day_start,
        Slot.start_time < day_end,
    )
    if only_available:
        stmt = stmt.where(Slot.status == "available")

    stmt = stmt.order_by(Slot.start_time.asc())
    return list(db.scalars(stmt).all())
