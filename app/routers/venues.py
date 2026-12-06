from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.models.venue import Venue
from app.schemas.venue import VenueCreate, VenueResponse, VenueUpdate
from app.utils.dependencies import require_admin

router = APIRouter(prefix="/venues", tags=["Venues"])


@router.post("", response_model=VenueResponse, status_code=status.HTTP_201_CREATED)
def create_venue(
    payload: VenueCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> Venue:
    """Create a new sports venue (admin only)."""
    venue = Venue(
        name=payload.name.strip(),
        sport=payload.sport.strip(),
        city=payload.city.strip(),
        address=payload.address.strip(),
        base_price=payload.base_price,
        open_time=payload.open_time,
        close_time=payload.close_time,
    )
    db.add(venue)
    db.commit()
    db.refresh(venue)
    return venue


@router.get("", response_model=list[VenueResponse])
def list_venues(
    sport: str | None = Query(default=None, description="Filter by sport (case-insensitive)"),
    city: str | None = Query(default=None, description="Filter by city (case-insensitive)"),
    db: Session = Depends(get_db),
) -> list[Venue]:
    """List active venues, optionally filtered by sport and/or city."""
    stmt = select(Venue).where(Venue.is_active.is_(True))

    if sport:
        stmt = stmt.where(Venue.sport.ilike(f"%{sport.strip()}%"))
    if city:
        stmt = stmt.where(Venue.city.ilike(f"%{city.strip()}%"))

    stmt = stmt.order_by(Venue.id.asc())
    return list(db.scalars(stmt).all())


@router.get("/{venue_id}", response_model=VenueResponse)
def get_venue(venue_id: int, db: Session = Depends(get_db)) -> Venue:
    """Fetch a single active venue by ID."""
    venue = db.get(Venue, venue_id)
    if venue is None or not venue.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venue not found",
        )
    return venue


@router.patch("/{venue_id}", response_model=VenueResponse)
def update_venue(
    venue_id: int,
    payload: VenueUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> Venue:
    """Update venue details (admin only)."""
    venue = db.get(Venue, venue_id)
    if venue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venue not found",
        )

    updates = payload.model_dump(exclude_unset=True)
    new_open = updates.get("open_time", venue.open_time)
    new_close = updates.get("close_time", venue.close_time)
    if new_close <= new_open:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="close_time must be after open_time",
        )

    for field, value in updates.items():
        if isinstance(value, str):
            value = value.strip()
        setattr(venue, field, value)

    db.commit()
    db.refresh(venue)
    return venue


@router.patch("/{venue_id}/deactivate", response_model=VenueResponse)
def deactivate_venue(
    venue_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> Venue:
    """Soft-deactivate a venue so it no longer appears in public listings (admin only)."""
    venue = db.get(Venue, venue_id)
    if venue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venue not found",
        )

    venue.is_active = False
    db.commit()
    db.refresh(venue)
    return venue
