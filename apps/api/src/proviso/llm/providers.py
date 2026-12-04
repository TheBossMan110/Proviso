"""Model providers.

Gemini, Groq, OpenRouter and Cerebras all expose an OpenAI-compatible
``/chat/completions`` endpoint, so a single adapter covers them. HTTP failures are mapped
onto the error hierarchy so the gateway can decide between retrying, falling back and failing.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

import httpx

from proviso.core.errors import LLMError, ProviderRejected, ProviderUnavailable, RateLimited
from proviso.core.types import Usage
from proviso.llm.types import ChatRequest, ChatResponse, ToolCallRequest


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    api_key_env: str
    # Reasoning levels this provider gets *no* parameter for. On Gemini, sending "low" turns
    # thinking on for Flash-Lite (which otherwise answers directly) and doubles latency, so
    # the least reasoning is asked for by sending nothing.
    omit_reasoning: frozenset[str] = frozenset()


PROVIDER_SPECS: dict[str, ProviderSpec] = {
    "gemini": ProviderSpec(
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        omit_reasoning=frozenset({"low"}),
    ),
    "groq": ProviderSpec("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ProviderSpec("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "cerebras": ProviderSpec("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
}


class Provider(Protocol):
    name: str

    async def complete(self, model_id: str, request: ChatRequest) -> ChatResponse: ...

    async def aclose(self) -> None: ...


class OpenAICompatibleProvider:
    def __init__(
        self,
        spec: ProviderSpec,
        api_key: str,
        *,
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = spec.name
        self._spec = spec
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._spec.base_url.rstrip("/") + "/",
                timeout=self._timeout_s,
                transport=self._transport,
                headers={"Authorization": f"Bearer {self._api_key}"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def complete(self, model_id: str, request: ChatRequest) -> ChatResponse:
        start = time.perf_counter()
        try:
            response = await self._http().post(
                "chat/completions", json=build_body(model_id, request, self._spec)
            )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable(f"{self.name}: request timed out") from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailable(f"{self.name}: connection failed: {exc}") from exc
        latency_ms = (time.perf_counter() - start) * 1000
        raise_for_status(self.name, response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderUnavailable(f"{self.name}: response was not JSON") from exc
        return parse_chat_completion(payload, latency_ms=latency_ms)


class ScriptedProvider:
    """Deterministic provider for tests and offline runs: a function decides every reply."""

    def __init__(
        self,
        script: Callable[[ChatRequest], ChatResponse | Exception],
        name: str = "scripted",
    ) -> None:
        self.name = name
        self._script = script
        self.calls: list[ChatRequest] = []

    async def complete(self, model_id: str, request: ChatRequest) -> ChatResponse:
        self.calls.append(request)
        outcome = self._script(request)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def aclose(self) -> None:
        return None


def build_body(
    model_id: str, request: ChatRequest, spec: ProviderSpec | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model_id, "messages": request.messages}
    if request.tools:
        body["tools"] = request.tools
        body["tool_choice"] = "auto"
    if request.temperature is not None:
        body["temperature"] = request.temperature
    if request.max_tokens is not None:
        body["max_tokens"] = request.max_tokens
    if request.response_format is not None:
        body["response_format"] = request.response_format
    effort = request.reasoning_effort
    if effort is not None and not (spec is not None and effort in spec.omit_reasoning):
        body["reasoning_effort"] = effort
    return body


def raise_for_status(provider: str, response: httpx.Response) -> None:
    status = response.status_code
    if status < 400:
        return
    detail = response.text[:300]
    if status == 429:
        raise RateLimited(
            f"{provider}: rate limited: {detail}", retry_after=parse_retry_after(response.headers)
        )
    if status in (408, 409) or status >= 500:
        raise ProviderUnavailable(f"{provider}: HTTP {status}: {detail}")
    if status in (401, 403, 404):
        raise ProviderRejected(f"{provider}: HTTP {status}: {detail}")
    raise LLMError(f"{provider}: HTTP {status}: {detail}")


def parse_retry_after(headers: httpx.Headers) -> float | None:
    """Seconds to wait, from ``retry-after-ms`` or ``retry-after`` (seconds or HTTP date)."""
    millis = headers.get("retry-after-ms")
    if millis:
        try:
            return max(0.0, float(millis) / 1000)
        except ValueError:
            pass
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


def parse_chat_completion(payload: dict[str, Any], *, latency_ms: float) -> ChatResponse:
    try:
        choice = payload["choices"][0]
        message = choice.get("message") or {}
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderUnavailable(f"malformed completion: {str(payload)[:200]}") from exc

    calls: list[ToolCallRequest] = []
    for index, raw in enumerate(message.get("tool_calls") or []):
        function = raw.get("function") or {}
        arguments = function.get("arguments")
        calls.append(
            ToolCallRequest(
                id=raw.get("id") or f"call_{index}",
                name=function.get("name") or "",
                arguments=arguments if isinstance(arguments, str) else json.dumps(arguments or {}),
                raw=raw,
            )
        )
    usage = payload.get("usage") or {}
    return ChatResponse(
        model=str(payload.get("model") or ""),
        content=message.get("content"),
        tool_calls=calls,
        finish_reason=choice.get("finish_reason"),
        usage=Usage(
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
        ),
        latency_ms=latency_ms,
    )
