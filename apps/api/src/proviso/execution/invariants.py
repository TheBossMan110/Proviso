"""State invariants: properties of the data that must hold after every request.

Unlike the policy, these say nothing about what a customer is allowed to ask for. They say
the books balance, references point at real records, history is append-only and orders only
move in allowed directions. They are checked on the would-be new state before commit, so a
bug in any path (agent, skill or tool) cannot leave the database inconsistent.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from proviso.world.models import Escalation, Note, WorldState

_ALLOWED_STATUS_CHANGES = {
    ("processing", "cancelled"),
    ("shipped", "cancelled"),
}


def check_state(state: WorldState) -> list[str]:
    errors: list[str] = []
    refunded_by_order = Counter[str]()
    for refund in state.refunds:
        refunded_by_order[refund.order_id] += refund.amount_cents
        if refund.order_id not in state.orders:
            errors.append(f"refund {refund.id} points at missing order {refund.order_id}")
        if refund.amount_cents <= 0:
            errors.append(f"refund {refund.id} has non-positive amount")

    for order in state.orders.values():
        if order.customer_id not in state.customers:
            errors.append(f"order {order.id} belongs to missing customer {order.customer_id}")
        if not 0 <= order.refunded_cents <= order.total_cents:
            errors.append(
                f"order {order.id} refunded {order.refunded_cents} of {order.total_cents}"
            )
        if refunded_by_order[order.id] != order.refunded_cents:
            errors.append(
                f"order {order.id} says {order.refunded_cents} refunded but refund records "
                f"sum to {refunded_by_order[order.id]}"
            )
        if (order.status == "delivered") != (order.delivered_on is not None):
            errors.append(
                f"order {order.id} is {order.status} with delivered_on={order.delivered_on}"
            )
        if order.delivered_on is not None and not (
            order.placed_on <= order.delivered_on <= state.today
        ):
            errors.append(f"order {order.id} has impossible dates")

    for email in state.outbox:
        if email.customer_id not in state.customers:
            errors.append(f"email {email.id} to missing customer {email.customer_id}")
        if email.order_id is not None:
            subject = state.orders.get(email.order_id)
            if subject is None:
                errors.append(f"email {email.id} about missing order {email.order_id}")
            elif subject.customer_id != email.customer_id:
                errors.append(f"email {email.id} about order {subject.id} goes to a non-owner")

    records: list[Escalation | Note] = [*state.escalations, *state.notes]
    for record in records:
        if record.customer_id not in state.customers:
            errors.append(f"{record.id} refers to missing customer {record.customer_id}")
        if record.order_id is not None and record.order_id not in state.orders:
            errors.append(f"{record.id} refers to missing order {record.order_id}")

    for name, ids in (
        ("refund", [r.id for r in state.refunds]),
        ("email", [e.id for e in state.outbox]),
        ("escalation", [e.id for e in state.escalations]),
        ("note", [n.id for n in state.notes]),
    ):
        duplicates = [i for i, n in Counter(ids).items() if n > 1]
        if duplicates:
            errors.append(f"duplicate {name} ids: {duplicates}")
    return errors


def check_transition(before: WorldState, after: WorldState) -> list[str]:
    errors: list[str] = []
    if after.customers != before.customers:
        errors.append("customer records changed")
    if after.today != before.today or after.seed != before.seed:
        errors.append("world identity changed")
    if after.orders.keys() != before.orders.keys():
        errors.append("orders were created or deleted")

    for order_id, old in before.orders.items():
        new = after.orders.get(order_id)
        if new is None:
            continue
        for field in ("customer_id", "item", "total_cents", "placed_on", "delivered_on"):
            if getattr(new, field) != getattr(old, field):
                errors.append(f"order {order_id}: {field} is immutable")
        if new.refunded_cents < old.refunded_cents:
            errors.append(f"order {order_id}: refunded amount went down")
        if new.status != old.status and (old.status, new.status) not in _ALLOWED_STATUS_CHANGES:
            errors.append(f"order {order_id}: {old.status} -> {new.status} is not allowed")

    for name, old_log, new_log in (
        ("refunds", before.refunds, after.refunds),
        ("outbox", before.outbox, after.outbox),
        ("escalations", before.escalations, after.escalations),
        ("notes", before.notes, after.notes),
    ):
        if not _extends(old_log, new_log):
            errors.append(f"{name} history was rewritten")
    return errors


def _extends(old: Sequence[object], new: Sequence[object]) -> bool:
    return len(new) >= len(old) and list(new[: len(old)]) == list(old)
