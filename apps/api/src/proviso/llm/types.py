"""Request and response shapes for chat completions (OpenAI-compatible wire format)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from proviso.core.types import Usage


def split_model_ref(ref: str) -> tuple[str, str]:
    """``"groq:openai/gpt-oss-120b"`` -> ``("groq", "openai/gpt-oss-120b")``."""
    provider, sep, model_id = ref.partition(":")
    if not sep or not provider or not model_id:
        raise ValueError(f"model ref must look like 'provider:model-id', got {ref!r}")
    return provider, model_id


class ChatRequest(BaseModel):
    model: str = Field(description="Model ref, 'provider:model-id'.")
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    response_format: dict[str, Any] | None = None
    reasoning_effort: str | None = Field(
        default=None, description="For reasoning models: 'low', 'medium' or 'high'."
    )

    def cache_key(self) -> str:
        """Stable hash of everything that can change the model's answer."""
        data = self.model_dump(mode="json")
        if data["reasoning_effort"] is None:
            del data["reasoning_effort"]  # keeps keys of recordings made before this field existed
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ToolCallRequest(BaseModel):
    id: str
    name: str
    arguments: str = "{}"
    raw: dict[str, Any] = Field(
        default_factory=dict,
        description="The provider's original tool-call object. Echoed back verbatim so "
        "provider-specific fields (e.g. Gemini thought signatures) survive multi-turn calls.",
    )


class ChatResponse(BaseModel):
    model: str
    content: str | None = None
    tool_calls: list[ToolCallRequest] = Field(default_factory=list)
    finish_reason: str | None = None
    usage: Usage = Field(default_factory=Usage)
    latency_ms: float = 0.0
    replayed: bool = False
