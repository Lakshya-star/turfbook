import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from app.models.booking import Booking
from app.services.booking_service import expire_stale_holds


def test_concurrent_hold_requests_allow_only_one_winner(
    client, make_user, sample_venue_and_slots
):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    headers_list = [
        make_user(f"User {i}", f"concurrent{i}@example.com")[1] for i in range(4)
    ]

    barrier = threading.Barrier(len(headers_list))

    def attempt_hold(headers):
        barrier.wait()
        return client.post("/bookings/hold", headers=headers, json={"slot_id": slot_id})

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(attempt_hold, headers_list))

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [201, 409, 409, 409]


def test_max_two_active_holds_per_user(client, user_headers, sample_venue_and_slots):
    slots = sample_venue_and_slots["slots"]
    assert client.post("/bookings/hold", headers=user_headers, json={"slot_id": slots[0]["id"]}).status_code == 201
    assert client.post("/bookings/hold", headers=user_headers, json={"slot_id": slots[1]["id"]}).status_code == 201

    third = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slots[2]["id"]})
    assert third.status_code == 409
    assert "at most 2" in third.json()["detail"]


def test_hold_expiry_job_and_expiry_on_read(
    client, db_session, user_headers, second_user_headers, sample_venue_and_slots
):
    venue_id = sample_venue_and_slots["venue"]["id"]
    slot_date = sample_venue_and_slots["date"]
    slot_id = sample_venue_and_slots["slots"][0]["id"]

    hold = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    # Backdate hold_expires_at to simulate a 10-minute timeout
    booking = db_session.query(Booking).filter(Booking.booking_code == hold["booking_code"]).first()
    booking.hold_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    # Reading slots releases expired holds even before the scheduler ticks
    avail = client.get(f"/venues/{venue_id}/slots", params={"date": slot_date}).json()
    assert any(s["id"] == slot_id and s["status"] == "available" for s in avail)

    # Second user can now hold the released slot, and expire_stale_holds works cleanly too
    hold2 = client.post("/bookings/hold", headers=second_user_headers, json={"slot_id": slot_id})
    assert hold2.status_code == 201

    booking2 = db_session.query(Booking).filter(Booking.booking_code == hold2.json()["booking_code"]).first()
    booking2.hold_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    assert expire_stale_holds(db_session) == 1
    db_session.refresh(booking2)
    assert booking2.status == "expired"


def test_user_cannot_view_or_cancel_another_users_booking(
    client, user_headers, second_user_headers, sample_venue_and_slots
):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    assert client.get(f"/bookings/{booking['booking_code']}", headers=second_user_headers).status_code == 403
    assert client.post(f"/bookings/{booking['booking_code']}/cancel", headers=second_user_headers).status_code == 403
