"""Serve one request: route it, run a proved skill if one is active, else the agent.

    router (1 small call) --intent has an active skill--> skill (0 calls) --ok--> done
              |                                             |
              +--no skill / "other" / router down--> agent  +--skill aborted--> agent

Both paths run inside the same kind of transaction, behind the same monitor and commit checks.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from proviso.agent.loop import ReferenceAgent
from proviso.compiler.registry import SkillRecord
from proviso.compiler.router import Router
from proviso.core.types import LLMStep, Route, RunStatus, Step, Task, Trace
from proviso.skills.runner import run_skill
from proviso.spec.model import Spec
from proviso.spec.northwind import NORTHWIND
from proviso.world.store import World

Listener = Callable[[str, dict[str, Any]], None]
"""Receives ``(event, payload)`` as a request progresses: route, path, step, fallback."""


class ActiveSkills(Protocol):
    def active(self, intent: str) -> SkillRecord | None: ...


def step_payload(step: Step) -> dict[str, Any]:
    return step.model_dump(mode="json")


class Server:
    def __init__(
        self,
        router: Router,
        skills: ActiveSkills,
        agent: ReferenceAgent,
        *,
        spec: Spec = NORTHWIND,
    ) -> None:
        self._router = router
        self._skills = skills
        self._agent = agent
        self._spec = spec

    async def handle(self, task: Task, world: World, *, listen: Listener | None = None) -> Trace:
        def emit(event: str, payload: dict[str, Any]) -> None:
            if listen is not None:
                listen(event, payload)

        def on_step(step: Step) -> None:
            emit("step", step_payload(step))

        started = time.perf_counter()
        route, response = await self._router.route(task.message)
        routing: list[Step] = []
        if response is not None:
            routing.append(
                LLMStep(
                    model=response.model,
                    usage=response.usage,
                    latency_ms=response.latency_ms,
                    replayed=response.replayed,
                    finish_reason="route",
                )
            )
        emit(
            "route",
            {
                **route.model_dump(mode="json"),
                "model": response.model if response else None,
                "latency_ms": response.latency_ms if response else 0.0,
            },
        )

        fallback_reason = None
        record = self._skills.active(route.intent)
        if record is not None:
            emit("path", {"path": "compiled", "skill_id": record.id})
            slots = {name: getattr(route, name, None) for name in record.program.slots}
            trace = run_skill(
                record.program,
                task,
                slots,
                world,
                spec=self._spec,
                skill_id=record.id,
                on_step=on_step,
            )
            if trace.status is not RunStatus.SKILL_ERROR:
                return self._finish(trace, routing, route, record.id, None, started)
            fallback_reason = f"{record.id}: {trace.error}"
            emit("fallback", {"skill_id": record.id, "reason": trace.error})
        else:
            reason = "no proved skill for this intent" if route.intent != "other" else "other"
            emit("path", {"path": "agent", "skill_id": None, "reason": reason})
        trace = await self._agent.run(task, world, on_step=on_step)
        skill_id = record.id if record is not None else None
        return self._finish(trace, routing, route, skill_id, fallback_reason, started)

    @staticmethod
    def _finish(
        trace: Trace,
        routing: list[Step],
        route: Route,
        skill_id: str | None,
        fallback_reason: str | None,
        started: float,
    ) -> Trace:
        return trace.model_copy(
            update={
                "steps": [*routing, *trace.steps],
                "route": route,
                "skill_id": skill_id if trace.path == "compiled" else None,
                "fallback_reason": fallback_reason,
                "latency_ms": (time.perf_counter() - started) * 1000,
            }
        )
