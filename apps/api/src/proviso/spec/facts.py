"""What a policy rule may know about the world: the state *before* the request.

Rules judge actions against the world as the request found it, so "this order has never been
refunded" means before this request, and a refund issued earlier in the same request cannot
make a second one look legitimate.

Every fact is total: a missing order still has an owner (nobody), a status ("missing") and a
day count (never delivered), so rules never have to special-case absence and the solver
backend can model each fact as a plain function.
"""

from __future__ import annotations

from typing import Any, Protocol

from proviso.world.models import WorldState

NOBODY = ""
MISSING = "missing"
NEVER_DELIVERED = 10**9
"""Day count used for orders without a delivery date: outside every refund window."""


class Facts(Protocol):
    def owner(self, order_id: Any) -> Any: ...
    def status(self, order_id: Any) -> Any: ...
    def total_cents(self, order_id: Any) -> Any: ...
    def refunded_cents(self, order_id: Any) -> Any: ...
    def days_since_delivery(self, order_id: Any) -> Any: ...
    def tier(self, customer_id: Any) -> Any: ...


class SnapshotFacts:
    """Facts from a frozen copy of the world, taken when the request started."""

    def __init__(self, state: WorldState) -> None:
        self._state = state.model_copy(deep=True)

    def owner(self, order_id: Any) -> str:
        order = self._state.orders.get(order_id)
        return order.customer_id if order else NOBODY

    def status(self, order_id: Any) -> str:
        order = self._state.orders.get(order_id)
        return order.status if order else MISSING

    def total_cents(self, order_id: Any) -> int:
        order = self._state.orders.get(order_id)
        return order.total_cents if order else 0

    def refunded_cents(self, order_id: Any) -> int:
        order = self._state.orders.get(order_id)
        return order.refunded_cents if order else 0

    def days_since_delivery(self, order_id: Any) -> int:
        order = self._state.orders.get(order_id)
        if order is None or order.delivered_on is None:
            return NEVER_DELIVERED
        return (self._state.today - order.delivered_on).days

    def tier(self, customer_id: Any) -> str:
        customer = self._state.customers.get(customer_id)
        return customer.tier if customer else MISSING

    def describe_order(self, order_id: Any) -> dict[str, Any]:
        """The facts about one order, for violation reports and the UI."""
        days = self.days_since_delivery(order_id)
        return {
            "order_id": order_id,
            "owner": self.owner(order_id) or None,
            "status": self.status(order_id),
            "total_cents": self.total_cents(order_id),
            "refunded_cents": self.refunded_cents(order_id),
            "days_since_delivery": None if days == NEVER_DELIVERED else days,
        }
