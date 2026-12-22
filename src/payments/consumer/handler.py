import logging
from typing import Protocol
from uuid import UUID

from faststream import AckPolicy
from faststream.rabbit import RabbitBroker, RabbitMessage

from payments.consumer.processing import PaymentNotFoundError, WebhookDeliveryError
from payments.messaging.events import ATTEMPT_HEADER, PaymentCreatedEvent
from payments.messaging.retry import DeadLetter, Retry, RetryPolicy
from payments.messaging.topology import (
    PAYMENTS_EXCHANGE,
    PAYMENTS_NEW_QUEUE,
    RETRY_EXCHANGE,
)

logger = logging.getLogger(__name__)


class Processor(Protocol):
    async def process(self, payment_id: UUID) -> None: ...


def register_payment_handler(
    broker: RabbitBroker, processor: Processor, policy: RetryPolicy
) -> None:
    @broker.subscriber(
        PAYMENTS_NEW_QUEUE,
        exchange=PAYMENTS_EXCHANGE,
        ack_policy=AckPolicy.REJECT_ON_ERROR,
    )
    async def handle_payment_created(
        event: PaymentCreatedEvent, message: RabbitMessage
    ) -> None:
        attempt = int(message.headers.get(ATTEMPT_HEADER, 1))
        logger.info("Processing payment %s, attempt %d", event.payment_id, attempt)
        try:
            await processor.process(event.payment_id)
        except PaymentNotFoundError:
            logger.error("Payment %s not found, dead-lettering", event.payment_id)
            raise
        except Exception as exc:
            unexpected = not isinstance(exc, WebhookDeliveryError)
            match policy.next_step(attempt):
                case DeadLetter():
                    logger.error(
                        "Payment %s attempt %d failed: %s; attempts exhausted, "
                        "dead-lettering",
                        event.payment_id,
                        attempt,
                        exc,
                        exc_info=unexpected,
                    )
                    raise
                case Retry(routing_key=routing_key, next_attempt=next_attempt):
                    logger.warning(
                        "Payment %s attempt %d failed: %s; retrying in %d ms",
                        event.payment_id,
                        attempt,
                        exc,
                        policy.delay_ms(attempt),
                        exc_info=unexpected,
                    )
                    await broker.publish(
                        event,
                        exchange=RETRY_EXCHANGE,
                        routing_key=routing_key,
                        message_id=message.message_id,
                        headers={ATTEMPT_HEADER: next_attempt},
                        persist=True,
                    )
