from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response, status

from payments.api.deps import PaymentServiceDep
from payments.schemas import PaymentAccepted, PaymentCreate, PaymentDetails
from payments.service import IdempotencyKeyReusedError

router = APIRouter(prefix="/payments", tags=["payments"])

IdempotencyKey = Annotated[str, Header(min_length=1, max_length=255)]


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_payment(
    body: PaymentCreate,
    idempotency_key: IdempotencyKey,
    request: Request,
    response: Response,
    service: PaymentServiceDep,
) -> PaymentAccepted:
    try:
        result = await service.create(body, idempotency_key)
    except IdempotencyKeyReusedError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "idempotency_key_reused",
                "message": "Idempotency-Key was already used with a different request",
            },
        ) from exc

    response.headers["Location"] = str(
        request.app.url_path_for("get_payment", payment_id=str(result.payment.id))
    )
    if result.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return PaymentAccepted.from_model(result.payment)


@router.get("/{payment_id}", name="get_payment")
async def get_payment(payment_id: UUID, service: PaymentServiceDep) -> PaymentDetails:
    payment = await service.get(payment_id)
    if payment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Payment not found")
    return PaymentDetails.from_model(payment)
