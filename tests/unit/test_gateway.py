import random

import pytest

from payments.consumer.gateway import EmulatedGateway
from payments.models import Payment, PaymentStatus


@pytest.mark.parametrize(
    ("success_rate", "expected"),
    [(1.0, PaymentStatus.SUCCEEDED), (0.0, PaymentStatus.FAILED)],
)
async def test_outcome_follows_success_rate(
    success_rate: float, expected: PaymentStatus
) -> None:
    gateway = EmulatedGateway(0, 0, success_rate)

    assert await gateway.charge(Payment()) is expected


async def test_success_share_is_close_to_rate() -> None:
    gateway = EmulatedGateway(0, 0, 0.9, rng=random.Random(42))

    results = [await gateway.charge(Payment()) for _ in range(2000)]

    share = results.count(PaymentStatus.SUCCEEDED) / len(results)
    assert 0.87 < share < 0.93
