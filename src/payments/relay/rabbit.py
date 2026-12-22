from faststream.rabbit import RabbitBroker

from payments.messaging.events import ATTEMPT_HEADER
from payments.messaging.topology import PAYMENTS_EXCHANGE
from payments.models import Outbox


class RabbitOutboxPublisher:
    def __init__(self, broker: RabbitBroker, timeout_s: float) -> None:
        self._broker = broker
        self._timeout_s = timeout_s

    async def publish(self, entry: Outbox) -> None:
        await self._broker.publish(
            entry.payload,
            exchange=PAYMENTS_EXCHANGE,
            routing_key=entry.routing_key,
            message_id=str(entry.id),
            headers={ATTEMPT_HEADER: 1},
            persist=True,
            timeout=self._timeout_s,
        )
