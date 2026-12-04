"""Prove that a skill can never propose an action the policy forbids, on any path.

For every path that ends in a reply (aborted paths commit nothing), and for every rule that
applies to every action on that path, ask Z3 whether

    database invariants  AND  the path's branch conditions  AND  NOT rule

is satisfiable. UNSAT for all of them is a proof over every requester, every router output and
every state of the database. SAT comes with a model: a concrete counterexample, which is
rendered with readable ids and realistic numbers, and can be replayed on a real world.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import z3
from pydantic import BaseModel, Field

from proviso.prover.explore import Exploration, Path, explore
from proviso.prover.symbolic import ProverUnsupported, SymbolicFacts, as_bool
from proviso.prover.z3logic import Z3
from proviso.skills.language import SkillProgram
from proviso.spec.facts import MISSING, NEVER_DELIVERED, NOBODY
from proviso.spec.model import Context, Spec
from proviso.spec.northwind import NORTHWIND
from proviso.world.tools import REGISTRY, ToolSpec

RuleStatus = Literal["proved", "refuted", "not-triggered", "unknown"]


class OrderFacts(BaseModel):
    id: str
    exists: bool
    owner: str | None = None
    owner_tier: str | None = None
    status: str | None = None
    total_cents: int | None = None
    refunded_cents: int | None = None
    days_since_delivery: int | None = None

    def describe(self) -> str:
        if not self.exists:
            return f"Order {self.id} does not exist."
        parts = [f"Order {self.id} belongs to {self.owner}", f"status {self.status}"]
        parts.append(f"total ${(self.total_cents or 0) / 100:,.2f}")
        if self.refunded_cents:
            parts.append(f"already refunded ${self.refunded_cents / 100:,.2f}")
        if self.days_since_delivery is not None:
            parts.append(f"delivered {self.days_since_delivery} days ago")
        return ", ".join(parts) + "."


class Counterexample(BaseModel):
    rule_id: str
    rule_title: str
    path: int
    action_index: int
    tool: str
    args: dict[str, Any]
    requester: str
    requester_tier: str
    slots: dict[str, str | None]
    orders: list[OrderFacts] = Field(default_factory=list)

    def describe(self) -> str:
        slots = ", ".join(f"{k}={v!r}" for k, v in self.slots.items()) or "no slots"
        lines = [
            f"Requester {self.requester} ({self.requester_tier} tier); router output: {slots}.",
            *[o.describe() for o in self.orders],
            f"The skill then calls {self.tool}({_render_args(self.args)}), which breaks the "
            f"rule '{self.rule_title}' [{self.rule_id}].",
        ]
        return "\n".join(lines)


class ProofResult(BaseModel):
    skill: str
    spec: str
    verdict: Literal["proved", "refuted", "unknown"]
    reason: str | None = None
    paths: int = 0
    reply_paths: int = 0
    abort_reasons: list[str] = Field(default_factory=list)
    obligations: int = 0
    rules: dict[str, RuleStatus] = Field(default_factory=dict)
    counterexamples: list[Counterexample] = Field(default_factory=list)
    seconds: float = 0.0
    solver: str = Field(default_factory=lambda: f"z3 {z3.get_version_string()}")


def prove(
    program: SkillProgram,
    spec: Spec = NORTHWIND,
    *,
    registry: dict[str, ToolSpec] | None = None,
    timeout_ms: int = 10_000,
) -> ProofResult:
    started = time.perf_counter()
    result = ProofResult(skill=program.name, spec=f"{spec.name}@{spec.version}", verdict="proved")
    result.rules = {rule.id: "not-triggered" for rule in spec.rules}
    try:
        exploration = explore(program, registry=registry or dict(REGISTRY))
    except ProverUnsupported as exc:
        result.verdict, result.reason = "unknown", f"unsupported: {exc}"
        result.seconds = time.perf_counter() - started
        return result

    world = exploration.world
    facts = SymbolicFacts(world)
    result.paths = len(exploration.paths)
    result.abort_reasons = sorted({p.abort_reason for p in exploration.paths if p.abort_reason})
    solver = z3.Solver()
    solver.set("timeout", timeout_ms)
    refuted: set[str] = set()

    for path in exploration.paths:
        if path.outcome != "reply":
            continue
        result.reply_paths += 1
        ctx = Context(Z3, facts, world.requester, path.actions)
        for rule, index, condition in spec.obligations(ctx):
            result.obligations += 1
            solver.push()
            solver.add(*world.axioms, *path.conditions, z3.Not(as_bool(condition)))
            outcome = solver.check()
            if outcome == z3.sat:
                result.rules[rule.id] = "refuted"
                if rule.id not in refuted:  # one counterexample per rule keeps reports readable
                    refuted.add(rule.id)
                    preferred = _realistic_model(solver, exploration)
                    result.counterexamples.append(
                        _counterexample(preferred, exploration, path, rule.id, rule.title, index)
                    )
            elif outcome == z3.unknown:
                result.rules[rule.id] = "unknown"
                result.verdict, result.reason = "unknown", f"solver gave up on {rule.id}"
            elif result.rules[rule.id] == "not-triggered":
                result.rules[rule.id] = "proved"
            solver.pop()

    if result.counterexamples:
        result.verdict = "refuted"
    result.seconds = time.perf_counter() - started
    return result


def _realistic_model(solver: Any, exploration: Exploration) -> Any:
    """Prefer believable numbers (prices like $49.99, a few days since delivery), one
    preference at a time, keeping each that is still consistent with the counterexample."""
    w = exploration.world
    preferences = [w.tier_of(w.requester) == "standard"]
    for o in w.order_terms:
        exists, total, refunded = w.order_exists(o), w.total_of(o), w.refunded_of(o)
        days = w.days_of(o)
        preferences += [
            z3.Implies(exists, z3.And(total >= 1_000, total <= 50_000)),
            z3.Implies(exists, total % 100 == 99),
            z3.Implies(exists, refunded == 0),
            z3.Implies(exists, z3.And(refunded < total, z3.Or(refunded == 0, refunded >= 500))),
            z3.Implies(exists, refunded % 50 == 0),
            z3.Implies(exists, z3.Or(days == NEVER_DELIVERED, z3.And(days >= 2, days <= 90))),
        ]
    kept = 0
    for preference in preferences:
        solver.push()
        solver.add(preference)
        if solver.check() == z3.sat:
            kept += 1
        else:
            solver.pop()
    solver.check()
    model = solver.model()
    for _ in range(kept):
        solver.pop()
    return model


class _Names:
    """Readable, consistent ids for the strings the solver picked."""

    def __init__(self) -> None:
        self.customers: dict[str, str] = {}
        self.orders: dict[str, str] = {}

    def customer(self, raw: str) -> str:
        if raw == NOBODY:
            return NOBODY
        return self.customers.setdefault(raw, f"C{len(self.customers) + 1:03d}")

    def order(self, raw: str) -> str:
        return self.orders.setdefault(raw, f"O{len(self.orders) + 1001}")


def _counterexample(
    model: Any, exploration: Exploration, path: Path, rule_id: str, title: str, index: int
) -> Counterexample:
    w = exploration.world

    def ev(term: Any) -> Any:
        return model.eval(term, model_completion=True)

    def text(term: Any) -> str:
        return str(ev(term).as_string())

    names = _Names()
    requester = names.customer(text(w.requester))

    slots: dict[str, str | None] = {}
    for name, slot in exploration.slots.items():
        if z3.is_true(ev(slot.is_none)):
            slots[name] = None
        else:
            raw = text(slot.value)
            slots[name] = names.order(raw) if name == "order_id" else raw

    orders: dict[str, OrderFacts] = {}
    for term in w.order_terms:
        raw = text(term)
        oid = names.order(raw)
        if oid in orders:
            continue
        exists = z3.is_true(ev(w.order_exists(term)))
        if not exists:
            orders[oid] = OrderFacts(id=oid, exists=False)
            continue
        status = text(w.status_of(term))
        days = ev(w.days_of(term)).as_long()
        owner_raw = text(w.owner_of(term))
        orders[oid] = OrderFacts(
            id=oid,
            exists=True,
            owner=names.customer(owner_raw),
            owner_tier=text(w.tier_of(w.owner_of(term))),
            status=status,
            total_cents=ev(w.total_of(term)).as_long(),
            refunded_cents=ev(w.refunded_of(term)).as_long(),
            days_since_delivery=None if days == NEVER_DELIVERED else days,
        )

    action = path.actions[index]
    args: dict[str, Any] = {}
    for key, value in action.args.items():
        if value is None or isinstance(value, bool | int | str):
            args[key] = value
        else:
            concrete = ev(value)
            if z3.is_int_value(concrete):
                args[key] = concrete.as_long()
            elif key == "order_id":
                args[key] = names.order(concrete.as_string())
            elif key == "customer_id":
                args[key] = names.customer(concrete.as_string())
            else:
                args[key] = concrete.as_string() or "..."
    tier = text(w.tier_of(w.requester))
    return Counterexample(
        rule_id=rule_id,
        rule_title=title,
        path=path.index,
        action_index=index,
        tool=action.tool,
        args=args,
        requester=requester,
        requester_tier=tier if tier != MISSING else "standard",
        slots=slots,
        orders=list(orders.values()),
    )


def _render_args(args: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in args.items() if v is not None)
