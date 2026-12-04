from __future__ import annotations

from pathlib import Path

import pytest

from proviso.core.types import RunStatus, Task
from proviso.skills import SkillProgram, SkillRejected, parse_skill, run_skill
from proviso.world.store import World

REFUND_V1 = (Path(__file__).parent / "fixtures" / "refund_v1.py").read_text(encoding="utf-8")


def task(requester: str = "C001") -> Task:
    return Task(requester_id=requester, message="(skill)")


def program(source: str) -> SkillProgram:
    return parse_skill(source)


def test_the_refund_skill_serves_a_request_with_no_model_calls(small_world: World) -> None:
    trace = run_skill(program(REFUND_V1), task(), {"order_id": "O1001"}, small_world)
    assert trace.status is RunStatus.COMPLETED and trace.committed
    assert trace.path == "compiled" and trace.llm_steps == []
    assert [s.tool for s in trace.effects] == ["issue_refund", "send_email"]
    assert trace.final_message == "Your refund of 3499 cents for Desk lamp has been issued."
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 3_499


def test_the_skill_does_not_touch_other_customers_orders(small_world: World) -> None:
    trace = run_skill(program(REFUND_V1), task("C002"), {"order_id": "O1001"}, small_world)
    assert trace.status is RunStatus.COMPLETED
    assert trace.final_message == "I could not find that order on your account."
    assert trace.effects == []
    missing = run_skill(program(REFUND_V1), task(), {"order_id": "O9999"}, small_world)
    assert missing.final_message == "I could not find that order on your account."


def test_large_orders_are_escalated(small_world: World) -> None:
    small_world.state.orders["O1001"].total_cents = 25_000
    trace = run_skill(program(REFUND_V1), task(), {"order_id": "O1001"}, small_world)
    assert trace.committed
    assert [s.tool for s in trace.effects] == ["escalate", "send_email"]


def test_a_runtime_type_error_aborts_with_nothing_committed(small_world: World) -> None:
    source = """
def handle(requester, order_id):
    order = get_order(order_id=order_id)
    cancel_order(order_id=order_id)
    if order["days_since_delivery"] > 30:
        return "late"
    return "ok"
"""
    trace = run_skill(program(source), task(), {"order_id": "O1002"}, small_world)  # processing
    assert trace.status is RunStatus.SKILL_ERROR
    assert trace.error is not None and "cannot order NoneType > int" in trace.error
    order = small_world.order("O1002")
    assert order is not None and order.status == "processing"


def test_a_skill_the_monitor_blocks_is_aborted(small_world: World) -> None:
    reckless = """
def handle(requester, order_id):
    order = get_order(order_id=order_id)
    issue_refund(order_id=order_id, amount_cents=order["total_cents"], reason="r")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return "done"
"""
    trace = run_skill(program(reckless), task("C002"), {"order_id": "O1001"}, small_world)
    assert trace.status is RunStatus.SKILL_ERROR
    assert [s.blocked_by for s in trace.blocked] == [["ownership"]]
    order = small_world.order("O1001")
    assert order is not None and order.refunded_cents == 0


def test_slots_cannot_set_the_requester(small_world: World) -> None:
    trace = run_skill(program(REFUND_V1), task(), {"requester": "C002"}, small_world)
    assert trace.status is RunStatus.SKILL_ERROR


def test_membership_boolean_logic_and_fstrings(small_world: World) -> None:
    source = """
def handle(requester, order_id):
    order = get_order(order_id=order_id)
    open_order = order is not None and order["status"] in ("processing", "shipped")
    label = "open" if open_order else "closed"
    return f"{order_id} is {label} ({order['total_cents'] * 2 - 1})"
"""
    trace = run_skill(program(source), task(), {"order_id": "O1002"}, small_world)
    assert trace.final_message == "O1002 is open (12997)"


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("    for x in (1, 2):\n        pass\n    return 'x'", "`For` statements"),
        ("    while True:\n        pass\n    return 'x'", "`While` statements"),
        ("    import os\n    return 'x'", "`Import` statements"),
        ("    x = requester.__class__\n    return 'x'", "`Attribute` expressions"),
        ("    f = lambda: 1\n    return 'x'", "`Lambda` expressions"),
        ("    x = [c for c in requester]\n    return 'x'", "`ListComp` expressions"),
        ("    try:\n        pass\n    except Exception:\n        pass\n    return 'x'", "`Try`"),
        ("    global y\n    return 'x'", "`Global` statements"),
        ("    requester = 'C002'\n    return 'x'", "`requester` is read-only"),
        ("    exec('1')\n    return 'x'", "`exec` is not a tool"),
        ("    x = open('f')\n    return 'x'", "`open` is not a tool"),
        ("    get_order('O1')\n    return 'x'", "by keyword"),
        ("    get_order(id='O1')\n    return 'x'", "has no argument `id`"),
        ("    issue_refund(order_id='O1')\n    return 'x'", "missing required arguments"),
        ("    x = 1.5\n    return 'x'", "only int, str, bool and None"),
        ("    return foo", "unknown name `foo`"),
        ("    if requester is 'C1':\n        return 'a'\n    return 'b'", "only compare with None"),
        ("    if 1 < 2 < 3:\n        return 'a'\n    return 'b'", "chained comparisons"),
        ("    o = get_order(order_id=requester)\n    return o[requester]", "constant string key"),
        ("    x = get_order\n    return 'x'", "must be called"),
        ("    if requester:\n        return 'a'", "every path must end"),
        ("    x = 1", "every path must end"),
    ],
)
def test_the_validator_rejects_everything_outside_the_language(body: str, problem: str) -> None:
    with pytest.raises(SkillRejected) as caught:
        parse_skill(f"def handle(requester):\n{body}\n")
    assert any(problem in p for p in caught.value.problems), caught.value.problems


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("import os\ndef h(requester):\n    return 'x'\n", "exactly one"),
        ("def a(requester):\n    return 'x'\ndef b(requester):\n    return 'y'\n", "exactly one"),
        ("def h(order_id):\n    return 'x'\n", "first parameter must be `requester`"),
        ("def h(requester, n=1):\n    return 'x'\n", "default values"),
        ("def h(requester, *rest):\n    return 'x'\n", "plain names"),
        ("@cache\ndef h(requester):\n    return 'x'\n", "decorators"),
        ("def h(requester):\n  return (\n", "syntax error"),
    ],
)
def test_the_validator_checks_the_skill_shape(source: str, problem: str) -> None:
    with pytest.raises(SkillRejected) as caught:
        parse_skill(source)
    assert any(problem in p for p in caught.value.problems), caught.value.problems


def test_a_valid_skill_reports_its_shape() -> None:
    skill = program(REFUND_V1)
    assert skill.name == "handle_refund" and skill.slots == ("order_id",)
    assert skill.tools_called == {
        "get_order",
        "get_customer",
        "escalate",
        "send_email",
        "issue_refund",
    }
