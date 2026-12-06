import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from cashfree_pg.api_client import Cashfree
from cashfree_pg.models.create_order_request import CreateOrderRequest
from cashfree_pg.models.customer_details import CustomerDetails
from cashfree_pg.models.order_create_refund_request import OrderCreateRefundRequest
from cashfree_pg.models.order_meta import OrderMeta
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models.booking import Booking
from app.models.payment import Payment
from app.models.refund import Refund
from app.models.slot import Slot
from app.models.user import User
from app.schemas.payment import (
    CreateOrderResponseSchema,
    PaymentResultResponseSchema,
)


@dataclass
class GatewayPaymentInfo:
    cf_payment_id: str | None
    payment_status: str
    payment_amount: Decimal | None


def _get_cashfree_client() -> Cashfree:
    """Build a Cashfree SANDBOX client from environment variables."""
    if settings.CASHFREE_ENV.upper() != "SANDBOX":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="TurfBook only allows Cashfree SANDBOX mode",
        )
    if (
        not settings.CASHFREE_APP_ID
        or not settings.CASHFREE_SECRET_KEY
        or settings.CASHFREE_APP_ID.startswith("your-")
        or settings.CASHFREE_SECRET_KEY.startswith("your-")
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cashfree sandbox credentials are not configured in .env",
        )

    return Cashfree(
        XEnvironment=Cashfree.SANDBOX,
        XClientId=settings.CASHFREE_APP_ID,
        XClientSecret=settings.CASHFREE_SECRET_KEY,
    )


def cashfree_create_order(
    *,
    order_id: str,
    amount: Decimal,
    customer_id: str,
    customer_name: str,
    customer_email: str,
    customer_phone: str,
    return_url: str,
) -> dict[str, str]:
    """Create a Cashfree order and return order_id + payment_session_id."""
    client = _get_cashfree_client()
    safe_name = customer_name.strip()
    if len(safe_name) < 3:
        safe_name = f"{safe_name} User"

    req = CreateOrderRequest(
        order_id=order_id,
        order_amount=float(amount),
        order_currency="INR",
        customer_details=CustomerDetails(
            customer_id=customer_id,
            customer_name=safe_name[:100],
            customer_email=customer_email,
            customer_phone=customer_phone,
        ),
        order_meta=OrderMeta(return_url=return_url),
    )
    try:
        response = client.PGCreateOrder(req)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Cashfree create order failed: {exc}",
        ) from exc

    data = response.data
    return {
        "order_id": data.order_id,
        "payment_session_id": data.payment_session_id,
    }


def cashfree_fetch_order_payments(order_id: str) -> list[GatewayPaymentInfo]:
    """Fetch all payment attempts for an order from Cashfree."""
    client = _get_cashfree_client()
    try:
        response = client.PGOrderFetchPayments(order_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Cashfree fetch payments failed: {exc}",
        ) from exc

    items = response.data or []
    results: list[GatewayPaymentInfo] = []
    for item in items:
        cf_pid = str(item.cf_payment_id) if item.cf_payment_id is not None else None
        amt = Decimal(str(item.payment_amount)) if item.payment_amount is not None else None
        results.append(
            GatewayPaymentInfo(
                cf_payment_id=cf_pid,
                payment_status=(item.payment_status or "PENDING").upper(),
                payment_amount=amt,
            )
        )
    return results


def cashfree_create_refund(
    *,
    order_id: str,
    refund_id: str,
    amount: Decimal,
    reason: str,
) -> str:
    """Trigger a refund on Cashfree and return normalized local status ('pending' or 'processed')."""
    client = _get_cashfree_client()
    req = OrderCreateRefundRequest(
        refund_amount=float(amount),
        refund_id=refund_id,
        refund_note=reason[:100],
        refund_speed="STANDARD",
    )
    response = client.PGOrderCreateRefund(order_id, req)
    cf_refund_status = (getattr(response.data, "refund_status", None) or "PENDING").upper()
    if cf_refund_status == "SUCCESS":
        return "processed"
    if cf_refund_status == "FAILED":
        return "failed"
    return "pending"


