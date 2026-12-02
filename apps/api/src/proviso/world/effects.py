"""Effects: the only way the world changes.

Every write tool turns its arguments into one effect and hands it to ``World.apply``.
Because changes are data, they can be buffered, checked against invariants and the policy,
and only then committed. That is what makes safe fallback possible later.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from proviso.world.models import EmailTemplate


class RefundIssued(BaseModel):
    kind: Literal["refund_issued"] = "refund_issued"
    order_id: str
    amount_cents: int
    reason: str


class OrderCancelled(BaseModel):
    kind: Literal["order_cancelled"] = "order_cancelled"
    order_id: str


class AddressUpdated(BaseModel):
    kind: Literal["address_updated"] = "address_updated"
    order_id: str
    new_address: str


class EmailQueued(BaseModel):
    kind: Literal["email_queued"] = "email_queued"
    customer_id: str
    template: EmailTemplate
    order_id: str | None = None


class Escalated(BaseModel):
    kind: Literal["escalated"] = "escalated"
    customer_id: str
    order_id: str | None = None
    reason: str


class NoteAdded(BaseModel):
    kind: Literal["note_added"] = "note_added"
    customer_id: str
    order_id: str | None = None
    text: str


Effect = Annotated[
    RefundIssued | OrderCancelled | AddressUpdated | EmailQueued | Escalated | NoteAdded,
    Field(discriminator="kind"),
]
