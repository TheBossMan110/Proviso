"""Rules, specs and the context a rule is judged in.

A rule is a condition on one action of a request, with access to the whole request.

- ``check="before"`` rules look only at the action and the ones before it, so the monitor can
  check them the moment an action is proposed, before anything runs.
- ``check="commit"`` rules may look ahead (for example "every refund is followed by its email")
  and are checked once the request is complete, before anything is committed.

The prover checks every rule on every action of every path.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from proviso.spec.facts import Facts
from proviso.spec.logic import Logic


@dataclass(frozen=True)
class Action:
    """A write the request performs: a tool name and its validated arguments.

    Argument values are plain Python for real runs and solver terms for proofs.
    """

    tool: str
    args: Mapping[str, Any]


@dataclass(frozen=True)
class Context:
    logic: Logic
    facts: Facts
    requester: Any
    actions: Sequence[Action]


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    tools: frozenset[str]
    holds: Callable[[Context, int], Any]
    """True when ``ctx.actions[index]`` respects the rule. Uses ``ctx.logic`` for connectives."""
    check: Literal["before", "commit"] = "before"


@dataclass(frozen=True)
class Spec:
    name: str
    version: str
    rules: tuple[Rule, ...]
    params: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        ids = [rule.id for rule in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate rule ids in spec {self.name}")

    def rule(self, rule_id: str) -> Rule:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        raise KeyError(rule_id)

    def obligations(self, ctx: Context) -> list[tuple[Rule, int, Any]]:
        """Every (rule, action index, condition) the request must satisfy. Used by the prover."""
        return [
            (rule, index, rule.holds(ctx, index))
            for index, action in enumerate(ctx.actions)
            for rule in self.rules
            if action.tool in rule.tools
        ]
