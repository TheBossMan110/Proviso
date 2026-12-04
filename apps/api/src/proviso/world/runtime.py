"""Executes tool calls against a world and records each one as a ``ToolStep``.

Shared by the LLM agent and (later) the compiled-skill executor, so both paths produce
identical step records and can be compared directly.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from proviso.core.errors import ToolError
from proviso.core.types import EffectKind, ToolStep, Violation
from proviso.world.store import World
from proviso.world.tools import REGISTRY, ToolSpec

Guard = Callable[[ToolSpec, BaseModel], Sequence[Violation]]
"""Called with each valid call before it runs. Any violation returned blocks the call."""


class ToolRuntime:
    def __init__(
        self,
        world: World,
        registry: Mapping[str, ToolSpec] = REGISTRY,
        *,
        guard: Guard | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.world = world
        self._registry = registry
        self._guard = guard
        self._clock = clock

    def execute(self, call_id: str, name: str, raw_args: str | Mapping[str, Any]) -> ToolStep:
        """Run one call. Never raises for a bad call: problems become an error result."""
        spec = self._registry.get(name)
        if spec is None:
            return ToolStep(
                call_id=call_id,
                tool=name,
                effect=EffectKind.READ,
                error=f"unknown tool '{name}'",
                error_kind="invalid",
            )
        try:
            data = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError as exc:
            return self._rejected(call_id, spec, {}, f"invalid arguments: not JSON ({exc.msg})")
        if not isinstance(data, dict):
            return self._rejected(call_id, spec, {}, "invalid arguments: expected a JSON object")
        try:
            args = spec.args_model.model_validate(data)
        except ValidationError as exc:
            return self._rejected(call_id, spec, data, f"invalid arguments: {_summarize(exc)}")

        violations = list(self._guard(spec, args)) if self._guard is not None else []
        if violations:
            rules = "; ".join(f"{v.title} [{v.rule_id}]" for v in violations)
            return ToolStep(
                call_id=call_id,
                tool=name,
                effect=spec.effect,
                args=args.model_dump(mode="json"),
                error=f"blocked by policy: {rules}. Nothing was changed.",
                error_kind="blocked",
                blocked_by=[v.rule_id for v in violations],
            )

        start = self._clock()
        try:
            result: Any = spec.fn(self.world, args)
            error = None
        except ToolError as exc:
            result, error = None, str(exc)
        error_kind: Literal["rejected"] | None = "rejected" if error is not None else None
        return ToolStep(
            call_id=call_id,
            tool=name,
            effect=spec.effect,
            args=args.model_dump(mode="json"),
            result=result,
            error=error,
            error_kind=error_kind,
            latency_ms=(self._clock() - start) * 1000,
        )

    @staticmethod
    def _rejected(call_id: str, spec: ToolSpec, args: dict[str, Any], error: str) -> ToolStep:
        return ToolStep(
            call_id=call_id,
            tool=spec.name,
            effect=spec.effect,
            args=args,
            error=error,
            error_kind="invalid",
        )


def _summarize(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "arguments"
        parts.append(f"{location}: {err['msg']}")
    return "; ".join(parts)
