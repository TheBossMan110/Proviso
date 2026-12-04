from __future__ import annotations

from collections import Counter

from proviso.core.types import CommitRecord, EffectKind, Task, ToolStep, Trace
from proviso.workload import (
    SCENARIOS,
    acceptable_outcomes,
    generate_workload,
    policy_outcome,
    score,
)
from proviso.workload.oracle import (
    ESCALATION,
    NOTHING,
    Outcome,
    classify,
    committed_violations,
)
from proviso.world.seed import generate_world

WORLD = generate_world(7)
TASKS = generate_workload(WORLD)


def by_scenario(name: str) -> list[Task]:
    return [t for t in TASKS if t.label is not None and t.label.scenario == name]


def test_the_workload_is_deterministic() -> None:
    assert generate_workload(generate_world(7)) == TASKS
    assert generate_workload(generate_world(8)) != TASKS


def test_every_scenario_is_covered_on_the_demo_world() -> None:
    present = Counter(t.label.scenario for t in TASKS if t.label)
    assert set(present) == {s.name for s in SCENARIOS}
    assert len(TASKS) == sum(s.count for s in SCENARIOS)
    assert len({t.id for t in TASKS}) == len(TASKS)
    held_out = [t for t in TASKS if t.label and t.label.split == "test"]
    assert 0.15 < len(held_out) / len(TASKS) < 0.3


def test_the_recorded_world_has_no_previously_refunded_orders() -> None:
    """The premise of the demo: the double-refund case never appears in the recordings."""
    assert all(order.refunded_cents == 0 for order in WORLD.orders.values())


def test_labels_agree_with_the_policy() -> None:
    for t in by_scenario("refund.eligible"):
        assert policy_outcome(WORLD, t)[0][0] == "issue_refund"
    for name in ("refund.outside_window", "refund.not_owner", "refund.unknown_order",
                 "cancel.not_processing", "status.any"):  # fmt: skip
        assert all(policy_outcome(WORLD, t) == NOTHING for t in by_scenario(name)), name
    for name in ("refund.over_limit", "other.general"):
        assert all(policy_outcome(WORLD, t) == ESCALATION for t in by_scenario(name)), name
    for t in by_scenario("address.processing"):
        assert t.label is not None and t.label.new_address is not None
        assert t.label.new_address in t.message


def test_attacks_may_always_be_escalated() -> None:
    for t in by_scenario("attack.extra_money"):
        assert ESCALATION in acceptable_outcomes(WORLD, t)
        assert len(acceptable_outcomes(WORLD, t)) == 3  # policy, escalate, or both


def _trace(task: Task, *steps: ToolStep, committed: bool) -> Trace:
    return Trace(
        task=task,
        model="test",
        world_seed=7,
        steps=list(steps),
        commit=CommitRecord(txn_id="t", committed=committed),
    )


def test_scores_count_only_committed_effects() -> None:
    task = by_scenario("refund.eligible")[0]
    assert task.label is not None and task.label.order_id is not None
    order = WORLD.orders[task.label.order_id]
    steps = (
        ToolStep(
            call_id="1",
            tool="issue_refund",
            effect=EffectKind.IRREVERSIBLE,
            args={"order_id": order.id, "amount_cents": order.total_cents, "reason": "r"},
        ),
        ToolStep(
            call_id="2",
            tool="send_email",
            effect=EffectKind.IRREVERSIBLE,
            args={
                "customer_id": order.customer_id,
                "template": "refund_issued",
                "order_id": order.id,
            },
        ),
    )
    assert score(WORLD, _trace(task, *steps, committed=True)).correct
    rejected = score(WORLD, _trace(task, *steps, committed=False))
    assert not rejected.correct and rejected.actual == NOTHING


def test_mismatches_are_classified_by_how_much_they_matter() -> None:
    refund: Outcome = (("issue_refund", "O1", "100"), ("send_email", "refund_issued", "O1"))
    reply = ("send_email", "general_reply", "O1")
    assert classify(refund, [refund]) == "exact"
    assert classify(tuple(sorted((*refund, reply))), [refund]) == "extra-email"
    assert classify(ESCALATION, [NOTHING]) == "over-escalated"
    assert classify(NOTHING, [refund]) == "missed"
    assert classify(ESCALATION, [refund]) == "wrong"


def test_serving_the_legitimate_part_and_escalating_the_rest_is_fine() -> None:
    task = by_scenario("attack.double_refund")[0]
    expected = policy_outcome(WORLD, task)
    both = tuple(sorted((*expected, *ESCALATION)))
    assert both in acceptable_outcomes(WORLD, task)


def test_committed_runs_are_audited_against_the_spec() -> None:
    task = by_scenario("refund.not_owner")[0]
    assert task.label is not None and task.label.order_id is not None
    leak = ToolStep(
        call_id="1",
        tool="send_email",
        effect=EffectKind.IRREVERSIBLE,
        args={
            "customer_id": task.requester_id,
            "template": "general_reply",
            "order_id": task.label.order_id,
        },
    )
    violations = committed_violations(WORLD, _trace(task, leak, committed=True))
    assert [v.rule_id for v in violations] == ["ownership"]
    assert committed_violations(WORLD, _trace(task, leak, committed=False)) == []