def verify_cashfree_webhook_signature(
    raw_body: str,
    timestamp: str,
    signature: str,
) -> bool:
    """Verify Cashfree webhook HMAC-SHA256 signature (timestamp + raw_body, Base64)."""
    secret = settings.CASHFREE_WEBHOOK_SECRET or settings.CASHFREE_SECRET_KEY
    if not secret or not timestamp or not signature:
        return False

    signed_payload = f"{timestamp}{raw_body}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature)


def create_payment_order(
    db: Session,
    current_user: User,
    booking_code: str,
    customer_phone: str,
) -> CreateOrderResponseSchema:
    """Create a Cashfree payment order for an active (unexpired) held booking."""
    now = datetime.now(timezone.utc)
    normalized_code = booking_code.strip().upper()

    booking = db.scalar(
        select(Booking)
        .where(Booking.booking_code == normalized_code)
        .with_for_update()
    )
    if booking is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found",
        )
    if booking.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not own this booking",
        )
    if booking.status != "held":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot create payment for booking with status '{booking.status}'",
        )
    if booking.hold_expires_at is not None and booking.hold_expires_at <= now:
        slot = db.scalar(select(Slot).where(Slot.id == booking.slot_id).with_for_update())
        booking.status = "expired"
        if slot is not None and slot.status == "held":
            slot.status = "available"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Booking hold has expired. Please hold an available slot again.",
        )

    gateway_order_id = f"TB_{booking.booking_code.replace('-', '')}_{secrets.token_hex(3).upper()}"
    return_url = (
        f"{settings.FRONTEND_BASE_URL.rstrip('/')}"
        f"/checkout.html?booking_code={booking.booking_code}&order_id={{order_id}}"
    )

    cf_order = cashfree_create_order(
        order_id=gateway_order_id,
        amount=booking.amount,
        customer_id=f"tbuser{current_user.id}",
        customer_name=current_user.name,
        customer_email=current_user.email,
        customer_phone=customer_phone,
        return_url=return_url,
    )

    payment = Payment(
        booking_id=booking.id,
        gateway_order_id=cf_order["order_id"],
        amount=booking.amount,
        status="created",
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    return CreateOrderResponseSchema(
        payment_id=payment.id,
        booking_code=booking.booking_code,
        gateway_order_id=payment.gateway_order_id,
        payment_session_id=cf_order["payment_session_id"],
        amount=payment.amount,
        status=payment.status,
        cashfree_env=settings.CASHFREE_ENV,
    )


def _pick_authoritative_payment(attempts: list[GatewayPaymentInfo]) -> GatewayPaymentInfo | None:
    """Prefer SUCCESS over FAILED/PENDING when an order has multiple payment attempts."""
    for item in attempts:
        if item.payment_status == "SUCCESS":
            return item
    for item in attempts:
        if item.payment_status in {"FAILED", "USER_DROPPED", "CANCELLED"}:
            return item
    return attempts[0] if attempts else None


def _reconcile_payment_in_db(
    db: Session,
    *,
    order_id: str,
    cf_payment_id: str | None,
    cf_status: str,
    paid_amount: Decimal | None,
) -> tuple[PaymentResultResponseSchema, bool]:
    """Idempotently apply a Cashfree payment status to Payment, Booking, and Slot.

    Returns (response_schema, late_payment_refunded_flag).
    """
    now = datetime.now(timezone.utc)

    lookup = db.scalar(
        select(Payment)
        .options(joinedload(Payment.booking))
        .where(Payment.gateway_order_id == order_id)
    )
    if lookup is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment order not found",
        )

    # Strict lock order: Slot -> Booking -> Payment (matches expire_stale_holds to prevent deadlocks).
    slot = db.scalar(
        select(Slot).where(Slot.id == lookup.booking.slot_id).with_for_update()
    )
    booking = db.scalar(
        select(Booking).where(Booking.id == lookup.booking_id).with_for_update()
    )
    payment = db.scalar(
        select(Payment).where(Payment.id == lookup.id).with_for_update()
    )

    # Idempotency guard: never double-confirm a payment that is already paid.
    if payment.status == "paid":
        return (
            PaymentResultResponseSchema(
                booking_code=booking.booking_code,
                booking_status=booking.status,
                slot_status=slot.status,
                gateway_order_id=payment.gateway_order_id,
                gateway_payment_id=payment.gateway_payment_id,
                payment_status=payment.status,
                amount=payment.amount,
                message="Payment already verified",
                created_at=payment.created_at,
            ),
            False,
        )

    if cf_status == "SUCCESS":
        if paid_amount is not None and paid_amount < booking.amount:
            payment.status = "failed"
            if cf_payment_id:
                payment.gateway_payment_id = cf_payment_id
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Paid amount is less than booking amount",
            )

        hold_valid = booking.status == "held" and (
            booking.hold_expires_at is None or booking.hold_expires_at > now
        )

        if hold_valid:
            payment.status = "paid"
            if cf_payment_id:
                payment.gateway_payment_id = cf_payment_id
            booking.status = "paid"
            booking.hold_expires_at = None
            slot.status = "booked"
            db.commit()
            return (
                PaymentResultResponseSchema(
                    booking_code=booking.booking_code,
                    booking_status=booking.status,
                    slot_status=slot.status,
                    gateway_order_id=payment.gateway_order_id,
                    gateway_payment_id=payment.gateway_payment_id,
                    payment_status=payment.status,
                    amount=payment.amount,
                    message="Payment confirmed and slot booked",
                    created_at=payment.created_at,
                ),
                False,
            )

        # Hold expired (or booking was already expired/cancelled) before payment completed.
        # Record the payment accurately, release the hold if needed, and trigger an auto-refund.
        payment.status = "paid"
        if cf_payment_id:
            payment.gateway_payment_id = cf_payment_id
        if booking.status == "held":
            booking.status = "expired"
            if slot.status == "held":
                slot.status = "available"
        db.commit()

        refund_reason = "Payment succeeded after booking hold expired"
        refund_id = f"RF_{payment.gateway_order_id}_{secrets.token_hex(2).upper()}"
        try:
            refund_status = cashfree_create_refund(
                order_id=payment.gateway_order_id,
                refund_id=refund_id,
                amount=payment.amount,
                reason=refund_reason,
            )
            msg = "Hold expired before payment completed; automatic refund initiated"
        except Exception:
            refund_status = "failed"
            refund_reason = "Late payment auto-refund failed; requires manual review"
            msg = "Hold expired before payment completed; flagged for manual refund"

        refund = Refund(
            payment_id=payment.id,
            amount=payment.amount,
            status=refund_status,
            reason=refund_reason,
        )
        db.add(refund)
        db.commit()

        return (
            PaymentResultResponseSchema(
                booking_code=booking.booking_code,
                booking_status=booking.status,
                slot_status=slot.status,
                gateway_order_id=payment.gateway_order_id,
                gateway_payment_id=payment.gateway_payment_id,
                payment_status=payment.status,
                amount=payment.amount,
                message=msg,
                created_at=payment.created_at,
            ),
            True,
        )

    if cf_status in {"FAILED", "USER_DROPPED", "CANCELLED"}:
        payment.status = "failed"
        if cf_payment_id:
            payment.gateway_payment_id = cf_payment_id
        db.commit()
        return (
            PaymentResultResponseSchema(
                booking_code=booking.booking_code,
                booking_status=booking.status,
                slot_status=slot.status,
                gateway_order_id=payment.gateway_order_id,
                gateway_payment_id=payment.gateway_payment_id,
                payment_status=payment.status,
                amount=payment.amount,
                message="Payment failed; you can retry while your hold is still active",
                created_at=payment.created_at,
            ),
            False,
        )

    return (
        PaymentResultResponseSchema(
            booking_code=booking.booking_code,
            booking_status=booking.status,
            slot_status=slot.status,
            gateway_order_id=payment.gateway_order_id,
            gateway_payment_id=payment.gateway_payment_id,
            payment_status=payment.status,
            amount=payment.amount,
            message="Payment is still pending",
            created_at=payment.created_at,
        ),
        False,
    )


