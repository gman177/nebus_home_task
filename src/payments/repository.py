from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from payments.models import ERROR_MAX_LENGTH, Currency, Outbox, Payment, PaymentStatus


@dataclass(frozen=True, slots=True)
class NewPayment:
    amount: Decimal
    currency: Currency
    description: str
    meta: dict[str, Any]
    webhook_url: str
    idempotency_key: str
    request_hash: str


class PaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_if_absent(self, new: NewPayment) -> Payment | None:
        stmt = (
            insert(Payment)
            .values(asdict(new))
            .on_conflict_do_nothing(index_elements=[Payment.idempotency_key])
            .returning(Payment)
        )
        return (await self._session.scalars(stmt)).one_or_none()

    async def get(self, payment_id: UUID) -> Payment | None:
        return await self._session.get(Payment, payment_id)

    async def get_one(self, payment_id: UUID) -> Payment:
        return await self._session.get_one(Payment, payment_id)

    async def get_by_idempotency_key(self, key: str) -> Payment:
        stmt = select(Payment).where(Payment.idempotency_key == key)
        return (await self._session.scalars(stmt)).one()

    async def finalize(self, payment_id: UUID, status: PaymentStatus) -> Payment | None:
        stmt = (
            update(Payment)
            .where(Payment.id == payment_id, Payment.status == PaymentStatus.PENDING)
            .values(status=status, processed_at=func.now())
            .returning(Payment)
        )
        return (await self._session.scalars(stmt)).one_or_none()

    async def record_webhook_failure(self, payment_id: UUID, error: str) -> None:
        await self._update(
            payment_id,
            webhook_attempts=Payment.webhook_attempts + 1,
            webhook_last_error=error[:ERROR_MAX_LENGTH],
        )

    async def mark_webhook_delivered(self, payment_id: UUID) -> None:
        await self._update(
            payment_id,
            webhook_attempts=Payment.webhook_attempts + 1,
            webhook_delivered_at=func.now(),
        )

    async def _update(self, payment_id: UUID, **values: Any) -> None:
        stmt = (
            update(Payment)
            .where(Payment.id == payment_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        await self._session.execute(stmt)


class OutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(
        self, aggregate_id: UUID, routing_key: str, payload: dict[str, Any]
    ) -> None:
        self._session.add(
            Outbox(aggregate_id=aggregate_id, routing_key=routing_key, payload=payload)
        )

    async def lock_unpublished(self, limit: int) -> Sequence[Outbox]:
        stmt = (
            select(Outbox)
            .where(Outbox.published_at.is_(None))
            .order_by(Outbox.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return (await self._session.scalars(stmt)).all()
