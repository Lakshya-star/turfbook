from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from app.models.refund import Refund
from app.services.payment_service import GatewayPaymentInfo
from app.services.refund_service import calculate_refund_amount, calculate_refund_percentage


def test_refund_percentage_for_each_time_window():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    # > 24 hours -> 100%
    assert calculate_refund_percentage(now + timedelta(hours=24, minutes=1), now) == 100
    assert calculate_refund_amount(Decimal("1000.00"), 100) == Decimal("1000.00")

    # 2 to 24 hours -> 50%
    assert calculate_refund_percentage(now + timedelta(hours=24), now) == 50
    assert calculate_refund_percentage(now + timedelta(hours=10), now) == 50
    assert calculate_refund_percentage(now + timedelta(hours=2), now) == 50
    assert calculate_refund_amount(Decimal("1300.00"), 50) == Decimal("650.00")

    # < 2 hours -> 0%
    assert calculate_refund_percentage(now + timedelta(hours=1, minutes=59), now) == 0
    assert calculate_refund_amount(Decimal("1300.00"), 0) == Decimal("0.00")


def test_cancel_paid_booking_refunds_and_releases_slot(
    client, db_session, user_headers, second_user_headers, sample_venue_and_slots
):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    with patch(
        "app.services.payment_service.cashfree_create_order",
        return_value={"order_id": "TB_CANCEL_ORD", "payment_session_id": "sess_c"},
    ):
        client.post(
            "/payments/create-order",
            headers=user_headers,
            json={"booking_code": booking["booking_code"]},
        )

    with patch(
        "app.services.payment_service.cashfree_fetch_order_payments",
        return_value=[
            GatewayPaymentInfo(
                cf_payment_id="cf_cancel_1",
                payment_status="SUCCESS",
                payment_amount=Decimal(booking["amount"]),
            )
        ],
    ):
        client.post("/payments/verify", headers=user_headers, json={"order_id": "TB_CANCEL_ORD"})

    with patch("app.services.refund_service.cashfree_create_refund", return_value="pending") as mock_ref:
        cancel_res = client.post(
            f"/bookings/{booking['booking_code']}/cancel",
            headers=user_headers,
            json={"reason": "Change of plans"},
        )
        assert cancel_res.status_code == 200
        body = cancel_res.json()
        assert body["booking_status"] == "cancelled"
        assert body["slot_status"] == "available"
        assert body["refund_percent"] == 100
        assert Decimal(body["refund_amount"]) == Decimal(booking["amount"])
        assert mock_ref.called

    assert db_session.query(Refund).count() == 1

    # Released slot can immediately be booked by another user
    rebook = client.post("/bookings/hold", headers=second_user_headers, json={"slot_id": slot_id})
    assert rebook.status_code == 201


def test_admin_dashboard_and_csv_export(
    client, admin_headers, user_headers, sample_venue_and_slots
):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    with patch(
        "app.services.payment_service.cashfree_create_order",
        return_value={"order_id": "TB_DASH_ORD", "payment_session_id": "sess_d"},
    ):
        client.post(
            "/payments/create-order",
            headers=user_headers,
            json={"booking_code": booking["booking_code"]},
        )

    with patch(
        "app.services.payment_service.cashfree_fetch_order_payments",
        return_value=[
            GatewayPaymentInfo(
                cf_payment_id="cf_dash_1",
                payment_status="SUCCESS",
                payment_amount=Decimal(booking["amount"]),
            )
        ],
    ):
        client.post("/payments/verify", headers=user_headers, json={"order_id": "TB_DASH_ORD"})

    dash = client.get("/admin/dashboard", headers=admin_headers)
    assert dash.status_code == 200
    d = dash.json()
    assert d["paid_bookings"] == 1
    assert Decimal(d["total_revenue"]) == Decimal(booking["amount"])
    assert len(d["bookings_per_venue"]) == 1
    assert len(d["revenue_per_day"]) == 1

    today = date.today().isoformat()
    csv_res = client.get(
        "/admin/bookings/export",
        params={"start_date": today, "end_date": today},
        headers=admin_headers,
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert booking["booking_code"] in csv_res.text
