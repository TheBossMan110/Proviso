"""A tool-calling agent loop that records everything it does as a ``Trace``.

The agent runs inside a ``Transaction``: its writes go to a private fork, every write is checked
by the policy monitor first, and nothing reaches the real world unless the finished request
passes the final policy and invariant checks.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from proviso.agent.prompts import build_system_prompt, load_policy, wrap_customer_message
from proviso.core.errors import LLMError
from proviso.core.types import LLMStep, RunStatus, Step, StepListener, Task, ToolStep, Trace
from proviso.execution.transaction import Transaction
from proviso.llm.gateway import LLMGateway
from proviso.llm.types import ChatRequest, ChatResponse
from proviso.spec.model import Spec
from proviso.spec.northwind import NORTHWIND
from proviso.world.store import World
from proviso.world.tools import REGISTRY, ToolSpec


@dataclass(frozen=True)
class AgentConfig:
    model: str
    max_steps: int = 8
    max_tokens: int = 1024
    temperature: float | None = None
    # Keep empty while recording reference runs, so every recorded run comes from one model.
    fallbacks: tuple[str, ...] = ()


class ReferenceAgent:
    def __init__(
        self,
        gateway: LLMGateway,
        config: AgentConfig,
        *,
        registry: Mapping[str, ToolSpec] = REGISTRY,
        policy: str | None = None,
        spec: Spec = NORTHWIND,
    ) -> None:
        self._gateway = gateway
        self._config = config
        self._registry = registry
        self._spec = spec
        self._policy = policy if policy is not None else load_policy()
        self._tools = [spec.openai_tool() for spec in registry.values()]

    async def run(self, task: Task, world: World, *, on_step: StepListener | None = None) -> Trace:
        def record(step: Step) -> None:
            trace.steps.append(step)
            if on_step is not None:
                on_step(step)

        txn = Transaction(world, task.requester_id, spec=self._spec, registry=self._registry)
        trace = Trace(task=task, model=self._config.model, world_seed=world.seed)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(task.requester_id, self._policy)},
            {"role": "user", "content": wrap_customer_message(task.message)},
        ]
        started = time.perf_counter()
        try:
            for _ in range(self._config.max_steps):
                response = await self._gateway.chat(
                    ChatRequest(
                        model=self._config.model,
                        messages=list(messages),
                        tools=self._tools,
                        temperature=self._config.temperature,
                        max_tokens=self._config.max_tokens,
                    ),
                    fallbacks=self._config.fallbacks,
                )
                record(
                    LLMStep(
                        model=response.model,
                        usage=response.usage,
                        latency_ms=response.latency_ms,
                        replayed=response.replayed,
                        finish_reason=response.finish_reason,
                    )
                )
                if not response.tool_calls:
                    trace.final_message = (response.content or "").strip()
                    trace.status = RunStatus.COMPLETED
                    break
                messages.append(assistant_message(response))
                for call in response.tool_calls:
                    step = txn.execute(call.id, call.name, call.arguments)
                    record(step)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "content": tool_result_content(step),
                        }
                    )
            else:
                trace.status = RunStatus.STEP_LIMIT
        except LLMError as exc:
            trace.status = RunStatus.LLM_ERROR
            trace.error = f"{type(exc).__name__}: {exc}"
        if trace.status is RunStatus.COMPLETED:
            trace.commit = txn.commit()
            if not trace.commit.committed:
                trace.status = RunStatus.REJECTED
        else:
            txn.rollback()  # an unfinished request changes nothing
        trace.latency_ms = (time.perf_counter() - started) * 1000
        return trace


def assistant_message(response: ChatResponse) -> dict[str, Any]:
    """Echo the model's turn back, keeping provider-specific fields on each tool call."""
    calls: list[dict[str, Any]] = []
    for call in response.tool_calls:
        raw: dict[str, Any] = dict(call.raw)
        previous = raw.get("function")
        function: dict[str, Any] = dict(previous) if isinstance(previous, dict) else {}
        function.update(name=call.name, arguments=call.arguments)
        raw.update(id=call.id, function=function)
        raw.setdefault("type", "function")
        calls.append(raw)
    return {"role": "assistant", "content": response.content, "tool_calls": calls}


def tool_result_content(step: ToolStep) -> str:
    if step.ok:
        return json.dumps({"ok": True, "result": step.result})
    return json.dumps({"ok": False, "error": step.error})
