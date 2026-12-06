import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import get_db
from app.models.booking import Booking
from app.models.refund import Refund
from app.models.slot import Slot
from app.models.user import User
from app.models.venue import Venue
from app.schemas.admin import (
    AdminDashboardResponse,
    DailyRevenuePoint,
    VenueBookingStats,
)
from app.schemas.venue import VenueResponse
from app.services.booking_service import expire_stale_holds
from app.utils.dependencies import require_admin

router = APIRouter(prefix="/admin", tags=["Admin"])


def _sanitize_csv_cell(value: object) -> str:
    """Prevent CSV formula injection when opening exports in Excel/Sheets."""
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return f"'{text}"
    return text


@router.get("/venues", response_model=list[VenueResponse])
def list_all_venues_admin(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> list[Venue]:
    """List all venues including inactive ones (admin only)."""
    return list(db.scalars(select(Venue).order_by(Venue.id.asc())).all())


@router.get("/dashboard", response_model=AdminDashboardResponse)
def get_admin_dashboard(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> AdminDashboardResponse:
    """Return booking counts, daily revenue series, venue breakdown, and cancellations."""
    expire_stale_holds(db)

    tz = ZoneInfo(settings.APP_TIMEZONE)
    if start_date and end_date and end_date < start_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be on or after start_date",
        )

    range_start = (
        datetime.combine(start_date, time.min, tzinfo=tz) if start_date else None
    )
    range_end = (
        datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)
        if end_date
        else None
    )

    booking_filters = []
    if range_start is not None:
        booking_filters.append(Booking.created_at >= range_start)
    if range_end is not None:
        booking_filters.append(Booking.created_at < range_end)

    status_rows = db.execute(
        select(Booking.status, func.count(Booking.id))
        .where(*booking_filters)
        .group_by(Booking.status)
    ).all()
    counts = {row[0]: int(row[1]) for row in status_rows}

    paid_bookings = counts.get("paid", 0)
    active_holds = counts.get("held", 0)
    cancellation_count = counts.get("cancelled", 0)
    expired_count = counts.get("expired", 0)

    total_revenue = db.scalar(
        select(func.coalesce(func.sum(Booking.amount), 0)).where(
            Booking.status == "paid", *booking_filters
        )
    ) or Decimal("0.00")

    refund_filters = [Refund.status.in_(["pending", "processed"])]
    if range_start is not None:
        refund_filters.append(Refund.created_at >= range_start)
    if range_end is not None:
        refund_filters.append(Refund.created_at < range_end)
    total_refunded = db.scalar(
        select(func.coalesce(func.sum(Refund.amount), 0)).where(*refund_filters)
    ) or Decimal("0.00")

    # Bookings & revenue per venue (paid bookings only, including venues with 0 paid bookings).
    all_venues = list(db.scalars(select(Venue).order_by(Venue.id.asc())).all())
    paid_rows = db.execute(
        select(
            Slot.venue_id,
            Booking.amount,
            Booking.created_at,
        )
        .join(Slot, Booking.slot_id == Slot.id)
        .where(Booking.status == "paid", *booking_filters)
    ).all()

    venue_counts: dict[int, int] = defaultdict(int)
    venue_revenue: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    daily_counts: dict[date, int] = defaultdict(int)
    daily_revenue: dict[date, Decimal] = defaultdict(lambda: Decimal("0.00"))

    for venue_id, amount, created_at in paid_rows:
        amt = Decimal(amount)
        venue_counts[venue_id] += 1
        venue_revenue[venue_id] += amt

        local_dt = (
            created_at.astimezone(tz)
            if created_at.tzinfo is not None
            else created_at.replace(tzinfo=timezone.utc).astimezone(tz)
        )
        day = local_dt.date()
        daily_counts[day] += 1
        daily_revenue[day] += amt

    bookings_per_venue = [
        VenueBookingStats(
            venue_id=v.id,
            venue_name=v.name,
            sport=v.sport,
            city=v.city,
            bookings_count=venue_counts[v.id],
            revenue=venue_revenue[v.id].quantize(Decimal("0.01")),
        )
        for v in all_venues
    ]

    revenue_per_day = [
        DailyRevenuePoint(
            date=day,
            bookings_count=daily_counts[day],
            revenue=daily_revenue[day].quantize(Decimal("0.01")),
        )
        for day in sorted(daily_revenue.keys())
    ]

    return AdminDashboardResponse(
        paid_bookings=paid_bookings,
        active_holds=active_holds,
        cancellation_count=cancellation_count,
        expired_count=expired_count,
        total_revenue=Decimal(total_revenue).quantize(Decimal("0.01")),
        total_refunded=Decimal(total_refunded).quantize(Decimal("0.01")),
        bookings_per_venue=bookings_per_venue,
        revenue_per_day=revenue_per_day,
    )


@router.get("/bookings/export")
def export_bookings_csv(
    start_date: date = Query(...),
    end_date: date = Query(...),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> StreamingResponse:
    """Export bookings within a date range as a downloadable CSV (admin only)."""
    if end_date < start_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be on or after start_date",
        )

    tz = ZoneInfo(settings.APP_TIMEZONE)
    range_start = datetime.combine(start_date, time.min, tzinfo=tz)
    range_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=tz)

    bookings = db.scalars(
        select(Booking)
        .options(
            joinedload(Booking.user),
            joinedload(Booking.slot).joinedload(Slot.venue),
        )
        .where(
            Booking.created_at >= range_start,
            Booking.created_at < range_end,
        )
        .order_by(Booking.created_at.asc(), Booking.id.asc())
    ).all()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "booking_code",
            "user_name",
            "user_email",
            "venue_name",
            "sport",
            "city",
            "slot_start",
            "slot_end",
            "amount",
            "status",
            "created_at",
        ]
    )

    for b in bookings:
        writer.writerow(
            [
                _sanitize_csv_cell(b.booking_code),
                _sanitize_csv_cell(b.user.name),
                _sanitize_csv_cell(b.user.email),
                _sanitize_csv_cell(b.slot.venue.name),
                _sanitize_csv_cell(b.slot.venue.sport),
                _sanitize_csv_cell(b.slot.venue.city),
                b.slot.start_time.astimezone(tz).isoformat(),
                b.slot.end_time.astimezone(tz).isoformat(),
                f"{b.amount:.2f}",
                _sanitize_csv_cell(b.status),
                b.created_at.astimezone(tz).isoformat(),
            ]
        )

    buffer.seek(0)
    filename = f"turfbook_bookings_{start_date}_to_{end_date}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
