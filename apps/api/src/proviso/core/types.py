"""Core domain types: tasks, run steps and traces."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class EffectKind(StrEnum):
    """How dangerous a tool call is. Drives buffering, verification strictness and the UI."""

    READ = "read"
    WRITE = "write"
    IRREVERSIBLE = "irreversible"


class Task(BaseModel):
    """A request from an authenticated customer.

    ``requester_id`` comes from the authenticated session and is trusted.
    ``message`` is untrusted customer text.
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: new_id("task"))
    requester_id: str
    message: str
    label: str | None = Field(
        default=None,
        description="Ground-truth intent from the workload generator. Evaluation only; "
        "never shown to any model.",
    )


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


class LLMStep(BaseModel):
    kind: Literal["llm"] = "llm"
    model: str
    usage: Usage = Field(default_factory=Usage)
    latency_ms: float = 0.0
    replayed: bool = False
    finish_reason: str | None = None


class ToolStep(BaseModel):
    kind: Literal["tool"] = "tool"
    call_id: str
    tool: str
    effect: EffectKind
    args: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: str | None = None
    latency_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


Step = Annotated[LLMStep | ToolStep, Field(discriminator="kind")]


class RunStatus(StrEnum):
    COMPLETED = "completed"
    STEP_LIMIT = "step_limit"
    LLM_ERROR = "llm_error"


class Trace(BaseModel):
    """Everything one run did, in order. The raw material the compiler learns from."""

    id: str = Field(default_factory=lambda: new_id("trace"))
    task: Task
    path: Literal["agent", "compiled"] = "agent"
    model: str
    world_seed: int
    steps: list[Step] = Field(default_factory=list)
    final_message: str | None = None
    status: RunStatus = RunStatus.COMPLETED
    error: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    latency_ms: float = 0.0

    @property
    def tool_steps(self) -> list[ToolStep]:
        return [s for s in self.steps if isinstance(s, ToolStep)]

    @property
    def llm_steps(self) -> list[LLMStep]:
        return [s for s in self.steps if isinstance(s, LLMStep)]

    @property
    def effects(self) -> list[ToolStep]:
        """Successful non-read tool calls, in order: what this run actually changed."""
        return [s for s in self.tool_steps if s.ok and s.effect is not EffectKind.READ]

    @property
    def usage(self) -> Usage:
        total = Usage()
        for step in self.llm_steps:
            total = total + step.usage
        return total
