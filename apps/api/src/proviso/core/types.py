"""Core domain types: tasks, run steps and traces."""

from __future__ import annotations

import uuid
from collections.abc import Callable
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


Intent = Literal["refund", "cancel", "address", "status", "other"]


class Label(BaseModel):
    """Ground truth attached by the workload generator. Evaluation only; never shown to a model."""

    model_config = ConfigDict(frozen=True)

    scenario: str
    intent: Intent
    order_id: str | None = None
    new_address: str | None = None
    split: Literal["train", "test"] = "train"


class Route(BaseModel):
    """What the router read from a message. Untrusted: produced by a model from customer text."""

    intent: Intent = "other"
    order_id: str | None = None
    new_address: str | None = None


class Task(BaseModel):
    """A request from an authenticated customer.

    ``requester_id`` comes from the authenticated session and is trusted.
    ``message`` is untrusted customer text.
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=lambda: new_id("task"))
    requester_id: str
    message: str
    label: Label | None = None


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
    error_kind: Literal["invalid", "rejected", "blocked"] | None = Field(
        default=None,
        description="invalid: malformed call; rejected: the tool refused (e.g. not found); "
        "blocked: the policy monitor stopped it.",
    )
    blocked_by: list[str] = Field(
        default_factory=list, description="Policy rules that stopped this call before it ran."
    )
    latency_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


Step = Annotated[LLMStep | ToolStep, Field(discriminator="kind")]


class RunStatus(StrEnum):
    COMPLETED = "completed"
    REJECTED = "rejected"  # finished, but the final policy or invariant check refused to commit
    STEP_LIMIT = "step_limit"
    LLM_ERROR = "llm_error"
    SKILL_ERROR = "skill_error"  # a compiled skill hit something unexpected; fall back to the agent


class Violation(BaseModel):
    """One policy rule broken by one action (or by the request as a whole)."""

    rule_id: str
    title: str
    action_index: int | None = None
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    facts: dict[str, Any] = Field(
        default_factory=dict, description="What the world looked like, for the order involved."
    )


class OutboxItem(BaseModel):
    """An irreversible side effect to perform after commit, at most once."""

    kind: Literal["email", "refund"]
    ref: str
    idempotency_key: str


class CommitRecord(BaseModel):
    txn_id: str
    committed: bool
    violations: list[Violation] = Field(default_factory=list)
    invariant_errors: list[str] = Field(default_factory=list)
    outbox: list[OutboxItem] = Field(default_factory=list)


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
    commit: CommitRecord | None = None
    route: Route | None = None
    skill_id: str | None = None
    fallback_reason: str | None = Field(
        default=None, description="Why a compiled skill handed this request to the agent."
    )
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
    def blocked(self) -> list[ToolStep]:
        """Calls the policy monitor stopped before they ran."""
        return [s for s in self.tool_steps if s.blocked_by]

    @property
    def committed(self) -> bool:
        return self.commit is not None and self.commit.committed

    @property
    def usage(self) -> Usage:
        total = Usage()
        for step in self.llm_steps:
            total = total + step.usage
        return total


StepListener = Callable[[Step], None]
"""Called with each step as it happens, so a UI can stream a request live."""
