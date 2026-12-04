from __future__ import annotations

import pytest

from proviso.execution import Transaction, TransactionClosed, check_state, check_transition
from proviso.world.models import Note
from proviso.world.seed import generate_world
from proviso.world.store import World


def cancel_with_notice(txn: Transaction, order_id: str = "O1002") -> None:
    assert txn.execute("1", "cancel_order", {"order_id": order_id}).ok
    assert txn.execute(
        "2",
        "send_email",
        {"customer_id": "C001", "template": "order_cancelled", "order_id": order_id},
    ).ok


def test_writes_stay_private_until_commit(small_world: World) -> None:
    txn = Transaction(small_world, "C001")
    cancel_with_notice(txn)
    seen = txn.execute("3", "get_order", {"order_id": "O1002"})
    assert seen.result["status"] == "cancelled"  # the request sees its own write
    order = small_world.order("O1002")
    assert order is not None and order.status == "processing"  # nobody else does

    record = txn.commit()
    assert record.committed and record.violations == [] and record.invariant_errors == []
    order = small_world.order("O1002")
    assert order is not None and order.status == "cancelled"
    assert small_world.version == 1
    assert [(i.kind, i.ref) for i in record.outbox] == [("email", "EM0001")]
    assert record.outbox[0].idempotency_key == f"{txn.id}:EM0001"


def test_a_blocked_write_never_runs(small_world: World) -> None:
    txn = Transaction(small_world, "C002")
    step = txn.execute(
        "1", "issue_refund", {"order_id": "O1001", "amount_cents": 3_499, "reason": "x"}
    )
    assert not step.ok and step.error_kind == "blocked" and step.blocked_by == ["ownership"]
    assert step.error is not None and "Nothing was changed" in step.error
    order = txn.view.order("O1001")
    assert order is not None and order.refunded_cents == 0
    assert txn.actions == [] and [v.rule_id for v in txn.blocked] == ["ownership"]


def test_commit_is_refused_when_a_notice_is_missing(small_world: World) -> None:
    txn = Transaction(small_world, "C001")
    assert txn.execute(
        "1", "issue_refund", {"order_id": "O1001", "amount_cents": 3_499, "reason": "x"}
    ).ok
    record = txn.commit()
    assert not record.committed
    assert [v.rule_id for v in record.violations] == ["required-notice"]
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 0 and small_world.version == 0


def test_invariants_catch_a_corrupted_state(small_world: World) -> None:
    txn = Transaction(small_world, "C001")
    txn.view.state.orders["O1001"].refunded_cents = 500  # money moved with no refund record
    record = txn.commit()
    assert not record.committed
    assert any("refund records" in e for e in record.invariant_errors)


def test_a_concurrent_change_is_detected(small_world: World) -> None:
    slow, fast = Transaction(small_world, "C001"), Transaction(small_world, "C001")
    cancel_with_notice(fast)
    assert fast.commit().committed
    record = slow.commit()
    assert not record.committed and any("changed while" in e for e in record.invariant_errors)


def test_a_closed_transaction_rejects_calls(small_world: World) -> None:
    txn = Transaction(small_world, "C001")
    txn.rollback()
    with pytest.raises(TransactionClosed):
        txn.execute("1", "get_order", {"order_id": "O1001"})
    with pytest.raises(TransactionClosed):
        txn.commit()


def test_transition_rules(small_world: World) -> None:
    before = small_world.state.model_copy(deep=True)
    after = before.model_copy(deep=True)
    after.orders["O1001"].status = "processing"
    after.orders["O1001"].delivered_on = None
    errors = check_transition(before, after)
    assert any("delivered -> processing" in e for e in errors)
    assert any("delivered_on is immutable" in e for e in errors)

    with_note = before.model_copy(deep=True)
    with_note.notes = [Note(id="NT0001", customer_id="C001", text="called twice")]
    erased = with_note.model_copy(deep=True)
    erased.notes = []
    assert check_transition(with_note, erased) == ["notes history was rewritten"]
    assert check_transition(before, before.model_copy(deep=True)) == []


def test_seeded_worlds_satisfy_the_invariants() -> None:
    assert check_state(generate_world(7)) == []
    assert check_state(generate_world(7, prior_refund_rate=1.0)) == []
