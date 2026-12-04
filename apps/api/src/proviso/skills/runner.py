"""Serve a request with a compiled skill: zero model calls, same transaction, same checks.

The skill's tool calls go through the same ``Transaction`` as the agent's, so the policy
monitor, the invariants and the all-or-nothing commit apply to both paths identically. Any
surprise (a type error, a failed or blocked write) aborts the skill with nothing committed,
and the caller falls back to the agent.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from proviso.core.types import EffectKind, RunStatus, StepListener, Task, ToolStep, Trace
from proviso.execution.transaction import Transaction
from proviso.skills.interpreter import (
    ConcreteDomain,
    Interpreter,
    SkillAborted,
    SkillError,
    SkillRuntimeError,
)
from proviso.skills.language import REQUESTER, SkillProgram
from proviso.spec.model import Spec
from proviso.spec.northwind import NORTHWIND
from proviso.world.store import World
from proviso.world.tools import REGISTRY, ToolSpec


class TransactionPort:
    """Routes a skill's tool calls into a transaction and keeps the step records."""

    def __init__(
        self,
        txn: Transaction,
        registry: Mapping[str, ToolSpec],
        on_step: StepListener | None = None,
    ) -> None:
        self._txn = txn
        self._registry = registry
        self._on_step = on_step
        self.steps: list[ToolStep] = []

    def call(self, tool: str, kwargs: dict[str, Any]) -> Any:
        step = self._txn.execute(f"skill_{len(self.steps) + 1}", tool, kwargs)
        self.steps.append(step)
        if self._on_step is not None:
            self._on_step(step)
        if step.ok:
            return step.result
        if step.error_kind == "rejected" and self._registry[tool].effect is EffectKind.READ:
            return None  # lookups that find nothing return None, as in the agent's world
        raise SkillAborted(f"{tool}: {step.error}")


def run_skill(
    program: SkillProgram,
    task: Task,
    slots: Mapping[str, str | None],
    world: World,
    *,
    spec: Spec = NORTHWIND,
    registry: Mapping[str, ToolSpec] = REGISTRY,
    skill_id: str | None = None,
    on_step: StepListener | None = None,
) -> Trace:
    trace = Trace(
        task=task,
        path="compiled",
        model=f"skill:{skill_id or program.name}",
        world_seed=world.seed,
    )
    txn = Transaction(world, task.requester_id, spec=spec, registry=registry)
    port = TransactionPort(txn, registry, on_step)
    started = time.perf_counter()
    try:
        if REQUESTER in slots:
            raise SkillRuntimeError("slots cannot set the requester; identity comes from auth")
        bad = {k: v for k, v in slots.items() if v is not None and not isinstance(v, str)}
        if bad:
            raise SkillRuntimeError(f"slot values must be strings or null: {sorted(bad)}")
        reply = Interpreter(program, ConcreteDomain(port)).run(
            {REQUESTER: task.requester_id, **slots}
        )
        if not isinstance(reply, str):
            raise SkillRuntimeError("a skill must return a reply string")
    except SkillError as exc:
        txn.rollback()
        trace.status = RunStatus.SKILL_ERROR
        trace.error = f"{type(exc).__name__}: {exc}"
    else:
        trace.final_message = reply
        trace.commit = txn.commit()
        trace.status = RunStatus.COMPLETED if trace.commit.committed else RunStatus.REJECTED
    trace.steps = list(port.steps)
    trace.latency_ms = (time.perf_counter() - started) * 1000
    return trace
