"""The symbolic world and the symbolic domain the interpreter runs in during a proof.

Everything a skill cannot control is an unknown:

- the requester (any authenticated customer),
- every slot the router fills (any string, or null: the router is an LLM and is not trusted),
- every fact about every order and customer the skill reads (owner, status, totals, refunds,
  days since delivery, tier), constrained only by the data invariants the database enforces.

Orders and customers are uninterpreted functions of their id, so reading the same order twice
gives the same answers, and the facts the policy rules use are the very same functions.

Writes are assumed to succeed. The proof is about what a skill *proposes*: if a write could be
refused at runtime (by the monitor or by an integrity check), the request would merely fall
back, but a proved skill never needs that safety net.
"""

from __future__ import annotations

import itertools
import types
import typing
from dataclasses import dataclass
from typing import Any

import z3
from pydantic.fields import FieldInfo

from proviso.core.types import EffectKind
from proviso.skills.interpreter import SkillAborted, SkillRuntimeError
from proviso.spec.facts import MISSING, NEVER_DELIVERED, NOBODY
from proviso.spec.model import Action
from proviso.world.tools import ToolSpec

ORDER_STATUSES = ("processing", "shipped", "delivered", "cancelled")
TIERS = ("standard", "gold")
MAX_DAYS = 3_650
"""Deliveries are assumed to be within the last ten years (keeps counterexamples printable)."""


class ProverUnsupported(Exception):
    """The skill does something the prover does not model. The proof fails closed."""


@dataclass(frozen=True)
class Opt:
    """A value that may be None: a slot, or ``days_since_delivery``."""

    is_none: Any
    value: Any


@dataclass(frozen=True)
class Record:
    """A tool result that may be None (for example, an order that does not exist)."""

    is_none: Any
    fields: dict[str, Any]


@dataclass(frozen=True)
class Text:
    """A reply built with an f-string. Its content never matters to the policy."""


def as_str(value: Any) -> Any:
    return z3.StringVal(value) if isinstance(value, str) else value


def as_bool(value: Any) -> Any:
    return z3.BoolVal(value) if isinstance(value, bool) else value


class SymbolicWorld:
    def __init__(self) -> None:
        S, Z, B = z3.StringSort(), z3.IntSort(), z3.BoolSort()
        self.requester = z3.String("requester")
        self.order_exists = z3.Function("order_exists", S, B)
        self.owner_of = z3.Function("owner", S, S)
        self.status_of = z3.Function("status", S, S)
        self.total_of = z3.Function("total_cents", S, Z)
        self.refunded_of = z3.Function("refunded_cents", S, Z)
        self.days_of = z3.Function("days_since_delivery", S, Z)
        self.item_of = z3.Function("item", S, S)
        self.address_of = z3.Function("shipping_address", S, S)
        self.customer_exists = z3.Function("customer_exists", S, B)
        self.tier_of = z3.Function("tier", S, S)
        self.name_of = z3.Function("customer_name", S, S)
        self.axioms: list[Any] = [
            self.requester != z3.StringVal(NOBODY),
            z3.Not(self.customer_exists(z3.StringVal(NOBODY))),
        ]
        self._orders: dict[str, Any] = {}
        self._customers: dict[str, Any] = {}
        self._fresh = itertools.count(1)
        self.customer(self.requester)
        self.axioms.append(self.customer_exists(self.requester))  # identity comes from auth

    @property
    def order_terms(self) -> list[Any]:
        return list(self._orders.values())

    def fresh_string(self, hint: str) -> Any:
        return z3.String(f"{hint}!{next(self._fresh)}")

    def fresh_int(self, hint: str) -> Any:
        return z3.Int(f"{hint}!{next(self._fresh)}")

    def order(self, order_id: Any) -> Any:
        """The term for an order id, with the database invariants about it as axioms."""
        term = as_str(order_id)
        key = term.sexpr()
        if key in self._orders:
            return term
        self._orders[key] = term
        status, days = self.status_of(term), self.days_of(term)
        total, refunded, owner = self.total_of(term), self.refunded_of(term), self.owner_of(term)
        self.axioms.append(
            z3.If(
                self.order_exists(term),
                z3.And(
                    z3.Or(*[status == s for s in ORDER_STATUSES]),
                    total >= 0,
                    refunded >= 0,
                    refunded <= total,
                    owner != z3.StringVal(NOBODY),
                    self.customer_exists(owner),
                    z3.If(
                        status == "delivered",
                        z3.And(days >= 0, days <= MAX_DAYS),
                        days == NEVER_DELIVERED,
                    ),
                ),
                z3.And(
                    owner == z3.StringVal(NOBODY),
                    status == MISSING,
                    total == 0,
                    refunded == 0,
                    days == NEVER_DELIVERED,
                ),
            )
        )
        self.customer(owner)
        return term

    def customer(self, customer_id: Any) -> Any:
        term = as_str(customer_id)
        key = term.sexpr()
        if key not in self._customers:
            self._customers[key] = term
            tier = self.tier_of(term)
            self.axioms.append(
                z3.If(
                    self.customer_exists(term),
                    z3.Or(*[tier == t for t in TIERS]),
                    tier == MISSING,
                )
            )
        return term


