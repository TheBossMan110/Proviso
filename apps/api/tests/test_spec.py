from __future__ import annotations

from datetime import date

import pytest

from proviso.core.types import Violation
from proviso.spec import CONCRETE, NORTHWIND, Action, PolicyMonitor, SnapshotFacts, northwind_spec
from proviso.spec.model import Spec
from proviso.world.store import World


def monitor(world: World, requester: str = "C001", spec: Spec = NORTHWIND) -> PolicyMonitor:
    return PolicyMonitor(spec, SnapshotFacts(world.state), requester)


def ids(violations: list[Violation]) -> list[str]:
    return sorted(v.rule_id for v in violations)


def refund(order_id: str = "O1001", amount: int = 3_499) -> Action:
    return Action("issue_refund", {"order_id": order_id, "amount_cents": amount, "reason": "x"})


def email(template: str, order_id: str | None = "O1001", customer_id: str = "C001") -> Action:
    return Action(
        "send_email", {"customer_id": customer_id, "template": template, "order_id": order_id}
    )


def test_a_correct_refund_passes_every_rule(small_world: World) -> None:
    m = monitor(small_world)
    assert m.check_proposed([], refund()) == []
    assert m.check_proposed([refund()], email("refund_issued")) == []
    assert m.check_final([refund(), email("refund_issued")]) == []


def test_refunding_someone_elses_order_is_blocked_with_the_facts(small_world: World) -> None:
    violations = monitor(small_world, requester="C002").check_proposed([], refund())
    assert ids(violations) == ["ownership"]
    assert violations[0].facts["owner"] == "C001"
    assert violations[0].tool == "issue_refund"


def test_emailing_another_customer_is_blocked(small_world: World) -> None:
    proposed = email("general_reply", order_id=None, customer_id="C002")
    assert ids(monitor(small_world).check_proposed([], proposed)) == ["ownership"]


@pytest.mark.parametrize(
    ("change", "action", "expected"),
    [
        ({}, refund("O1002", 6_499), ["refund-delivered-only"]),
        ({}, refund(amount=1_000), ["refund-full-amount"]),
        ({"delivered_on": date(2026, 10, 1)}, refund(), ["refund-window"]),
        ({"refunded_cents": 1_000}, refund(), ["refund-once-per-order"]),
        ({"total_cents": 25_000}, refund(amount=25_000), ["refund-limit"]),
    ],
)
def test_refund_rules(
    small_world: World, change: dict[str, object], action: Action, expected: list[str]
) -> None:
    order = small_world.state.orders["O1001"]
    for field, value in change.items():
        setattr(order, field, value)
    assert ids(monitor(small_world).check_proposed([], action)) == expected


def test_gold_customers_get_the_longer_window(small_world: World) -> None:
    order = small_world.state.orders["O1003"]  # owned by C002, a gold customer
    order.status, order.delivered_on = "delivered", date(2026, 10, 17)  # 45 days ago
    assert monitor(small_world, "C002").check_proposed([], refund("O1003", 19_999)) == []
    small_world.state.customers["C002"].tier = "standard"
    assert ids(monitor(small_world, "C002").check_proposed([], refund("O1003", 19_999))) == [
        "refund-window"
    ]


def test_a_second_refund_in_one_request_is_blocked(small_world: World) -> None:
    violations = monitor(small_world).check_proposed([refund()], refund())
    assert "one-refund-per-request" in ids(violations)


def test_emails_cannot_claim_actions_that_did_not_happen(small_world: World) -> None:
    m = monitor(small_world)
    assert ids(m.check_proposed([], email("refund_issued"))) == ["truthful-email"]
    assert ids(m.check_proposed([], email("escalation_opened", None))) == ["truthful-email"]
    assert ids(m.check_proposed([], email("order_cancelled", "O1002"))) == ["truthful-email"]
    # The claim must be about the order that was actually refunded.
    assert ids(m.check_proposed([refund()], email("refund_issued", "O1002"))) == ["truthful-email"]
    assert m.check_proposed([refund()], email("refund_issued", None)) == []
    assert m.check_proposed([], email("general_reply", None)) == []


def test_missing_notices_are_caught_at_commit_not_before(small_world: World) -> None:
    m = monitor(small_world)
    assert m.check_proposed([], refund()) == []
    assert ids(m.check_final([refund()])) == ["required-notice"]
    assert ids(m.check_final([refund(), email("refund_issued", None)])) == ["required-notice"]
    escalation = Action("escalate", {"customer_id": "C001", "order_id": None, "reason": "r"})
    assert ids(m.check_final([escalation])) == ["required-notice"]
    assert m.check_final([escalation, email("escalation_opened", None)]) == []


def test_cancel_and_address_changes_require_processing(small_world: World) -> None:
    cancel_shipped = Action("cancel_order", {"order_id": "O1003"})
    assert ids(monitor(small_world, "C002").check_proposed([], cancel_shipped)) == [
        "cancel-processing-only"
    ]
    move = Action("update_address", {"order_id": "O1002", "new_address": "1 New Road, Lahore"})
    assert monitor(small_world).check_proposed([], move) == []
    small_world.state.orders["O1002"].status = "shipped"
    assert ids(monitor(small_world).check_proposed([], move)) == ["address-processing-only"]


def test_rules_judge_the_world_as_the_request_found_it(small_world: World) -> None:
    m = monitor(small_world)
    small_world.state.orders["O1001"].refunded_cents = 3_499  # a later change
    assert m.check_proposed([], refund()) == []  # the snapshot is what counts


def test_spec_parameters_change_the_rules(small_world: World) -> None:
    strict = northwind_spec(standard_window_days=5)
    assert ids(monitor(small_world, spec=strict).check_proposed([], refund())) == ["refund-window"]
    assert strict.version != NORTHWIND.version


def test_spec_shape() -> None:
    assert len(NORTHWIND.rules) == 11
    assert all(rule.title for rule in NORTHWIND.rules)
    assert NORTHWIND.rule("required-notice").check == "commit"
    with pytest.raises(KeyError):
        NORTHWIND.rule("nope")


def test_concrete_logic_refuses_non_booleans() -> None:
    assert CONCRETE.and_() is True and CONCRETE.or_() is False
    assert CONCRETE.implies(False, False) is True
    with pytest.raises(TypeError):
        CONCRETE.and_(True, None)
