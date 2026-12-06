import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from app.config import settings
from app.models.booking import Booking
from app.models.refund import Refund
from app.models.slot import Slot
from app.services.payment_service import GatewayPaymentInfo


def _sign_webhook(raw_body: str, timestamp: str, secret: str) -> str:
    signed = f"{timestamp}{raw_body}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def test_idempotent_payment_verification(client, user_headers, sample_venue_and_slots):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    with patch(
        "app.services.payment_service.cashfree_create_order",
        return_value={"order_id": "TB_TEST_ORD_1", "payment_session_id": "sess_1"},
    ):
        order_res = client.post(
            "/payments/create-order",
            headers=user_headers,
            json={"booking_code": booking["booking_code"]},
        )
        assert order_res.status_code == 200

    with patch(
        "app.services.payment_service.cashfree_fetch_order_payments",
        return_value=[
            GatewayPaymentInfo(
                cf_payment_id="cf_pay_101",
                payment_status="SUCCESS",
                payment_amount=Decimal(booking["amount"]),
            )
        ],
    ) as mock_fetch:
        v1 = client.post("/payments/verify", headers=user_headers, json={"order_id": "TB_TEST_ORD_1"})
        assert v1.status_code == 200
        assert v1.json()["booking_status"] == "paid"
        assert v1.json()["slot_status"] == "booked"

        # Second verify must be idempotent and not even hit Cashfree again
        v2 = client.post("/payments/verify", headers=user_headers, json={"order_id": "TB_TEST_ORD_1"})
        assert v2.status_code == 200
        assert v2.json()["message"] == "Payment already verified"
        assert mock_fetch.call_count == 1


def test_payment_after_hold_expiry_triggers_auto_refund(
    client, db_session, user_headers, sample_venue_and_slots
):
    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    with patch(
        "app.services.payment_service.cashfree_create_order",
        return_value={"order_id": "TB_TEST_ORD_LATE", "payment_session_id": "sess_late"},
    ):
        assert (
            client.post(
                "/payments/create-order",
                headers=user_headers,
                json={"booking_code": booking["booking_code"]},
            ).status_code
            == 200
        )

    # Expire the hold before payment is verified
    db_booking = db_session.query(Booking).filter(Booking.booking_code == booking["booking_code"]).first()
    db_booking.hold_expires_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    db_session.commit()

    with (
        patch(
            "app.services.payment_service.cashfree_fetch_order_payments",
            return_value=[
                GatewayPaymentInfo(
                    cf_payment_id="cf_pay_late",
                    payment_status="SUCCESS",
                    payment_amount=Decimal(booking["amount"]),
                )
            ],
        ),
        patch("app.services.payment_service.cashfree_create_refund", return_value="pending") as mock_refund,
    ):
        res = client.post(
            "/payments/verify",
            headers=user_headers,
            json={"order_id": "TB_TEST_ORD_LATE"},
        )
        assert res.status_code == 409
        assert "automatic refund" in res.json()["detail"].lower()
        assert mock_refund.called

    db_session.refresh(db_booking)
    slot = db_session.get(Slot, slot_id)
    assert db_booking.status == "expired"
    assert slot.status == "available"
    assert db_session.query(Refund).count() == 1


def test_webhook_signature_check_and_processing(
    client, db_session, user_headers, sample_venue_and_slots, monkeypatch
):
    monkeypatch.setattr(settings, "CASHFREE_WEBHOOK_SECRET", "test_webhook_secret_key")

    slot_id = sample_venue_and_slots["slots"][0]["id"]
    booking = client.post("/bookings/hold", headers=user_headers, json={"slot_id": slot_id}).json()

    with patch(
        "app.services.payment_service.cashfree_create_order",
        return_value={"order_id": "TB_WH_ORD_1", "payment_session_id": "sess_wh"},
    ):
        client.post(
            "/payments/create-order",
            headers=user_headers,
            json={"booking_code": booking["booking_code"]},
        )

    payload = json.dumps(
        {
            "type": "PAYMENT_SUCCESS_WEBHOOK",
            "data": {
                "order": {"order_id": "TB_WH_ORD_1", "order_amount": float(booking["amount"])},
                "payment": {
                    "cf_payment_id": "cf_wh_1",
                    "payment_status": "SUCCESS",
                    "payment_amount": float(booking["amount"]),
                },
            },
        }
    )
    ts = "1765000000"

    # Invalid signature must be rejected
    bad = client.post(
        "/payments/webhook",
        content=payload,
        headers={"x-webhook-timestamp": ts, "x-webhook-signature": "tampered"},
    )
    assert bad.status_code == 400

    # Valid signature confirms booking
    sig = _sign_webhook(payload, ts, "test_webhook_secret_key")
    good = client.post(
        "/payments/webhook",
        content=payload,
        headers={"x-webhook-timestamp": ts, "x-webhook-signature": sig},
    )
    assert good.status_code == 200
    assert good.json()["payment_status"] == "paid"

    db_booking = db_session.query(Booking).filter(Booking.booking_code == booking["booking_code"]).first()
    assert db_booking.status == "paid"
