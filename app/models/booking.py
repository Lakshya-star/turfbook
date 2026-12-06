from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_bookings_amount_non_negative"),
        CheckConstraint(
            "status IN ('held', 'paid', 'expired', 'cancelled')",
            name="ck_bookings_status",
        ),
        Index("ix_bookings_user_id", "user_id"),
        Index("ix_bookings_status_hold_expires_at", "status", "hold_expires_at"),
        # Database-level safety net: at most ONE active (held or paid) booking per slot.
        # Expired and cancelled rows are excluded so the slot can be re-booked later.
        Index(
            "uq_bookings_one_active_per_slot",
            "slot_id",
            unique=True,
            postgresql_where=text("status IN ('held', 'paid')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("slots.id", ondelete="RESTRICT"), nullable=False
    )
    booking_code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="held")
    hold_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="bookings")
    slot: Mapped["Slot"] = relationship(back_populates="bookings")
    payments: Mapped[list["Payment"]] = relationship(back_populates="booking")
