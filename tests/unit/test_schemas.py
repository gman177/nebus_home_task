from typing import Any

from payments.schemas import PaymentCreate

BODY: dict[str, Any] = {
    "amount": "100.50",
    "currency": "USD",
    "description": "Order",
    "metadata": {"a": 1, "b": {"c": 2}},
    "webhook_url": "https://example.com/hook",
}


def fingerprint(**override: Any) -> str:
    return PaymentCreate.model_validate(BODY | override).fingerprint()


def test_fingerprint_ignores_amount_formatting() -> None:
    assert fingerprint(amount="100.5") == fingerprint(amount=100.5) == fingerprint()


def test_fingerprint_ignores_metadata_key_order() -> None:
    assert fingerprint(metadata={"b": {"c": 2}, "a": 1}) == fingerprint()


def test_fingerprint_changes_with_content() -> None:
    assert fingerprint(amount="100.51") != fingerprint()
    assert fingerprint(currency="EUR") != fingerprint()
    assert fingerprint(metadata={}) != fingerprint()
