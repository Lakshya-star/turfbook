from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.services.pricing_service import calculate_slot_price


def test_pricing_peak_and_off_peak_hours():
    tz = ZoneInfo("Asia/Kolkata")
    base = Decimal("1000.00")

    # 2026-12-07 is Monday: 17:00 & 22:00 are off-peak, 18:00..21:00 are +30% peak
    assert calculate_slot_price(base, datetime(2026, 12, 7, 17, 0, tzinfo=tz)) == Decimal("1000.00")
    assert calculate_slot_price(base, datetime(2026, 12, 7, 18, 0, tzinfo=tz)) == Decimal("1300.00")
    assert calculate_slot_price(base, datetime(2026, 12, 7, 21, 0, tzinfo=tz)) == Decimal("1300.00")
    assert calculate_slot_price(base, datetime(2026, 12, 7, 22, 0, tzinfo=tz)) == Decimal("1000.00")

    # 2026-12-12 is Saturday: all hours are +30% peak
    assert calculate_slot_price(base, datetime(2026, 12, 12, 7, 0, tzinfo=tz)) == Decimal("1300.00")
    assert calculate_slot_price(base, datetime(2026, 12, 12, 14, 0, tzinfo=tz)) == Decimal("1300.00")


def test_slot_generation_skips_duplicates(client, admin_headers):
    v = client.post(
        "/venues",
        headers=admin_headers,
        json={
            "name": "KickOff",
            "sport": "Football",
            "city": "Mumbai",
            "address": "Bandra West",
            "base_price": 1000,
            "open_time": "17:00",
            "close_time": "21:00",
        },
    ).json()

    first = client.post(
        f"/venues/{v['id']}/slots/generate",
        headers=admin_headers,
        json={"start_date": "2026-12-14", "end_date": "2026-12-14"},
    )
    assert first.status_code == 201
    assert first.json()["created_count"] == 4
    prices = [s["price"] for s in first.json()["slots"]]
    assert prices == ["1000.00", "1300.00", "1300.00", "1300.00"]

    second = client.post(
        f"/venues/{v['id']}/slots/generate",
        headers=admin_headers,
        json={"start_date": "2026-12-14", "end_date": "2026-12-14"},
    )
    assert second.status_code == 201
    assert second.json()["created_count"] == 0
    assert second.json()["skipped_count"] == 4


def test_venue_filtering_and_deactivation(client, admin_headers):
    v1 = client.post(
        "/venues",
        headers=admin_headers,
        json={
            "name": "Smash Court",
            "sport": "Badminton",
            "city": "Delhi",
            "address": "Hauz Khas",
            "base_price": 600,
            "open_time": "06:00",
            "close_time": "22:00",
        },
    ).json()

    assert len(client.get("/venues", params={"sport": "badminton", "city": "delhi"}).json()) == 1

    deact = client.patch(f"/venues/{v1['id']}/deactivate", headers=admin_headers)
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    assert client.get("/venues").json() == []
