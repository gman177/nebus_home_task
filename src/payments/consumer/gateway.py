import asyncio
import random

from payments.models import Payment, PaymentStatus


class EmulatedGateway:
    def __init__(
        self,
        min_delay_s: float,
        max_delay_s: float,
        success_rate: float,
        rng: random.Random | None = None,
    ) -> None:
        self._min_delay_s = min_delay_s
        self._max_delay_s = max_delay_s
        self._success_rate = success_rate
        self._rng = rng or random.Random()

    async def charge(self, payment: Payment) -> PaymentStatus:
        await asyncio.sleep(self._rng.uniform(self._min_delay_s, self._max_delay_s))
        if self._rng.random() < self._success_rate:
            return PaymentStatus.SUCCEEDED
        return PaymentStatus.FAILED
