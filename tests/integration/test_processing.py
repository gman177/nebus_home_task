import asyncio
from uuid import UUID, uuid4

import pytest

from payments.consumer.processing import (
    PaymentNotFoundError,
    PaymentProcessor,
    WebhookDeliveryError,
)
from payments.db import SessionFactory
from payments.models import Payment, PaymentStatus
from payments.repository import PaymentRepository
from payments.schemas import PaymentCreate
from payments.service import PaymentService

BODY = {
    "amount": "10.00",
    "currency": "EUR",
    "description": "Order",
    "webhook_url": "http://sink/webhook",
}


class StubGateway:
    def __init__(
        self, status: PaymentStatus = PaymentStatus.SUCCEEDED, delay_s: float = 0
    ) -> None:
        self.calls = 0
        self._status = status
        self._delay_s = delay_s

    async def charge(self, payment: Payment) -> PaymentStatus:
        self.calls += 1
        await asyncio.sleep(self._delay_s)
        return self._status


class StubNotifier:
    def __init__(self, failures: int = 0) -> None:
        self.delivered: list[tuple[UUID, PaymentStatus]] = []
        self._failures = failures

    async def notify(self, payment: Payment) -> None:
        if self._failures:
            self._failures -= 1
            raise WebhookDeliveryError("HTTP 500")
        self.delivered.append((payment.id, payment.status))


async def create_payment(sessions: SessionFactory) -> UUID:
    result = await PaymentService(sessions).create(
        PaymentCreate.model_validate(BODY), idempotency_key=str(uuid4())
    )
    return result.payment.id


async def load(sessions: SessionFactory, payment_id: UUID) -> Payment:
    async with sessions() as session:
        return await PaymentRepository(session).get_one(payment_id)


@pytest.mark.parametrize("outcome", [PaymentStatus.SUCCEEDED, PaymentStatus.FAILED])
async def test_finalizes_and_notifies(
    sessions: SessionFactory, outcome: PaymentStatus
) -> None:
    payment_id = await create_payment(sessions)
    notifier = StubNotifier()

    await PaymentProcessor(sessions, StubGateway(outcome), notifier).process(payment_id)

    payment = await load(sessions, payment_id)
    assert payment.status is outcome
    assert payment.processed_at is not None
    assert payment.webhook_delivered_at is not None
    assert payment.webhook_attempts == 1
    assert notifier.delivered == [(payment_id, outcome)]


async def test_webhook_failure_is_recorded_and_redelivery_skips_gateway(
    sessions: SessionFactory,
) -> None:
    payment_id = await create_payment(sessions)
    gateway = StubGateway()
    processor = PaymentProcessor(sessions, gateway, StubNotifier(failures=1))

    with pytest.raises(WebhookDeliveryError):
        await processor.process(payment_id)
    failed = await load(sessions, payment_id)
    await processor.process(payment_id)
    delivered = await load(sessions, payment_id)

    assert failed.status is PaymentStatus.SUCCEEDED
    assert failed.webhook_delivered_at is None
    assert failed.webhook_attempts == 1
    assert failed.webhook_last_error == "HTTP 500"
    assert gateway.calls == 1
    assert delivered.webhook_delivered_at is not None
    assert delivered.webhook_attempts == 2


async def test_delivered_payment_is_not_processed_again(
    sessions: SessionFactory,
) -> None:
    payment_id = await create_payment(sessions)
    gateway, notifier = StubGateway(), StubNotifier()
    processor = PaymentProcessor(sessions, gateway, notifier)

    await processor.process(payment_id)
    await processor.process(payment_id)

    assert gateway.calls == 1
    assert len(notifier.delivered) == 1


async def test_unknown_payment_raises(sessions: SessionFactory) -> None:
    processor = PaymentProcessor(sessions, StubGateway(), StubNotifier())

    with pytest.raises(PaymentNotFoundError):
        await processor.process(uuid4())


async def test_finalize_changes_status_once(sessions: SessionFactory) -> None:
    payment_id = await create_payment(sessions)

    async with sessions.begin() as session:
        first = await PaymentRepository(session).finalize(
            payment_id, PaymentStatus.SUCCEEDED
        )
    async with sessions.begin() as session:
        second = await PaymentRepository(session).finalize(
            payment_id, PaymentStatus.FAILED
        )

    assert first is not None and first.status is PaymentStatus.SUCCEEDED
    assert second is None
    assert (await load(sessions, payment_id)).status is PaymentStatus.SUCCEEDED


async def test_concurrent_processing_agrees_on_one_outcome(
    sessions: SessionFactory,
) -> None:
    payment_id = await create_payment(sessions)
    notifier = StubNotifier()
    processors = [
        PaymentProcessor(sessions, StubGateway(status, delay_s=0.05), notifier)
        for status in (PaymentStatus.SUCCEEDED, PaymentStatus.FAILED)
    ]

    await asyncio.gather(*(p.process(payment_id) for p in processors))

    final = (await load(sessions, payment_id)).status
    assert {status for _, status in notifier.delivered} == {final}
