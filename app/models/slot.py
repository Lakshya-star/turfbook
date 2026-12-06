from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (
        # Prevents generating duplicate hourly slots at the same start time for one venue.
        UniqueConstraint("venue_id", "start_time", name="uq_slots_venue_start_time"),
        CheckConstraint("end_time > start_time", name="ck_slots_end_after_start"),
        CheckConstraint("price >= 0", name="ck_slots_price_non_negative"),
        CheckConstraint("status IN ('available', 'held', 'booked')", name="ck_slots_status"),
        Index("ix_slots_venue_status_start", "venue_id", "status", "start_time"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    venue_id: Mapped[int] = mapped_column(
        ForeignKey("venues.id", ondelete="RESTRICT"), nullable=False
    )
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="available"
    )

    venue: Mapped["Venue"] = relationship(back_populates="slots")
    bookings: Mapped[list["Booking"]] = relationship(back_populates="slot")
