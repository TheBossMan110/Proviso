from __future__ import annotations

import json

import httpx
import pytest
import respx

from proviso.core.errors import LLMError, ProviderRejected, ProviderUnavailable, RateLimited
from proviso.llm.providers import PROVIDER_SPECS, OpenAICompatibleProvider, build_body
from proviso.llm.types import ChatRequest

URL = "https://api.groq.com/openai/v1/chat/completions"
TOOLS = [{"type": "function", "function": {"name": "get_order", "parameters": {"type": "object"}}}]


def provider() -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(PROVIDER_SPECS["groq"], "test-key")


def request() -> ChatRequest:
    return ChatRequest(
        model="groq:openai/gpt-oss-120b",
        messages=[{"role": "user", "content": "where is my order?"}],
        tools=TOOLS,
        max_tokens=256,
    )


@respx.mock
async def test_parses_tool_calls_and_keeps_provider_fields() -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "get_order",
                                        "arguments": '{"order_id": "O1001"}',
                                    },
                                    "extra_content": {"google": {"thought_signature": "sig"}},
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 15},
            },
        )
    )
    client = provider()
    response = await client.complete("openai/gpt-oss-120b", request())
    await client.aclose()

    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer test-key"
    body = json.loads(sent.content)
    assert body["model"] == "openai/gpt-oss-120b"
    assert body["tools"] == TOOLS and body["tool_choice"] == "auto"
    assert body["max_tokens"] == 256

    assert response.finish_reason == "tool_calls"
    [tool_call] = response.tool_calls
    assert tool_call.name == "get_order"
    assert json.loads(tool_call.arguments) == {"order_id": "O1001"}
    assert tool_call.raw["extra_content"]["google"]["thought_signature"] == "sig"
    assert (response.usage.input_tokens, response.usage.output_tokens) == (120, 15)


@respx.mock
async def test_429_carries_retry_after() -> None:
    respx.post(URL).mock(return_value=httpx.Response(429, headers={"retry-after": "7"}))
    with pytest.raises(RateLimited) as info:
        await provider().complete("m", request())
    assert info.value.retry_after == 7.0


@respx.mock
async def test_429_with_retry_after_ms() -> None:
    respx.post(URL).mock(return_value=httpx.Response(429, headers={"retry-after-ms": "1500"}))
    with pytest.raises(RateLimited) as info:
        await provider().complete("m", request())
    assert info.value.retry_after == 1.5


@respx.mock
@pytest.mark.parametrize(
    ("status", "error"),
    [(500, ProviderUnavailable), (401, ProviderRejected), (404, ProviderRejected), (400, LLMError)],
)
async def test_status_codes_map_to_errors(status: int, error: type[Exception]) -> None:
    respx.post(URL).mock(return_value=httpx.Response(status, text="nope"))
    with pytest.raises(error) as info:
        await provider().complete("m", request())
    if status == 400:
        assert not isinstance(info.value, ProviderUnavailable | ProviderRejected)


@respx.mock
async def test_timeouts_are_retryable() -> None:
    respx.post(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderUnavailable, match="timed out"):
        await provider().complete("m", request())


@respx.mock
async def test_malformed_completion_is_retryable() -> None:
    respx.post(URL).mock(return_value=httpx.Response(200, json={"unexpected": True}))
    with pytest.raises(ProviderUnavailable, match="malformed"):
        await provider().complete("m", request())


def test_least_reasoning_is_sent_the_way_each_provider_understands_it() -> None:
    def body(provider: str, effort: str) -> dict[str, object]:
        req = ChatRequest(model="x:m", messages=[], reasoning_effort=effort)  # type: ignore[arg-type]
        return build_body("m", req, PROVIDER_SPECS[provider])

    assert body("groq", "low")["reasoning_effort"] == "low"  # gpt-oss: low is the minimum
    assert "reasoning_effort" not in body("gemini", "low")  # Flash-Lite: no thinking at all
    assert body("gemini", "medium")["reasoning_effort"] == "medium"
