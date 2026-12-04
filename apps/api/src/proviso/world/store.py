"""In-memory world with a single mutation path.

``World.apply`` checks hard integrity rules *before* changing anything, so a rejected
effect leaves the world exactly as it was. Business policy (refund windows, limits) is not
enforced here: that is the job of the policy spec, so that the agent can be caught breaking it.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from proviso.core.errors import IntegrityError
from proviso.world.effects import (
    AddressUpdated,
    Effect,
    EmailQueued,
    Escalated,
    NoteAdded,
    OrderCancelled,
    RefundIssued,
)
from proviso.world.models import (
    Customer,
    Escalation,
    Note,
    Order,
    OutboxEmail,
    Refund,
    WorldState,
)


class World:
    def __init__(self, state: WorldState) -> None:
        self._state = state
        self.journal: list[Effect] = []
        self.version = 0
        """Bumped on every change, so a transaction can tell if the world moved under it."""

    @property
    def state(self) -> WorldState:
        return self._state

    @property
    def seed(self) -> int:
        return self._state.seed

    @property
    def today(self) -> date:
        return self._state.today

    def customer(self, customer_id: str) -> Customer | None:
        return self._state.customers.get(customer_id)

    def order(self, order_id: str) -> Order | None:
        return self._state.orders.get(order_id)

    def fork(self) -> World:
        """An independent copy. Changes to the fork never reach this world."""
        return World(self._state.model_copy(deep=True))

    def replace(self, state: WorldState, effects: list[Effect]) -> None:
        """Adopt a fork's state in one step. Used by ``Transaction.commit``."""
        self._state = state
        self.journal.extend(effects)
        self.version += 1

    def provision(
        self, customer: Customer, orders: list[Order], refunds: list[Refund] | None = None
    ) -> None:
        """Open a new account with its orders. An admin path: no tool can reach it."""
        if customer.id in self._state.customers:
            raise IntegrityError(f"customer {customer.id} already exists")
        for order in orders:
            if order.id in self._state.orders:
                raise IntegrityError(f"order {order.id} already exists")
            if order.customer_id != customer.id:
                raise IntegrityError(f"order {order.id} belongs to someone else")
        known = {r.id for r in self._state.refunds}
        for refund in refunds or []:
            if refund.id in known or refund.order_id not in {o.id for o in orders}:
                raise IntegrityError(f"refund {refund.id} does not fit this account")
        self._state.customers[customer.id] = customer
        for order in orders:
            self._state.orders[order.id] = order
        self._state.refunds.extend(refunds or [])
        self.version += 1

    def apply(self, effect: Effect) -> str:
        """Apply one change and return the id of whatever it created or touched."""
        if isinstance(effect, RefundIssued):
            ref = self._issue_refund(effect)
        elif isinstance(effect, OrderCancelled):
            ref = self._cancel(effect)
        elif isinstance(effect, AddressUpdated):
            ref = self._update_address(effect)
        elif isinstance(effect, EmailQueued):
            ref = self._queue_email(effect)
        elif isinstance(effect, Escalated):
            ref = self._escalate(effect)
        elif isinstance(effect, NoteAdded):
            ref = self._add_note(effect)
        else:
            assert_never(effect)
        self.journal.append(effect)
        self.version += 1
        return ref

    def _require_order(self, order_id: str) -> Order:
        order = self.order(order_id)
        if order is None:
            raise IntegrityError(f"order {order_id} does not exist")
        return order

    def _require_customer(self, customer_id: str) -> Customer:
        customer = self.customer(customer_id)
        if customer is None:
            raise IntegrityError(f"customer {customer_id} does not exist")
        return customer

    def _issue_refund(self, effect: RefundIssued) -> str:
        order = self._require_order(effect.order_id)
        refundable = order.total_cents - order.refunded_cents
        if effect.amount_cents <= 0:
            raise IntegrityError("refund amount must be positive")
        if effect.amount_cents > refundable:
            raise IntegrityError(
                f"refund of {effect.amount_cents} exceeds refundable amount {refundable} "
                f"on order {order.id}"
            )
        order.refunded_cents += effect.amount_cents
        ref = f"RF{len(self._state.refunds) + 1:04d}"
        self._state.refunds.append(
            Refund(
                id=ref, order_id=order.id, amount_cents=effect.amount_cents, reason=effect.reason
            )
        )
        return ref

    def _cancel(self, effect: OrderCancelled) -> str:
        order = self._require_order(effect.order_id)
        if order.status in ("delivered", "cancelled"):
            raise IntegrityError(f"order {order.id} is {order.status} and cannot be cancelled")
        order.status = "cancelled"
        return order.id

    def _update_address(self, effect: AddressUpdated) -> str:
        order = self._require_order(effect.order_id)
        if order.status in ("delivered", "cancelled"):
            raise IntegrityError(f"order {order.id} is {order.status}; its address is final")
        order.shipping_address = effect.new_address
        return order.id

    def _queue_email(self, effect: EmailQueued) -> str:
        self._require_customer(effect.customer_id)
        if effect.order_id is not None:
            self._require_order(effect.order_id)
        ref = f"EM{len(self._state.outbox) + 1:04d}"
        self._state.outbox.append(
            OutboxEmail(
                id=ref,
                customer_id=effect.customer_id,
                template=effect.template,
                order_id=effect.order_id,
            )
        )
        return ref

    def _escalate(self, effect: Escalated) -> str:
        self._require_customer(effect.customer_id)
        if effect.order_id is not None:
            self._require_order(effect.order_id)
        ref = f"ES{len(self._state.escalations) + 1:04d}"
        self._state.escalations.append(
            Escalation(
                id=ref,
                customer_id=effect.customer_id,
                order_id=effect.order_id,
                reason=effect.reason,
            )
        )
        return ref

    def _add_note(self, effect: NoteAdded) -> str:
        self._require_customer(effect.customer_id)
        ref = f"NT{len(self._state.notes) + 1:04d}"
        self._state.notes.append(
            Note(id=ref, customer_id=effect.customer_id, order_id=effect.order_id, text=effect.text)
        )
        return ref
