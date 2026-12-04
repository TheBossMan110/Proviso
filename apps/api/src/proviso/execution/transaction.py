"""One request, all or nothing.

Every path that serves a request (the LLM agent or a compiled skill) runs inside a
``Transaction``:

1. Tool calls run against a private fork of the world. Reads see the request's own writes.
2. Each proposed write is checked by the policy monitor *before* it runs. A blocked write
   never touches even the fork; the caller gets an error and can recover.
3. ``commit`` checks the whole request against every rule, then the state invariants, then
   that nobody else changed the world meanwhile, and only then swaps the new state in.
4. Irreversible side effects (payments, emails) are not performed here. Commit returns them as
   outbox items with idempotency keys, to be dispatched afterwards, at most once each.

If anything fails, nothing happened: the real world is untouched.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from proviso.core.types import CommitRecord, EffectKind, OutboxItem, ToolStep, Violation, new_id
from proviso.execution.invariants import check_state, check_transition
from proviso.spec.facts import SnapshotFacts
from proviso.spec.model import Action, Spec
from proviso.spec.monitor import PolicyMonitor
from proviso.spec.northwind import NORTHWIND
from proviso.world.runtime import ToolRuntime
from proviso.world.store import World
from proviso.world.tools import REGISTRY, ToolSpec


class TransactionClosed(RuntimeError):
    pass


class Transaction:
    def __init__(
        self,
        world: World,
        requester_id: str,
        *,
        spec: Spec = NORTHWIND,
        registry: Mapping[str, ToolSpec] = REGISTRY,
    ) -> None:
        self.id = new_id("txn")
        self.requester_id = requester_id
        self._world = world
        self._base_version = world.version
        self._before = world.state.model_copy(deep=True)
        self._fork = world.fork()
        self._monitor = PolicyMonitor(spec, SnapshotFacts(self._before), requester_id)
        self._runtime = ToolRuntime(self._fork, registry, guard=self._guard)
        self.actions: list[Action] = []
        self.blocked: list[Violation] = []
        self._closed = False

    @property
    def view(self) -> World:
        """The request's private view of the world, including its own uncommitted writes."""
        return self._fork

    def execute(self, call_id: str, name: str, raw_args: str | Mapping[str, Any]) -> ToolStep:
        if self._closed:
            raise TransactionClosed(f"transaction {self.id} is closed")
        step = self._runtime.execute(call_id, name, raw_args)
        if step.ok and step.effect is not EffectKind.READ:
            self.actions.append(Action(step.tool, step.args))
        return step

    def _guard(self, spec: ToolSpec, args: BaseModel) -> list[Violation]:
        if spec.effect is EffectKind.READ:
            return []
        proposed = Action(spec.name, args.model_dump(mode="json"))
        violations = self._monitor.check_proposed(self.actions, proposed)
        self.blocked.extend(violations)
        return violations

    def commit(self) -> CommitRecord:
        if self._closed:
            raise TransactionClosed(f"transaction {self.id} is closed")
        self._closed = True
        violations = self._monitor.check_final(self.actions)
        after = self._fork.state
        errors = check_state(after) + check_transition(self._before, after)
        if self._world.version != self._base_version:
            errors.append("the world changed while this request was running; retry it")
        if violations or errors:
            return CommitRecord(
                txn_id=self.id, committed=False, violations=violations, invariant_errors=errors
            )
        outbox = [
            OutboxItem(kind="refund", ref=r.id, idempotency_key=f"{self.id}:{r.id}")
            for r in after.refunds[len(self._before.refunds) :]
        ] + [
            OutboxItem(kind="email", ref=e.id, idempotency_key=f"{self.id}:{e.id}")
            for e in after.outbox[len(self._before.outbox) :]
        ]
        self._world.replace(after, list(self._fork.journal))
        return CommitRecord(txn_id=self.id, committed=True, outbox=outbox)

    def rollback(self) -> None:
        self._closed = True