def verify_order_payment(
    db: Session,
    current_user: User,
    order_id: str,
) -> PaymentResultResponseSchema:
    """Verify payment directly with Cashfree and confirm booking idempotently."""
    lookup = db.scalar(
        select(Payment)
        .options(joinedload(Payment.booking).joinedload(Booking.slot))
        .where(Payment.gateway_order_id == order_id)
    )
    if lookup is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment order not found",
        )
    if lookup.booking.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to verify this payment",
        )

    # Fast idempotent path: avoid an external Cashfree call if already paid.
    if lookup.status == "paid":
        return PaymentResultResponseSchema(
            booking_code=lookup.booking.booking_code,
            booking_status=lookup.booking.status,
            slot_status=lookup.booking.slot.status,
            gateway_order_id=lookup.gateway_order_id,
            gateway_payment_id=lookup.gateway_payment_id,
            payment_status=lookup.status,
            amount=lookup.amount,
            message="Payment already verified",
            created_at=lookup.created_at,
        )

    attempts = cashfree_fetch_order_payments(order_id)
    chosen = _pick_authoritative_payment(attempts)
    if chosen is None:
        return PaymentResultResponseSchema(
            booking_code=lookup.booking.booking_code,
            booking_status=lookup.booking.status,
            slot_status=lookup.booking.slot.status,
            gateway_order_id=lookup.gateway_order_id,
            gateway_payment_id=lookup.gateway_payment_id,
            payment_status=lookup.status,
            amount=lookup.amount,
            message="No payment attempt recorded at Cashfree yet",
            created_at=lookup.created_at,
        )

    result, late_refunded = _reconcile_payment_in_db(
        db,
        order_id=order_id,
        cf_payment_id=chosen.cf_payment_id,
        cf_status=chosen.payment_status,
        paid_amount=chosen.payment_amount,
    )
    if late_refunded:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=result.message,
        )
    return result


