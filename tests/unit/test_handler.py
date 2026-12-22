from typing import Any
from uuid import UUID, uuid4

import pytest
from faststream.rabbit import RabbitBroker, RabbitMessage, TestRabbitBroker
from pydantic import ValidationError

from payments.consumer.handler import register_payment_handler
from payments.consumer.processing import PaymentNotFoundError, WebhookDeliveryError
from payments.messaging.events import PaymentCreatedEvent
from payments.messaging.retry import RetryPolicy
from payments.messaging.topology import PAYMENTS_EXCHANGE, RETRY_EXCHANGE, retry_queue

POLICY = RetryPolicy(max_attempts=3, base_delay_ms=2000)


class StubProcessor:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[UUID] = []
        self._error = error

    async def process(self, payment_id: UUID) -> None:
        self.calls.append(payment_id)
        if self._error is not None:
            raise self._error


class Harness:
    def __init__(self, processor: StubProcessor) -> None:
        self.broker = RabbitBroker()
        self.retries: list[tuple[str, dict[str, Any], str | None]] = []
        register_payment_handler(self.broker, processor, POLICY)
        for attempt in POLICY.retried_attempts():
            self._capture(attempt)

    def _capture(self, attempt: int) -> None:
        queue = retry_queue(attempt, POLICY.delay_ms(attempt))

        @self.broker.subscriber(queue, exchange=RETRY_EXCHANGE)
        async def capture(event: PaymentCreatedEvent, message: RabbitMessage) -> None:
            self.retries.append((queue.name, message.headers, message.message_id))

    async def deliver(self, payload: Any, attempt: int) -> None:
        async with TestRabbitBroker(self.broker) as broker:
            await broker.publish(
                payload,
                exchange=PAYMENTS_EXCHANGE,
                routing_key="payments.new",
                headers={"attempt": attempt},
                message_id="42",
            )


async def test_success_is_not_retried() -> None:
    payment_id = uuid4()
    processor = StubProcessor()
    harness = Harness(processor)

    await harness.deliver({"payment_id": str(payment_id)}, attempt=1)

    assert processor.calls == [payment_id]
    assert harness.retries == []


@pytest.mark.parametrize(
    ("attempt", "retry_queue_name"),
    [(1, "payments.new.retry.1"), (2, "payments.new.retry.2")],
)
async def test_failure_is_retried_with_next_attempt(
    attempt: int, retry_queue_name: str
) -> None:
    harness = Harness(StubProcessor(WebhookDeliveryError("HTTP 500")))

    await harness.deliver({"payment_id": str(uuid4())}, attempt=attempt)

    ((queue, headers, message_id),) = harness.retries
    assert queue == retry_queue_name
    assert headers["attempt"] == attempt + 1
    assert message_id == "42"


async def test_last_attempt_failure_is_rejected() -> None:
    harness = Harness(StubProcessor(WebhookDeliveryError("HTTP 500")))

    with pytest.raises(WebhookDeliveryError):
        await harness.deliver({"payment_id": str(uuid4())}, attempt=3)
    assert harness.retries == []


async def test_missing_payment_is_rejected_without_retry() -> None:
    harness = Harness(StubProcessor(PaymentNotFoundError()))

    with pytest.raises(PaymentNotFoundError):
        await harness.deliver({"payment_id": str(uuid4())}, attempt=1)
    assert harness.retries == []


async def test_invalid_payload_is_rejected_without_processing() -> None:
    processor = StubProcessor()
    harness = Harness(processor)

    with pytest.raises(ValidationError):
        await harness.deliver({"payment_id": "not-a-uuid"}, attempt=1)
    assert processor.calls == []
    assert harness.retries == []
