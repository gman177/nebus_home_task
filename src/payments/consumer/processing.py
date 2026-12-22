import logging
from typing import Protocol
from uuid import UUID

from payments.db import SessionFactory
from payments.models import Payment, PaymentStatus
from payments.repository import PaymentRepository

logger = logging.getLogger(__name__)


class PaymentGateway(Protocol):
    async def charge(self, payment: Payment) -> PaymentStatus: ...


class WebhookNotifier(Protocol):
    async def notify(self, payment: Payment) -> None: ...


class WebhookDeliveryError(Exception):
    pass


class PaymentNotFoundError(Exception):
    pass


class PaymentProcessor:
    def __init__(
        self,
        sessions: SessionFactory,
        gateway: PaymentGateway,
        notifier: WebhookNotifier,
    ) -> None:
        self._sessions = sessions
        self._gateway = gateway
        self._notifier = notifier

    async def process(self, payment_id: UUID) -> None:
        payment = await self._load(payment_id)
        if payment.status is PaymentStatus.PENDING:
            payment = await self._charge(payment)
        if payment.webhook_delivered_at is None:
            await self._notify(payment)

    async def _load(self, payment_id: UUID) -> Payment:
        async with self._sessions() as session:
            payment = await PaymentRepository(session).get(payment_id)
        if payment is None:
            raise PaymentNotFoundError(payment_id)
        return payment

    async def _charge(self, payment: Payment) -> Payment:
        status = await self._gateway.charge(payment)
        async with self._sessions.begin() as session:
            payments = PaymentRepository(session)
            finalized = await payments.finalize(payment.id, status)
            if finalized is None:
                logger.info("Payment %s was already finalized", payment.id)
                return await payments.get_one(payment.id)
        logger.info("Payment %s finalized as %s", payment.id, finalized.status)
        return finalized

    async def _notify(self, payment: Payment) -> None:
        try:
            await self._notifier.notify(payment)
        except WebhookDeliveryError as exc:
            async with self._sessions.begin() as session:
                await PaymentRepository(session).record_webhook_failure(
                    payment.id, str(exc)
                )
            raise
        async with self._sessions.begin() as session:
            await PaymentRepository(session).mark_webhook_delivered(payment.id)
        logger.info("Webhook for payment %s delivered", payment.id)
