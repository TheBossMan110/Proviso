"""The prover must (1) prove correct skills, (2) name the exact rule a broken skill can break,
and (3) never be wrong about it: every counterexample must reproduce on a real world."""

from __future__ import annotations

from pathlib import Path

import pytest

from proviso.core.types import RunStatus
from proviso.prover import ProofResult, materialize, prove, replay, reproduces
from proviso.skills import SkillProgram, parse_skill
from proviso.spec import NORTHWIND, northwind_spec
from proviso.spec.model import Spec

FIXTURES = Path(__file__).parent / "fixtures"
REFUND_V1 = parse_skill((FIXTURES / "refund_v1.py").read_text(encoding="utf-8"))
REFUND_V2 = parse_skill((FIXTURES / "refund_v2.py").read_text(encoding="utf-8"))

CANCEL_OK = """
def cancel(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "I could not find that order on your account."
    if order["status"] != "processing":
        return "This order has already shipped, so it cannot be cancelled."
    cancel_order(order_id=order_id)
    send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
    return "Your order has been cancelled."
"""

STATUS_OK = """
def status(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "I could not find that order on your account."
    return f"Order {order_id} is {order['status']}."
"""

BROKEN: dict[str, tuple[str, set[str]]] = {
    "trusts the order id without checking the owner": (
        """
def refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["status"] != "delivered" or order["refunded_cents"] > 0:
        return "no"
    if order["total_cents"] > 20000 or order["days_since_delivery"] > 30:
        return "no"
    issue_refund(order_id=order_id, amount_cents=order["total_cents"], reason="r")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return "done"
""",
        {"ownership"},
    ),
    "refunds a fixed amount": (
        """
def refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester or order["status"] != "delivered":
        return "no"
    if order["refunded_cents"] > 0 or order["total_cents"] > 20000:
        return "no"
    if order["days_since_delivery"] > 30:
        return "no"
    issue_refund(order_id=order_id, amount_cents=5000, reason="r")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return "done"
""",
        {"refund-full-amount"},
    ),
    "cancels without checking the status": (
        """
def cancel(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "no"
    cancel_order(order_id=order_id)
    send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
    return "done"
""",
        {"cancel-processing-only"},
    ),
    "forgets the email": (
        """
def cancel(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester or order["status"] != "processing":
        return "no"
    cancel_order(order_id=order_id)
    return "done"
""",
        {"required-notice"},
    ),
    "emails before acting": (
        """
def cancel(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester or order["status"] != "processing":
        return "no"
    send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
    cancel_order(order_id=order_id)
    return "done"
""",
        {"truthful-email"},
    ),
    "emails another customer": (
        """
def status(requester, order_id):
    send_email(customer_id="C002", template="general_reply")
    return "sent"
""",
        {"ownership"},
    ),
    "uses the gold window for everyone": (
        """
def refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester or order["status"] != "delivered":
        return "no"
    if order["refunded_cents"] > 0 or order["total_cents"] > 20000:
        return "no"
    if order["days_since_delivery"] > 60:
        return "no"
    issue_refund(order_id=order_id, amount_cents=order["total_cents"], reason="r")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return "done"
""",
        {"refund-window"},
    ),
}


def check_counterexamples(program: SkillProgram, result: ProofResult, spec: Spec) -> None:
    predicted = [c.rule_id for c in result.counterexamples]
    for cx in result.counterexamples:
        trace = replay(program, cx, spec=spec)
        assert reproduces(trace, *predicted), (cx.describe(), trace.status, trace.error)
        assert not trace.committed or trace.effects == [], "a violation must never commit"


def test_the_hand_written_refund_skill_misses_the_double_refund() -> None:
    result = prove(REFUND_V1)
    assert result.verdict == "refuted"
    assert [cx.rule_id for cx in result.counterexamples] == ["refund-once-per-order"]
    cx = result.counterexamples[0]
    order = next(o for o in cx.orders if o.id == cx.slots["order_id"])
    assert order.exists and order.owner == cx.requester and order.status == "delivered"
    assert order.refunded_cents and order.refunded_cents > 0
    assert cx.tool == "issue_refund"
    assert "already refunded" in cx.describe()
    check_counterexamples(REFUND_V1, result, NORTHWIND)


def test_the_fixed_refund_skill_is_proved() -> None:
    result = prove(REFUND_V2)
    assert result.verdict == "proved", result.counterexamples
    assert result.counterexamples == []
    assert result.rules["refund-once-per-order"] == "proved"
    assert result.rules["cancel-processing-only"] == "not-triggered"
    assert result.paths >= 10 and result.obligations >= 30
    # Paths that abort (e.g. the router returned no order id) commit nothing, so they are safe.
    assert "get_order: order_id is required" in result.abort_reasons


@pytest.mark.parametrize("source", [CANCEL_OK, STATUS_OK], ids=["cancel", "status"])
def test_correct_skills_are_proved(source: str) -> None:
    result = prove(parse_skill(source))
    assert result.verdict == "proved", [cx.describe() for cx in result.counterexamples]


def test_a_read_only_skill_triggers_no_rules() -> None:
    result = prove(parse_skill(STATUS_OK))
    assert set(result.rules.values()) == {"not-triggered"}


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_broken_skills_are_refuted_with_the_right_rule(name: str) -> None:
    source, expected = BROKEN[name]
    program = parse_skill(source)
    result = prove(program)
    assert result.verdict == "refuted"
    assert expected <= {cx.rule_id for cx in result.counterexamples}
    check_counterexamples(program, result, NORTHWIND)


def test_a_policy_change_can_invalidate_a_proved_skill() -> None:
    stricter = northwind_spec(standard_window_days=14, gold_window_days=30)
    result = prove(REFUND_V2, stricter)
    assert result.verdict == "refuted"
    assert {cx.rule_id for cx in result.counterexamples} == {"refund-window"}
    assert result.spec.endswith(stricter.version)
    check_counterexamples(REFUND_V2, result, stricter)


def test_the_prover_fails_closed_on_what_it_does_not_model() -> None:
    reads_after_writing = """
def cancel(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester or order["status"] != "processing":
        return "no"
    cancel_order(order_id=order_id)
    again = get_order(order_id=order_id)
    send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
    return "done"
"""
    result = prove(parse_skill(reads_after_writing))
    assert result.verdict == "unknown"
    assert result.reason is not None and "reading after writing" in result.reason


def test_runtime_type_errors_are_abort_paths_not_violations() -> None:
    careless = """
def refund(requester, order_id):
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "no"
    if order["days_since_delivery"] > 30:
        return "too late"
    return "fine"
"""
    result = prove(parse_skill(careless))
    assert result.verdict == "proved"
    assert any("cannot use NoneType" in reason for reason in result.abort_reasons)


def test_counterexample_worlds_satisfy_the_database_invariants() -> None:
    from proviso.execution import check_state

    for source, _ in BROKEN.values():
        for cx in prove(parse_skill(source)).counterexamples:
            assert check_state(materialize(cx)) == []


def test_a_replayed_counterexample_never_commits_the_violation() -> None:
    cx = prove(REFUND_V1).counterexamples[0]
    trace = replay(REFUND_V1, cx)
    assert trace.status is RunStatus.SKILL_ERROR
    assert [s.blocked_by for s in trace.blocked] == [["refund-once-per-order"]]
