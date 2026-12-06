import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.schemas.payment import (
    CreateOrderRequestSchema,
    CreateOrderResponseSchema,
    PaymentResultResponseSchema,
    VerifyPaymentRequestSchema,
)
from app.services.payment_service import (
    create_payment_order,
    handle_webhook_event,
    verify_cashfree_webhook_signature,
    verify_order_payment,
)
from app.utils.dependencies import get_current_user

router = APIRouter(prefix="/payments", tags=["Payments"])


@router.post("/create-order", response_model=CreateOrderResponseSchema)
def create_order(
    payload: CreateOrderRequestSchema,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CreateOrderResponseSchema:
    """Create a Cashfree sandbox order for an active held booking."""
    return create_payment_order(
        db=db,
        current_user=current_user,
        booking_code=payload.booking_code,
        customer_phone=payload.customer_phone,
    )


@router.post("/verify", response_model=PaymentResultResponseSchema)
def verify_payment(
    payload: VerifyPaymentRequestSchema,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaymentResultResponseSchema:
    """Confirm payment status from Cashfree and finalize the booking idempotently."""
    return verify_order_payment(
        db=db,
        current_user=current_user,
        order_id=payload.order_id,
    )


@router.post("/webhook")
async def cashfree_webhook(
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Handle Cashfree payment webhooks after verifying the HMAC-SHA256 signature."""
    raw_bytes = await request.body()
    raw_body = raw_bytes.decode("utf-8")
    signature = request.headers.get("x-webhook-signature", "")
    timestamp = request.headers.get("x-webhook-timestamp", "")

    if not verify_cashfree_webhook_signature(raw_body, timestamp, signature):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature",
        )

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload",
        ) from exc

    return handle_webhook_event(db, payload)
