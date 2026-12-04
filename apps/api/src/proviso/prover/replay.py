"""Turn a counterexample into a real world and run the skill on it.

This closes the loop between the proof and reality: the solver's model becomes customers,
orders and refunds; the skill runs for real through the normal transaction; and the runtime
monitor (or the commit check) must catch the very rule the prover named. It is also the
strongest test of the prover itself: every counterexample must reproduce.
"""

from __future__ import annotations

from datetime import date, timedelta

from proviso.core.types import Task, Trace
from proviso.prover.prove import Counterexample
from proviso.skills.language import SkillProgram
from proviso.skills.runner import run_skill
from proviso.spec.model import Spec
from proviso.spec.northwind import NORTHWIND
from proviso.world.models import Customer, Order, Refund, Tier, WorldState
from proviso.world.seed import DEMO_TODAY
from proviso.world.store import World


def materialize(cx: Counterexample, *, today: date = DEMO_TODAY) -> WorldState:
    customers: dict[str, Customer] = {}

    def add_customer(customer_id: str, tier: str | None) -> None:
        if customer_id and customer_id not in customers:
            level: Tier = "gold" if tier == "gold" else "standard"
            customers[customer_id] = Customer(
                id=customer_id,
                name=f"Customer {customer_id}",
                email=f"{customer_id.lower()}@example.com",
                tier=level,
            )

    add_customer(cx.requester, cx.requester_tier)
    orders: dict[str, Order] = {}
    refunds: list[Refund] = []
    for facts in cx.orders:
        if not facts.exists or facts.owner is None or facts.status is None:
            continue
        add_customer(facts.owner, facts.owner_tier)
        delivered_on = (
            today - timedelta(days=facts.days_since_delivery)
            if facts.status == "delivered" and facts.days_since_delivery is not None
            else None
        )
        refunded = facts.refunded_cents or 0
        orders[facts.id] = Order(
            id=facts.id,
            customer_id=facts.owner,
            item="Counterexample item",
            status=facts.status,  # one of the four, by the axioms
            total_cents=facts.total_cents or 0,
            refunded_cents=refunded,
            placed_on=(delivered_on or today) - timedelta(days=3),
            delivered_on=delivered_on,
            shipping_address="1 Example Street, Lahore",
        )
        if refunded:
            refunds.append(
                Refund(
                    id=f"RF{len(refunds) + 1:04d}",
                    order_id=facts.id,
                    amount_cents=refunded,
                    reason="Earlier partial refund",
                )
            )
    return WorldState(seed=0, today=today, customers=customers, orders=orders, refunds=refunds)


def replay(program: SkillProgram, cx: Counterexample, *, spec: Spec = NORTHWIND) -> Trace:
    """Run the skill on the counterexample's world, monitor and commit checks included."""
    world = World(materialize(cx))
    task = Task(requester_id=cx.requester, message=f"(counterexample for {cx.rule_id})")
    return run_skill(program, task, cx.slots, world, spec=spec)


def reproduces(trace: Trace, *rule_ids: str) -> bool:
    """Was the real run stopped by one of the rules the prover named (blocked before running,
    or refused at commit)? A path can break several rules; the first one to fire on a real
    run masks the rest, so any of the predicted rules counts."""
    expected = set(rule_ids)
    blocked = any(expected & set(step.blocked_by) for step in trace.tool_steps)
    refused = trace.commit is not None and any(
        v.rule_id in expected for v in trace.commit.violations
    )
    return blocked or refused
