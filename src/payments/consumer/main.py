from faststream import FastStream
from faststream.rabbit import Channel, RabbitBroker

from payments.config import Settings, get_settings
from payments.consumer.gateway import EmulatedGateway
from payments.consumer.handler import register_payment_handler
from payments.consumer.processing import PaymentProcessor
from payments.consumer.webhook import HttpWebhookNotifier, create_http_client
from payments.db import create_async_db_engine, create_session_factory
from payments.logs import configure_logging
from payments.messaging.retry import RetryPolicy
from payments.messaging.topology import declare_topology


def create_app(settings: Settings | None = None) -> FastStream:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    policy = RetryPolicy.from_settings(settings)
    broker = RabbitBroker(
        settings.rabbit_url,
        default_channel=Channel(
            prefetch_count=settings.consumer_prefetch, on_return_raises=True
        ),
    )
    engine = create_async_db_engine(settings.database_url)
    http_client = create_http_client(settings.webhook_timeout_s)
    processor = PaymentProcessor(
        create_session_factory(engine),
        EmulatedGateway(
            settings.gateway_min_delay_s,
            settings.gateway_max_delay_s,
            settings.gateway_success_rate,
        ),
        HttpWebhookNotifier(http_client),
    )
    register_payment_handler(broker, processor, policy)

    app = FastStream(broker)

    @app.on_startup
    async def declare_topology_before_subscribing() -> None:
        await broker.connect()
        await declare_topology(broker, policy)

    @app.after_shutdown
    async def release_resources() -> None:
        await http_client.aclose()
        await engine.dispose()

    return app
