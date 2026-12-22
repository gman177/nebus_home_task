import asyncio
import logging
import signal

from faststream.rabbit import Channel, RabbitBroker

from payments.config import get_settings
from payments.db import create_async_db_engine, create_session_factory
from payments.logs import configure_logging
from payments.messaging.retry import RetryPolicy
from payments.messaging.topology import declare_topology
from payments.relay.rabbit import RabbitOutboxPublisher
from payments.relay.worker import OutboxRelay

PUBLISH_TIMEOUT_S = 5.0

logger = logging.getLogger("payments.relay")


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    engine = create_async_db_engine(settings.database_url)
    broker = RabbitBroker(
        settings.rabbit_url, default_channel=Channel(on_return_raises=True)
    )
    relay = OutboxRelay(
        create_session_factory(engine),
        RabbitOutboxPublisher(broker, PUBLISH_TIMEOUT_S),
        batch_size=settings.relay_batch_size,
        poll_interval_s=settings.relay_poll_interval_s,
    )
    try:
        async with broker:
            await declare_topology(broker, RetryPolicy.from_settings(settings))
            logger.info("Outbox relay started")
            await relay.run(stop)
    finally:
        await engine.dispose()
        logger.info("Outbox relay stopped")


if __name__ == "__main__":
    asyncio.run(main())
