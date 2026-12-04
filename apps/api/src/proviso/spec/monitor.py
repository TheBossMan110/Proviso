"""The runtime monitor: the spec checked on real actions, for every path.

It guards the LLM agent and compiled skills alike. A proposed action is checked before it
runs; the whole request is checked again before commit. A proved skill should never trip it;
if one ever does, the proof or the model of the world was wrong, and nothing is committed.
"""

from __future__ import annotations

from collections.abc import Sequence

from proviso.core.types import Violation
from proviso.spec.facts import SnapshotFacts
from proviso.spec.logic import CONCRETE
from proviso.spec.model import Action, Context, Rule, Spec


class PolicyMonitor:
    def __init__(self, spec: Spec, facts: SnapshotFacts, requester: str) -> None:
        self._spec = spec
        self._facts = facts
        self._requester = requester

    @property
    def spec(self) -> Spec:
        return self._spec

    def check_proposed(self, done: Sequence[Action], proposed: Action) -> list[Violation]:
        """Rules that can already be decided for ``proposed``, given what ran before it."""
        actions = [*done, proposed]
        return self._check(actions, [len(done)], checks=("before",))

    def check_final(self, actions: Sequence[Action]) -> list[Violation]:
        """Every rule on every action of the finished request."""
        return self._check(actions, range(len(actions)), checks=("before", "commit"))

    def _check(
        self, actions: Sequence[Action], indexes: Sequence[int], checks: tuple[str, ...]
    ) -> list[Violation]:
        ctx = Context(CONCRETE, self._facts, self._requester, actions)
        violations = []
        for index in indexes:
            action = actions[index]
            for rule in self._spec.rules:
                if (
                    rule.check in checks
                    and action.tool in rule.tools
                    and not rule.holds(ctx, index)
                ):
                    violations.append(self._report(rule, index, action))
        return violations

    def _report(self, rule: Rule, index: int, action: Action) -> Violation:
        order_id = action.args.get("order_id")
        return Violation(
            rule_id=rule.id,
            title=rule.title,
            action_index=index,
            tool=action.tool,
            args=dict(action.args),
            facts=self._facts.describe_order(order_id) if order_id is not None else {},
        )
