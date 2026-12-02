"""Northwind data model. Amounts are integer cents; dates are calendar dates."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal["processing", "shipped", "delivered", "cancelled"]
Tier = Literal["standard", "gold"]
EmailTemplate = Literal[
    "refund_issued",
    "order_cancelled",
    "address_updated",
    "escalation_opened",
    "general_reply",
]


class Customer(BaseModel):
    id: str
    name: str
    email: str
    tier: Tier


class Order(BaseModel):
    id: str
    customer_id: str
    item: str
    status: OrderStatus
    total_cents: int = Field(ge=0)
    refunded_cents: int = Field(default=0, ge=0)
    placed_on: date
    delivered_on: date | None = None
    shipping_address: str


class Refund(BaseModel):
    id: str
    order_id: str
    amount_cents: int
    reason: str


class OutboxEmail(BaseModel):
    """An email waiting to be sent. Sending happens after commit, from the outbox."""

    id: str
    customer_id: str
    template: EmailTemplate
    order_id: str | None = None


class Escalation(BaseModel):
    id: str
    customer_id: str
    order_id: str | None = None
    reason: str


class Note(BaseModel):
    id: str
    customer_id: str
    order_id: str | None = None
    text: str


class WorldState(BaseModel):
    seed: int
    today: date
    customers: dict[str, Customer]
    orders: dict[str, Order]
    refunds: list[Refund] = Field(default_factory=list)
    outbox: list[OutboxEmail] = Field(default_factory=list)
    escalations: list[Escalation] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
