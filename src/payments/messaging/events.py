from uuid import UUID

from pydantic import BaseModel

PAYMENTS_NEW_ROUTING_KEY = "payments.new"
ATTEMPT_HEADER = "attempt"


class PaymentCreatedEvent(BaseModel):
    payment_id: UUID
