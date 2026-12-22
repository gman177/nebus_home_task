import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from payments.consumer.processing import WebhookDeliveryError
from payments.consumer.webhook import HttpWebhookNotifier
from payments.models import Currency, Payment, PaymentStatus

type Handler = Callable[[httpx.Request], httpx.Response]


def make_payment() -> Payment:
    return Payment(
        id=uuid4(),
        amount=Decimal("1500.00"),
        currency=Currency.RUB,
        description="Order #42",
        meta={"order_id": 42},
        status=PaymentStatus.SUCCEEDED,
        webhook_url="http://sink/webhook",
        processed_at=datetime(2026, 12, 20, 15, 40, tzinfo=UTC),
    )


async def notify(payment: Payment, handler: Handler) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await HttpWebhookNotifier(client).notify(payment)


async def test_posts_event_for_payment() -> None:
    payment = make_payment()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    await notify(payment, handler)

    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == payment.webhook_url
    assert request.headers["X-Event-Id"] == str(payment.id)
    assert json.loads(request.content) == {
        "event_id": str(payment.id),
        "type": "payment.succeeded",
        "payment_id": str(payment.id),
        "status": "succeeded",
        "amount": "1500.00",
        "currency": "RUB",
        "metadata": {"order_id": 42},
        "processed_at": "2026-12-20T15:40:00Z",
    }


@pytest.mark.parametrize("status_code", [302, 404, 500, 503])
async def test_non_2xx_response_fails(status_code: int) -> None:
    with pytest.raises(WebhookDeliveryError, match=f"HTTP {status_code}"):
        await notify(make_payment(), lambda _: httpx.Response(status_code))


@pytest.mark.parametrize(
    "error", [httpx.ConnectError("refused"), httpx.ReadTimeout("timed out")]
)
async def test_transport_error_fails(error: httpx.HTTPError) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(WebhookDeliveryError, match=type(error).__name__):
        await notify(make_payment(), handler)
