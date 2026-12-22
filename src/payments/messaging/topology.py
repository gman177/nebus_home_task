from faststream.rabbit import ExchangeType, RabbitBroker, RabbitExchange, RabbitQueue

from payments.messaging.events import PAYMENTS_NEW_ROUTING_KEY
from payments.messaging.retry import RetryPolicy, retry_routing_key

PAYMENTS_EXCHANGE = RabbitExchange("payments", type=ExchangeType.DIRECT, durable=True)
RETRY_EXCHANGE = RabbitExchange(
    "payments.retry", type=ExchangeType.DIRECT, durable=True
)
DEAD_LETTER_EXCHANGE = RabbitExchange(
    "payments.dlx", type=ExchangeType.DIRECT, durable=True
)

PAYMENTS_NEW_QUEUE = RabbitQueue(
    "payments.new",
    durable=True,
    routing_key=PAYMENTS_NEW_ROUTING_KEY,
    arguments={
        "x-dead-letter-exchange": DEAD_LETTER_EXCHANGE.name,
        "x-dead-letter-routing-key": PAYMENTS_NEW_ROUTING_KEY,
    },
)

DEAD_LETTER_QUEUE = RabbitQueue(
    "payments.new.dlq", durable=True, routing_key=PAYMENTS_NEW_ROUTING_KEY
)


def retry_queue(attempt: int, delay_ms: int) -> RabbitQueue:
    name = retry_routing_key(attempt)
    return RabbitQueue(
        name,
        durable=True,
        routing_key=name,
        arguments={
            "x-message-ttl": delay_ms,
            "x-dead-letter-exchange": PAYMENTS_EXCHANGE.name,
            "x-dead-letter-routing-key": PAYMENTS_NEW_ROUTING_KEY,
        },
    )


async def declare_topology(broker: RabbitBroker, policy: RetryPolicy) -> None:
    bindings = [
        (PAYMENTS_EXCHANGE, PAYMENTS_NEW_QUEUE),
        (DEAD_LETTER_EXCHANGE, DEAD_LETTER_QUEUE),
        *(
            (RETRY_EXCHANGE, retry_queue(attempt, policy.delay_ms(attempt)))
            for attempt in policy.retried_attempts()
        ),
    ]
    for exchange, queue in bindings:
        declared_exchange = await broker.declare_exchange(exchange)
        declared_queue = await broker.declare_queue(queue)
        await declared_queue.bind(declared_exchange, routing_key=queue.routing())
