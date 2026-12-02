from __future__ import annotations

import pytest

from proviso.core.errors import IntegrityError
from proviso.world.effects import EmailQueued, OrderCancelled, RefundIssued
from proviso.world.seed import generate_world
from proviso.world.store import World


def test_generate_world_is_deterministic() -> None:
    assert generate_world(7).model_dump_json() == generate_world(7).model_dump_json()
    assert generate_world(7).model_dump_json() != generate_world(8).model_dump_json()


def test_generated_dates_are_consistent() -> None:
    state = generate_world(7, n_customers=60)
    for order in state.orders.values():
        assert order.placed_on <= state.today
        if order.status == "delivered":
            assert order.delivered_on is not None
            assert order.placed_on <= order.delivered_on <= state.today
        else:
            assert order.delivered_on is None
        assert order.refunded_cents == 0
    statuses = {order.status for order in state.orders.values()}
    assert statuses == {"processing", "shipped", "delivered", "cancelled"}


def test_prior_refunds_leave_the_rest_of_the_world_unchanged() -> None:
    base = generate_world(7, n_customers=40)
    refunded = generate_world(7, n_customers=40, prior_refund_rate=1.0)
    assert refunded.customers == base.customers
    reset = {k: o.model_copy(update={"refunded_cents": 0}) for k, o in refunded.orders.items()}
    assert reset == base.orders
    assert any(order.refunded_cents > 0 for order in refunded.orders.values())


def test_refund_updates_the_order_and_the_journal(small_world: World) -> None:
    ref = small_world.apply(RefundIssued(order_id="O1001", amount_cents=3_499, reason="damaged"))
    assert ref == "RF0001"
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 3_499
    assert len(small_world.journal) == 1


def test_rejected_refund_changes_nothing(small_world: World) -> None:
    small_world.apply(RefundIssued(order_id="O1001", amount_cents=3_000, reason="partial"))
    with pytest.raises(IntegrityError, match="exceeds refundable"):
        small_world.apply(RefundIssued(order_id="O1001", amount_cents=500, reason="again"))
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 3_000
    assert len(small_world.journal) == 1
    assert len(small_world.state.refunds) == 1


def test_delivered_orders_cannot_be_cancelled(small_world: World) -> None:
    with pytest.raises(IntegrityError, match="cannot be cancelled"):
        small_world.apply(OrderCancelled(order_id="O1001"))


def test_email_requires_a_real_customer(small_world: World) -> None:
    with pytest.raises(IntegrityError, match="does not exist"):
        small_world.apply(EmailQueued(customer_id="C999", template="general_reply"))


def test_fork_is_isolated(small_world: World) -> None:
    fork = small_world.fork()
    fork.apply(OrderCancelled(order_id="O1002"))
    original, forked = small_world.order("O1002"), fork.order("O1002")
    assert original is not None and original.status == "processing"
    assert forked is not None and forked.status == "cancelled"
    assert small_world.journal == []