class SymbolicFacts:
    """The spec's facts, read from the symbolic world: the same functions the skill reads."""

    def __init__(self, world: SymbolicWorld) -> None:
        self._w = world

    def owner(self, order_id: Any) -> Any:
        return self._w.owner_of(self._w.order(order_id))

    def status(self, order_id: Any) -> Any:
        return self._w.status_of(self._w.order(order_id))

    def total_cents(self, order_id: Any) -> Any:
        return self._w.total_of(self._w.order(order_id))

    def refunded_cents(self, order_id: Any) -> Any:
        return self._w.refunded_of(self._w.order(order_id))

    def days_since_delivery(self, order_id: Any) -> Any:
        return self._w.days_of(self._w.order(order_id))

    def tier(self, customer_id: Any) -> Any:
        return self._w.tier_of(self._w.customer(customer_id))


class PathState:
    """One path through a skill: the branch decisions taken and the conditions they imply.

    Decisions in ``prefix`` are replayed; past it, a branch whose both sides are feasible goes
    True and is recorded in ``forks`` so the explorer can come back for the False side.
    """

    def __init__(self, prefix: list[bool], world: SymbolicWorld, solver: Any) -> None:
        self.prefix = prefix
        self.taken: list[bool] = []
        self.conditions: list[Any] = []
        self.forks: list[int] = []
        self._world = world
        self._solver = solver

    def decide(self, condition: Any) -> bool:
        condition = z3.simplify(as_bool(condition))
        if z3.is_true(condition):
            return True
        if z3.is_false(condition):
            return False
        index = len(self.taken)
        if index < len(self.prefix):
            choice = self.prefix[index]
        else:
            yes, no = self._feasible(condition), self._feasible(z3.Not(condition))
            if yes and no:
                self.forks.append(index)
            choice = yes
        self.taken.append(choice)
        self.conditions.append(condition if choice else z3.Not(condition))
        return choice

    def _feasible(self, extra: Any) -> bool:
        self._solver.push()
        self._solver.add(*self._world.axioms, *self.conditions, extra)
        result = self._solver.check()
        self._solver.pop()
        return bool(result != z3.unsat)  # unknown counts as feasible: never prune unsoundly


@dataclass(frozen=True)
class _FieldKind:
    base: str  # "str" | "int" | "literal"
    optional: bool
    literals: tuple[str, ...]
    positive: bool


def _field_kind(info: FieldInfo) -> _FieldKind:
    annotation = info.annotation
    optional = False
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        members = [a for a in typing.get_args(annotation) if a is not type(None)]
        optional = len(members) < len(typing.get_args(annotation))
        if len(members) != 1:
            raise ProverUnsupported(f"unsupported argument type {annotation}")
        annotation = members[0]
    positive = any(getattr(m, "gt", None) == 0 for m in info.metadata)
    if typing.get_origin(annotation) is typing.Literal:
        return _FieldKind("literal", optional, tuple(typing.get_args(annotation)), positive)
    if annotation is str:
        return _FieldKind("str", optional, (), positive)
    if annotation is int:
        return _FieldKind("int", optional, (), positive)
    raise ProverUnsupported(f"unsupported argument type {annotation}")


