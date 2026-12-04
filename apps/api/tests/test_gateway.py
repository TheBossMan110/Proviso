from __future__ import annotations

from pathlib import Path

import pytest

from proviso.core.errors import (
    CassetteMiss,
    LLMError,
    ProviderRejected,
    ProviderUnavailable,
    RateLimited,
)
from proviso.llm.breaker import CircuitBreaker
from proviso.llm.cassette import CassetteMode, CassetteStore
from proviso.llm.gateway import LLMGateway, RetryPolicy
from proviso.llm.providers import ScriptedProvider
from proviso.llm.ratelimit import Limits, QuotaLedger, RateLimiter
from proviso.llm.types import ChatRequest, ChatResponse


def request(model: str = "fake:m1", text: str = "hi") -> ChatRequest:
    return ChatRequest(model=model, messages=[{"role": "user", "content": text}])


def answer(content: str) -> ScriptedProvider:
    return ScriptedProvider(lambda _: ChatResponse(model="x", content=content))


class FakeSleep:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def test_cache_key_is_stable_and_sensitive() -> None:
    assert request().cache_key() == request().cache_key()
    assert request().cache_key() != request(text="other").cache_key()
    assert request().cache_key() != request(model="fake:m2").cache_key()


async def test_recording_is_replayed_without_calling_the_provider(tmp_path: Path) -> None:
    provider = answer("hello")
    gateway = LLMGateway({"fake": provider}, cassettes=CassetteStore(tmp_path, CassetteMode.AUTO))
    first = await gateway.chat(request())
    second = await gateway.chat(request())
    assert first.content == second.content == "hello"
    assert not first.replayed and second.replayed
    assert len(provider.calls) == 1


async def test_replay_mode_never_calls_a_provider(tmp_path: Path) -> None:
    provider = answer("hello")
    gateway = LLMGateway({"fake": provider}, cassettes=CassetteStore(tmp_path, CassetteMode.REPLAY))
    with pytest.raises(CassetteMiss):
        await gateway.chat(request())
    assert provider.calls == []


async def test_a_run_served_by_a_fallback_replays_offline(tmp_path: Path) -> None:
    down = ScriptedProvider(lambda _: ProviderRejected("HTTP 401: invalid api key"))
    live = LLMGateway(
        {"fake": down, "b": answer("B")}, cassettes=CassetteStore(tmp_path, CassetteMode.AUTO)
    )
    assert (await live.chat(request(), fallbacks=["b:m"])).content == "B"

    offline = LLMGateway({}, cassettes=CassetteStore(tmp_path, CassetteMode.REPLAY))
    replayed = await offline.chat(request(), fallbacks=["b:m"])
    assert replayed.content == "B" and replayed.replayed


async def test_rate_limit_retry_honours_retry_after() -> None:
    outcomes: list[ChatResponse | Exception] = [
        RateLimited("slow down", retry_after=2.0),
        ChatResponse(model="x", content="ok"),
    ]
    sleep = FakeSleep()
    gateway = LLMGateway({"fake": ScriptedProvider(lambda _: outcomes.pop(0))}, sleep=sleep)
    response = await gateway.chat(request())
    assert response.content == "ok"
    assert response.model == "fake:m1"
    assert sleep.delays == [2.0]


async def test_long_retry_after_falls_back_instead_of_blocking() -> None:
    sleep = FakeSleep()
    gateway = LLMGateway(
        {
            "slow": ScriptedProvider(lambda _: RateLimited("daily quota", retry_after=3_600)),
            "backup": answer("from backup"),
        },
        sleep=sleep,
    )
    response = await gateway.chat(request("slow:m"), fallbacks=["backup:m"])
    assert response.content == "from backup"
    assert response.model == "backup:m"
    assert sleep.delays == []


async def test_daily_budget_moves_to_the_fallback_and_persists(tmp_path: Path) -> None:
    ledger_path = tmp_path / "quota.json"
    limiter = RateLimiter({"a:m": Limits(rpd=1)}, ledger=QuotaLedger(ledger_path))
    gateway = LLMGateway({"a": answer("A"), "b": answer("B")}, limiter=limiter)
    assert (await gateway.chat(request("a:m", "one"), fallbacks=["b:m"])).content == "A"
    assert (await gateway.chat(request("a:m", "two"), fallbacks=["b:m"])).content == "B"
    assert QuotaLedger(ledger_path).count("a:m") == 1


async def test_missing_provider_falls_back() -> None:
    gateway = LLMGateway({"b": answer("B")})
    response = await gateway.chat(request("nokey:m"), fallbacks=["b:m"])
    assert response.content == "B"


async def test_non_retryable_errors_surface_immediately() -> None:
    provider = ScriptedProvider(lambda _: LLMError("HTTP 400: bad schema"))
    gateway = LLMGateway({"fake": provider, "b": answer("B")}, sleep=FakeSleep())
    with pytest.raises(LLMError, match="400"):
        await gateway.chat(request(), fallbacks=["b:m"])
    assert len(provider.calls) == 1


async def test_a_rejected_key_moves_on_to_the_next_provider_without_retrying() -> None:
    provider = ScriptedProvider(lambda _: ProviderRejected("HTTP 401: invalid api key"))
    gateway = LLMGateway({"fake": provider, "b": answer("B")}, sleep=FakeSleep())
    response = await gateway.chat(request(), fallbacks=["b:m"])
    assert response.content == "B"
    await gateway.chat(request(text="again"), fallbacks=["b:m"])
    assert len(provider.calls) == 1


async def test_circuit_opens_after_repeated_failures() -> None:
    provider = ScriptedProvider(lambda _: ProviderUnavailable("HTTP 503"))
    gateway = LLMGateway(
        {"fake": provider},
        breaker=CircuitBreaker(failure_threshold=3, cooldown_s=60, clock=lambda: 0.0),
        retry=RetryPolicy(max_attempts=3),
        sleep=FakeSleep(),
    )
    with pytest.raises(ProviderUnavailable):
        await gateway.chat(request())
    assert len(provider.calls) == 3
    with pytest.raises(ProviderUnavailable, match="circuit open"):
        await gateway.chat(request())
    assert len(provider.calls) == 3


def test_breaker_half_opens_after_cooldown() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, cooldown_s=30, clock=lambda: now[0])
    breaker.record_failure("m")
    assert breaker.state("m") == "open" and not breaker.allow("m")
    now[0] = 31.0
    assert breaker.state("m") == "half_open" and breaker.allow("m")
    breaker.record_success("m")
    assert breaker.state("m") == "closed"


async def test_rpm_limiter_waits_for_a_free_slot() -> None:
    now = [0.0]
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        now[0] += delay

    limiter = RateLimiter({"a:m": Limits(rpm=2)}, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        await limiter.acquire("a:m")
    assert delays == [60.0]
