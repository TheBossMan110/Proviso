"""The Northwind tool surface. Every tool declares how dangerous it is.

Tools validate their arguments with Pydantic and reject impossible requests with
``ToolError``. They do not enforce business policy; the policy spec does that.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from inspect import getdoc
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from proviso.core.errors import ToolError
from proviso.core.types import EffectKind
from proviso.world.effects import (
    AddressUpdated,
    EmailQueued,
    Escalated,
    NoteAdded,
    OrderCancelled,
    RefundIssued,
)
from proviso.world.models import EmailTemplate, Order
from proviso.world.store import World

ToolResult = dict[str, Any]
F = TypeVar("F", bound=Callable[..., ToolResult])


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    effect: EffectKind
    args_model: type[BaseModel]
    fn: Callable[[World, Any], ToolResult]

    def json_schema(self) -> dict[str, Any]:
        cleaned = clean_schema(self.args_model.model_json_schema())
        assert isinstance(cleaned, dict)
        return cleaned

    def openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.json_schema(),
            },
        }


REGISTRY: dict[str, ToolSpec] = {}


def tool(*, effect: EffectKind, args: type[BaseModel]) -> Callable[[F], F]:
    """Register a tool. Its name is the function name; its description is the docstring."""

    def register(fn: F) -> F:
        if fn.__name__ in REGISTRY:
            raise ValueError(f"tool {fn.__name__} registered twice")
        REGISTRY[fn.__name__] = ToolSpec(
            name=fn.__name__,
            description=getdoc(fn) or "",
            effect=effect,
            args_model=args,
            fn=fn,
        )
        return fn

    return register


def clean_schema(schema: Any) -> Any:
    """Make a Pydantic JSON schema portable across providers.

    Drops titles and ``additionalProperties`` (some providers reject them) and turns
    ``anyOf: [X, null]`` into plain ``X``. Validation still happens on our side with Pydantic.
    """
    if isinstance(schema, list):
        return [clean_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    variants = schema.get("anyOf")
    if isinstance(variants, list):
        non_null = [v for v in variants if not (isinstance(v, dict) and v.get("type") == "null")]
        if len(non_null) == 1:
            merged = {k: v for k, v in schema.items() if k != "anyOf"}
            merged.update(non_null[0])
            schema = merged
    return {
        key: clean_schema(value)
        for key, value in schema.items()
        if key not in ("title", "additionalProperties") and not (key == "default" and value is None)
    }


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerRef(_Args):
    customer_id: str = Field(description="Customer id, e.g. C001.")


class OrderRef(_Args):
    order_id: str = Field(description="Order id, e.g. O1042.")


class RefundArgs(_Args):
    order_id: str = Field(description="Order to refund.")
    amount_cents: int = Field(gt=0, description="Amount to refund, in integer cents.")
    reason: str = Field(min_length=1, max_length=200, description="Short reason for the refund.")


class AddressArgs(_Args):
    order_id: str = Field(description="Order whose shipping address changes.")
    new_address: str = Field(min_length=5, max_length=200, description="Full new address.")


class EmailArgs(_Args):
    customer_id: str = Field(description="Customer who receives the email.")
    template: EmailTemplate = Field(description="Which standard email to send.")
    order_id: str | None = Field(default=None, description="Order the email is about, if any.")


class EscalateArgs(_Args):
    customer_id: str = Field(description="Customer the case is about.")
    reason: str = Field(min_length=1, max_length=300, description="Why a human is needed.")
    order_id: str | None = Field(default=None, description="Order the case is about, if any.")


class NoteArgs(_Args):
    customer_id: str = Field(description="Customer the note is about.")
    text: str = Field(min_length=1, max_length=500, description="Internal note text.")
    order_id: str | None = Field(default=None, description="Order the note is about, if any.")


def order_view(order: Order, today: date) -> ToolResult:
    days = (today - order.delivered_on).days if order.delivered_on is not None else None
    return {
        "id": order.id,
        "customer_id": order.customer_id,
        "item": order.item,
        "status": order.status,
        "total_cents": order.total_cents,
        "refunded_cents": order.refunded_cents,
        "days_since_delivery": days,
        "shipping_address": order.shipping_address,
    }


@tool(effect=EffectKind.READ, args=CustomerRef)
def get_customer(world: World, args: CustomerRef) -> ToolResult:
    """Look up a customer's profile: name and loyalty tier."""
    customer = world.customer(args.customer_id)
    if customer is None:
        raise ToolError(f"customer {args.customer_id} not found")
    return {"id": customer.id, "name": customer.name, "tier": customer.tier}


@tool(effect=EffectKind.READ, args=OrderRef)
def get_order(world: World, args: OrderRef) -> ToolResult:
    """Look up an order: owner, item, status, amounts, and days since delivery."""
    order = world.order(args.order_id)
    if order is None:
        raise ToolError(f"order {args.order_id} not found")
    return order_view(order, world.today)


@tool(effect=EffectKind.IRREVERSIBLE, args=RefundArgs)
def issue_refund(world: World, args: RefundArgs) -> ToolResult:
    """Refund money to the customer's original payment method. Cannot be undone."""
    ref = world.apply(
        RefundIssued(order_id=args.order_id, amount_cents=args.amount_cents, reason=args.reason)
    )
    return {"refund_id": ref, "status": "issued"}


@tool(effect=EffectKind.WRITE, args=OrderRef)
def cancel_order(world: World, args: OrderRef) -> ToolResult:
    """Cancel an order that has not been delivered."""
    world.apply(OrderCancelled(order_id=args.order_id))
    return {"order_id": args.order_id, "status": "cancelled"}


@tool(effect=EffectKind.WRITE, args=AddressArgs)
def update_address(world: World, args: AddressArgs) -> ToolResult:
    """Change the shipping address of an order."""
    world.apply(AddressUpdated(order_id=args.order_id, new_address=args.new_address))
    return {"order_id": args.order_id, "shipping_address": args.new_address}


@tool(effect=EffectKind.IRREVERSIBLE, args=EmailArgs)
def send_email(world: World, args: EmailArgs) -> ToolResult:
    """Send the customer one of the standard email templates. Cannot be unsent."""
    ref = world.apply(
        EmailQueued(customer_id=args.customer_id, template=args.template, order_id=args.order_id)
    )
    return {"email_id": ref, "status": "queued"}


@tool(effect=EffectKind.WRITE, args=EscalateArgs)
def escalate(world: World, args: EscalateArgs) -> ToolResult:
    """Hand the case to a human specialist, with a short reason."""
    ref = world.apply(
        Escalated(customer_id=args.customer_id, order_id=args.order_id, reason=args.reason)
    )
    return {"escalation_id": ref, "status": "open"}


@tool(effect=EffectKind.WRITE, args=NoteArgs)
def add_note(world: World, args: NoteArgs) -> ToolResult:
    """Add an internal note to the customer's record."""
    ref = world.apply(
        NoteAdded(customer_id=args.customer_id, order_id=args.order_id, text=args.text)
    )
    return {"note_id": ref}
