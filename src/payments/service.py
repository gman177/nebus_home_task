from dataclasses import dataclass
from uuid import UUID

from payments.db import SessionFactory
from payments.messaging.events import PAYMENTS_NEW_ROUTING_KEY, PaymentCreatedEvent
from payments.models import Payment
from payments.repository import NewPayment, OutboxRepository, PaymentRepository
from payments.schemas import PaymentCreate


class IdempotencyKeyReusedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CreationResult:
    payment: Payment
    replayed: bool


class PaymentService:
    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

    async def create(
        self, request: PaymentCreate, idempotency_key: str
    ) -> CreationResult:
        request_hash = request.fingerprint()
        async with self._sessions.begin() as session:
            payments = PaymentRepository(session)
            payment = await payments.insert_if_absent(
                NewPayment(
                    amount=request.amount,
                    currency=request.currency,
                    description=request.description,
                    meta=request.metadata,
                    webhook_url=str(request.webhook_url),
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                )
            )
            if payment is not None:
                OutboxRepository(session).add(
                    aggregate_id=payment.id,
                    routing_key=PAYMENTS_NEW_ROUTING_KEY,
                    payload=PaymentCreatedEvent(payment_id=payment.id).model_dump(
                        mode="json"
                    ),
                )
                return CreationResult(payment, replayed=False)
            existing = await payments.get_by_idempotency_key(idempotency_key)

        if existing.request_hash != request_hash:
            raise IdempotencyKeyReusedError(idempotency_key)
        return CreationResult(existing, replayed=True)

    async def get(self, payment_id: UUID) -> Payment | None:
        async with self._sessions() as session:
            return await PaymentRepository(session).get(payment_id)
