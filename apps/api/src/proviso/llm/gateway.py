"""The single entry point for every model call.

Order of operations for each candidate model:
recording lookup -> provider configured? -> circuit closed? -> rate limit / daily budget ->
call -> retry with backoff (honouring Retry-After) -> on persistent failure, next fallback.

Non-retryable errors (e.g. HTTP 400) surface immediately: they mean a bug, not bad luck.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass

from proviso.core.errors import (
    CassetteMiss,
    ProviderRejected,
    ProviderUnavailable,
    RateLimited,
    RetryableLLMError,
)
from proviso.llm.breaker import CircuitBreaker
from proviso.llm.cassette import CassetteMode, CassetteStore
from proviso.llm.providers import Provider
from proviso.llm.ratelimit import RateLimiter
from proviso.llm.types import ChatRequest, ChatResponse, split_model_ref

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4
    base_delay_s: float = 1.0
    max_delay_s: float = 30.0

    def backoff(self, attempt: int, rng: random.Random) -> float:
        """Exponential backoff with jitter, between 50% and 100% of the nominal delay."""
        nominal = min(self.max_delay_s, self.base_delay_s * 2.0 ** (attempt - 1))
        return float(nominal * (0.5 + rng.random() / 2))


class LLMGateway:
    def __init__(
        self,
        providers: Mapping[str, Provider],
        *,
        cassettes: CassetteStore | None = None,
        limiter: RateLimiter | None = None,
        breaker: CircuitBreaker | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._providers = dict(providers)
        self._cassettes = cassettes
        self._limiter = limiter
        self._breaker = breaker
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._rejected: set[str] = set()  # bad key or unknown model: not retried this process

    @property
    def configured_providers(self) -> list[str]:
        return sorted(self._providers)

    @property
    def limiter(self) -> RateLimiter | None:
        return self._limiter

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()

    async def chat(self, request: ChatRequest, *, fallbacks: Sequence[str] = ()) -> ChatResponse:
        candidates = [
            (ref, request if ref == request.model else request.model_copy(update={"model": ref}))
            for ref in dict.fromkeys([request.model, *fallbacks])
        ]
        if self._cassettes is not None:
            # A recording from any candidate replays, so a run served by a fallback model
            # reproduces offline exactly, without first trying the primary live.
            for _, candidate in candidates:
                recorded = self._cassettes.find(candidate)
                if recorded is not None:
                    return recorded
            if self._cassettes.mode is CassetteMode.REPLAY:
                raise CassetteMiss(
                    f"no recording for {request.model} or its fallbacks "
                    f"({request.cache_key()[:12]})"
                )
        failures: list[str] = []
        for model_ref, candidate in candidates:
            if model_ref in self._rejected:
                failures.append(f"{model_ref}: rejected earlier (bad key or unknown model)")
                continue
            try:
                response = await self._call(model_ref, candidate)
            except RetryableLLMError as exc:
                if isinstance(exc, ProviderRejected):
                    self._rejected.add(model_ref)
                log.warning("model %s unavailable: %s", model_ref, exc)
                failures.append(f"{model_ref}: {exc}")
                continue
            if self._cassettes is not None:
                self._cassettes.save(candidate, response)
            return response
        raise ProviderUnavailable("all candidate models failed: " + " | ".join(failures))

    async def _call(self, model_ref: str, request: ChatRequest) -> ChatResponse:
        provider_name, model_id = split_model_ref(model_ref)
        provider = self._providers.get(provider_name)
        if provider is None:
            raise ProviderUnavailable(f"provider '{provider_name}' is not configured (no API key)")
        if self._breaker is not None and not self._breaker.allow(model_ref):
            raise ProviderUnavailable("circuit open after repeated failures")

        attempt = 0
        while True:
            attempt += 1
            if self._limiter is not None:
                await self._limiter.acquire(model_ref)  # BudgetExceeded -> caller falls back
            try:
                response = await provider.complete(model_id, request)
            except (RateLimited, ProviderUnavailable) as exc:
                if isinstance(exc, ProviderUnavailable) and self._breaker is not None:
                    self._breaker.record_failure(model_ref)
                if attempt >= self._retry.max_attempts:
                    raise
                if isinstance(exc, RateLimited) and exc.retry_after is not None:
                    delay = exc.retry_after
                else:
                    delay = self._retry.backoff(attempt, self._rng)
                if delay > self._retry.max_delay_s:
                    raise  # e.g. a daily quota reset hours away: fall back instead of blocking
                log.info("retrying %s in %.1fs after: %s", model_ref, delay, exc)
                await self._sleep(delay)
                continue
            if self._breaker is not None:
                self._breaker.record_success(model_ref)
            return response.model_copy(update={"model": model_ref})