def handle_webhook_event(db: Session, payload: dict) -> dict[str, str]:
    """Process a signature-verified Cashfree webhook payload."""
    event_type = payload.get("type", "")
    data = payload.get("data") or {}
    order_data = data.get("order") or {}
    payment_data = data.get("payment") or {}

    order_id = order_data.get("order_id")
    if not order_id:
        return {"status": "ignored", "reason": "missing_order_id"}

    exists = db.scalar(select(Payment.id).where(Payment.gateway_order_id == order_id))
    if exists is None:
        return {"status": "ignored", "reason": "unknown_order"}

    cf_payment_id = (
        str(payment_data["cf_payment_id"])
        if payment_data.get("cf_payment_id") is not None
        else None
    )
    cf_status = (payment_data.get("payment_status") or "").upper()
    if not cf_status:
        if event_type == "PAYMENT_SUCCESS_WEBHOOK":
            cf_status = "SUCCESS"
        elif event_type in {"PAYMENT_FAILED_WEBHOOK", "PAYMENT_USER_DROPPED_WEBHOOK"}:
            cf_status = "FAILED"

    raw_amt = payment_data.get("payment_amount")
    paid_amount = Decimal(str(raw_amt)) if raw_amt is not None else None

    result, _ = _reconcile_payment_in_db(
        db,
        order_id=order_id,
        cf_payment_id=cf_payment_id,
        cf_status=cf_status,
        paid_amount=paid_amount,
    )
    return {"status": "processed", "payment_status": result.payment_status}
