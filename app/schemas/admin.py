from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class VenueBookingStats(BaseModel):
    venue_id: int
    venue_name: str
    sport: str
    city: str
    bookings_count: int
    revenue: Decimal


class DailyRevenuePoint(BaseModel):
    date: date
    bookings_count: int
    revenue: Decimal


class AdminDashboardResponse(BaseModel):
    paid_bookings: int
    active_holds: int
    cancellation_count: int
    expired_count: int
    total_revenue: Decimal
    total_refunded: Decimal
    bookings_per_venue: list[VenueBookingStats]
    revenue_per_day: list[DailyRevenuePoint]