def _is_int(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (z3.is_expr(value) and z3.is_int(value))


def _is_str(value: Any) -> bool:
    return isinstance(value, str) or (z3.is_expr(value) and z3.is_string(value))


class SymbolicDomain:
    """The interpreter's domain for proofs. Mirrors ``ConcreteDomain`` value for value: every
    situation where the concrete domain raises becomes a path that aborts."""

    def __init__(
        self, world: SymbolicWorld, path: PathState, registry: dict[str, ToolSpec]
    ) -> None:
        self._w = world
        self._path = path
        self._registry = registry
        self.actions: list[Action] = []
        self.reads: list[str] = []
        self._wrote = False

    # -- helpers ---------------------------------------------------------------------------

    def _settle(self, value: Any) -> Any:
        """Resolve maybe-None wrappers into None or a plain value, forking where both occur."""
        if isinstance(value, Opt):
            return None if self._path.decide(value.is_none) else self._settle(value.value)
        if isinstance(value, Record):
            return None if self._path.decide(value.is_none) else value
        return value

    def _truthy(self, value: Any) -> Any:
        if value is None:
            return z3.BoolVal(False)
        if isinstance(value, bool):
            return z3.BoolVal(value)
        if isinstance(value, int):
            return z3.BoolVal(value != 0)
        if isinstance(value, str):
            return z3.BoolVal(value != "")
        if isinstance(value, Opt):
            return z3.And(z3.Not(value.is_none), self._truthy(value.value))
        if isinstance(value, Record):
            return z3.Not(value.is_none)
        if z3.is_expr(value):
            if z3.is_bool(value):
                return value
            if z3.is_int(value):
                return value != 0
            if z3.is_string(value):
                return z3.Length(value) > 0
        raise ProverUnsupported(f"cannot use {type(value).__name__} as a condition")

    def _int(self, value: Any, what: str) -> Any:
        value = self._settle(value)
        if not _is_int(value):
            raise SkillRuntimeError(f"cannot use {type(value).__name__} in {what}")
        return value

    def _eq(self, left: Any, right: Any) -> Any:
        if isinstance(left, Opt):
            return z3.If(left.is_none, self._eq(None, right), self._eq(left.value, right))
        if isinstance(right, Opt):
            return self._eq(right, left)
        if left is None or right is None:
            return z3.BoolVal(left is None and right is None)
        if isinstance(left, bool) != isinstance(right, bool) and (_is_int(left) or _is_int(right)):
            raise ProverUnsupported("comparing booleans with integers")
        if not z3.is_expr(left) and not z3.is_expr(right):
            return z3.BoolVal(left == right)
        both_str = _is_str(left) and _is_str(right)
        both_int = _is_int(left) and _is_int(right)
        both_bool = isinstance(as_bool(left), z3.BoolRef) and isinstance(as_bool(right), z3.BoolRef)
        if both_str:
            return as_str(left) == as_str(right)
        if both_int or both_bool:
            return as_bool(left) == as_bool(right)
        return z3.BoolVal(False)  # different kinds of value are never equal

    # -- Domain protocol -------------------------------------------------------------------

    def constant(self, value: Any) -> Any:
        return value

    def truth(self, value: Any) -> bool:
        return self._path.decide(self._truthy(value))

    def not_(self, value: Any) -> Any:
        return z3.Not(self._truthy(value))

    def negate(self, value: Any) -> Any:
        return -self._int(value, "unary minus")

    def compare(self, op: str, left: Any, right: Any) -> Any:
        if op in ("is", "is not"):
            is_none = left.is_none if isinstance(left, Opt | Record) else z3.BoolVal(left is None)
            return is_none if op == "is" else z3.Not(is_none)
        if op in ("==", "!="):
            left, right = self._scalar(left), self._scalar(right)
            equal = self._eq(left, right)
            return equal if op == "==" else z3.Not(equal)
        a, b = self._int(left, op), self._int(right, op)
        match op:
            case "<":
                return a < b
            case "<=":
                return a <= b
            case ">":
                return a > b
            case ">=":
                return a >= b
        raise SkillRuntimeError(f"unknown comparison {op}")

    def _scalar(self, value: Any) -> Any:
        if isinstance(value, Record):
            if self._path.decide(value.is_none):
                return None
            raise SkillRuntimeError("only scalars can be compared with == or !=")
        if isinstance(value, Text):
            raise ProverUnsupported("comparing reply text")
        return value

    def arith(self, op: str, left: Any, right: Any) -> Any:
        a, b = self._int(left, op), self._int(right, op)
        match op:
            case "+":
                return a + b
            case "-":
                return a - b
            case "*":
                return a * b
        raise SkillRuntimeError(f"unknown operator {op}")

    def member(self, value: Any, options: tuple[Any, ...]) -> Any:
        value = self._scalar(self._settle(value))
        if value is None:
            return z3.BoolVal(False)
        return z3.Or(*[self._eq(value, option) for option in options])

    def field(self, record: Any, key: str) -> Any:
        record = self._settle(record)
        if not isinstance(record, Record):
            raise SkillRuntimeError(f"cannot read [{key!r}] from {type(record).__name__}")
        if key not in record.fields:
            raise SkillRuntimeError(f"record has no field {key!r}")
        return record.fields[key]

    def format(self, parts: list[Any]) -> Any:
        for part in parts:
            if isinstance(self._settle(part), Record):
                raise SkillRuntimeError("cannot put a record in a reply")
        return Text()

    def call(self, tool: str, kwargs: dict[str, Any]) -> Any:
        spec = self._registry.get(tool)
        if spec is None:
            raise SkillRuntimeError(f"unknown tool {tool}")
        args = {
            name: self._argument(tool, name, _field_kind(info), kwargs.get(name))
            for name, info in spec.args_model.model_fields.items()
        }
        if spec.effect is EffectKind.READ:
            if self._wrote:
                raise ProverUnsupported("reading after writing is not modelled; read first")
            self.reads.append(tool)
            return self._read(tool, args)
        self._wrote = True
        self.actions.append(Action(tool, args))
        return self._write_result(tool, args)

    def _argument(self, tool: str, name: str, kind: _FieldKind, value: Any) -> Any:
        value = self._settle(value)
        if value is None:
            if kind.optional:
                return None
            raise SkillAborted(f"{tool}: {name} is required")
        if isinstance(value, Record):
            raise SkillAborted(f"{tool}: {name} cannot be a record")
        if isinstance(value, Text):
            value = self._w.fresh_int(name) if kind.base == "int" else self._w.fresh_string(name)
        if isinstance(value, bool) or (z3.is_expr(value) and z3.is_bool(value)):
            raise ProverUnsupported(f"{tool}: boolean passed as {name}")
        if kind.base == "int":
            if isinstance(value, str):
                try:
                    value = int(value)  # Pydantic accepts numeric strings for ints
                except ValueError:
                    raise SkillAborted(f"{tool}: {name} is not a number") from None
            elif _is_str(value):
                value = self._w.fresh_int(name)  # any number the string might spell
            if kind.positive and not self._path.decide(as_bool(value > 0)):
                raise SkillAborted(f"{tool}: {name} must be positive")
            return value
        if _is_int(value):
            raise SkillAborted(f"{tool}: {name} must be a string")
        if kind.base == "literal":
            allowed = z3.Or(*[as_str(value) == option for option in kind.literals])
            if not self._path.decide(allowed):
                raise SkillAborted(f"{tool}: {name} is not one of {kind.literals}")
        return value

    def _read(self, tool: str, args: dict[str, Any]) -> Record:
        w = self._w
        if tool == "get_order":
            o = w.order(args["order_id"])
            return Record(
                is_none=z3.Not(w.order_exists(o)),
                fields={
                    "id": o,
                    "customer_id": w.owner_of(o),
                    "item": w.item_of(o),
                    "status": w.status_of(o),
                    "total_cents": w.total_of(o),
                    "refunded_cents": w.refunded_of(o),
                    "days_since_delivery": Opt(w.status_of(o) != "delivered", w.days_of(o)),
                    "shipping_address": w.address_of(o),
                },
            )
        if tool == "get_customer":
            c = w.customer(args["customer_id"])
            return Record(
                is_none=z3.Not(w.customer_exists(c)),
                fields={"id": c, "name": w.name_of(c), "tier": w.tier_of(c)},
            )
        raise ProverUnsupported(f"no symbolic model for read tool {tool}")

    def _write_result(self, tool: str, args: dict[str, Any]) -> Record:
        fresh = self._w.fresh_string
        results: dict[str, dict[str, Any]] = {
            "issue_refund": {"refund_id": fresh("refund_id"), "status": "issued"},
            "cancel_order": {"order_id": args.get("order_id"), "status": "cancelled"},
            "update_address": {
                "order_id": args.get("order_id"),
                "shipping_address": args.get("new_address"),
            },
            "send_email": {"email_id": fresh("email_id"), "status": "queued"},
            "escalate": {"escalation_id": fresh("escalation_id"), "status": "open"},
            "add_note": {"note_id": fresh("note_id")},
        }
        if tool not in results:
            raise ProverUnsupported(f"no symbolic model for write tool {tool}")
        return Record(is_none=z3.BoolVal(False), fields=results[tool])

    def require_reply(self, value: Any) -> None:
        """Mirror the runner's final check: a skill must return a reply string."""
        value = self._settle(value)
        if isinstance(value, Text) or _is_str(value):
            return
        raise SkillRuntimeError("a skill must return a reply string")
