from datetime import datetime
from decimal import Decimal
from typing import Any, Self
from uuid import UUID

import httpx
from pydantic import BaseModel

from payments.consumer.processing import WebhookDeliveryError
from payments.models import Currency, Payment, PaymentStatus


class WebhookEvent(BaseModel):
    event_id: UUID
    type: str
    payment_id: UUID
    status: PaymentStatus
    amount: Decimal
    currency: Currency
    metadata: dict[str, Any]
    processed_at: datetime | None

    @classmethod
    def from_payment(cls, payment: Payment) -> Self:
        return cls(
            event_id=payment.id,
            type=f"payment.{payment.status}",
            payment_id=payment.id,
            status=payment.status,
            amount=payment.amount,
            currency=payment.currency,
            metadata=payment.meta,
            processed_at=payment.processed_at,
        )


class HttpWebhookNotifier:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def notify(self, payment: Payment) -> None:
        event = WebhookEvent.from_payment(payment)
        try:
            response = await self._client.post(
                payment.webhook_url,
                content=event.model_dump_json(),
                headers={
                    "Content-Type": "application/json",
                    "X-Event-Id": str(event.event_id),
                },
            )
        except httpx.HTTPError as exc:
            raise WebhookDeliveryError(f"{type(exc).__name__}: {exc}") from exc
        if not response.is_success:
            raise WebhookDeliveryError(f"HTTP {response.status_code}")


def create_http_client(timeout_s: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_s, follow_redirects=False)
