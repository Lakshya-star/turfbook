from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from app.config import settings


def is_peak_time(start_time: datetime) -> bool:
    """Return True if start_time falls in weekend hours or weekday evening peak hours."""
    tz = ZoneInfo(settings.APP_TIMEZONE)
    local_start = (
        start_time.astimezone(tz) if start_time.tzinfo is not None else start_time.replace(tzinfo=tz)
    )

    # All weekend hours (Saturday & Sunday) use peak pricing.
    if local_start.weekday() in settings.PEAK_WEEKEND_DAYS:
        return True

    # Weekdays 6 PM - 10 PM (slots starting at 18:00, 19:00, 20:00, 21:00) use peak pricing.
    return settings.PEAK_WEEKDAY_START_HOUR <= local_start.hour < settings.PEAK_WEEKDAY_END_HOUR


def calculate_slot_price(base_price: Decimal, start_time: datetime) -> Decimal:
    """Calculate hourly slot price from base_price and configured peak rules."""
    price = Decimal(base_price)
    if is_peak_time(start_time):
        multiplier = Decimal(str(settings.PEAK_PRICE_MULTIPLIER))
        price = price * multiplier
    return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
