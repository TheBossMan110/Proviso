"""Client-side rate limiting: requests per minute and a persisted daily budget per model.

Staying under the provider's limit is cheaper than hitting it: a 429 still counts against
most free-tier quotas.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from proviso.core.errors import BudgetExceeded


@dataclass(frozen=True)
class Limits:
    rpm: int | None = None
    rpd: int | None = None


# Per-model defaults by provider, set below the free-tier limits that third-party trackers
# reported in Nov 2026. Real limits vary by account and change often: check each provider's
# console and override with PROVISO_LIMITS.
DEFAULT_LIMITS: dict[str, Limits] = {
    "gemini": Limits(rpm=10, rpd=450),
    "groq": Limits(rpm=25, rpd=900),
    "openrouter": Limits(rpm=15, rpd=45),
    "cerebras": Limits(rpm=5, rpd=None),
}


def _utc_day() -> str:
    return datetime.now(UTC).date().isoformat()


class QuotaLedger:
    """Requests per model per UTC day, saved to disk so restarts don't forget.

    Providers reset at different times (Gemini at midnight Pacific), so UTC is an
    approximation; the defaults leave headroom for it.
    """

    def __init__(self, path: Path | None, *, day: Callable[[], str] = _utc_day) -> None:
        self._path = path
        self._day = day
        self._counts: dict[str, dict[str, int]] = self._load()

    def _load(self) -> dict[str, dict[str, int]]:
        if self._path is None or not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def count(self, model_ref: str) -> int:
        return self._counts.get(self._day(), {}).get(model_ref, 0)

    def snapshot(self) -> dict[str, int]:
        return dict(self._counts.get(self._day(), {}))

    def increment(self, model_ref: str) -> None:
        today = self._day()
        bucket = self._counts.get(today, {})
        bucket[model_ref] = bucket.get(model_ref, 0) + 1
        self._counts = {today: bucket}  # older days are no longer needed
        self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._counts, indent=2), encoding="utf-8")
        tmp.replace(self._path)


class RateLimiter:
    def __init__(
        self,
        limits: Mapping[str, Limits] | None = None,
        *,
        defaults: Mapping[str, Limits] = DEFAULT_LIMITS,
        ledger: QuotaLedger | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._limits = dict(limits or {})
        self._defaults = defaults
        self._ledger = ledger
        self._clock = clock
        self._sleep = sleep
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    @property
    def ledger(self) -> QuotaLedger | None:
        return self._ledger

    def limits_for(self, model_ref: str) -> Limits:
        if model_ref in self._limits:
            return self._limits[model_ref]
        provider = model_ref.partition(":")[0]
        return self._defaults.get(provider, Limits())

    async def acquire(self, model_ref: str) -> None:
        """Wait for a free per-minute slot; raise ``BudgetExceeded`` if today's budget is spent."""
        limits = self.limits_for(model_ref)
        async with self._locks[model_ref]:
            if (
                limits.rpd is not None
                and self._ledger is not None
                and self._ledger.count(model_ref) >= limits.rpd
            ):
                raise BudgetExceeded(f"{model_ref}: daily budget of {limits.rpd} requests used")
            if limits.rpm is not None:
                window = self._windows[model_ref]
                while True:
                    now = self._clock()
                    while window and now - window[0] >= 60.0:
                        window.popleft()
                    if len(window) < limits.rpm:
                        break
                    await self._sleep(60.0 - (now - window[0]))
                window.append(self._clock())
            if self._ledger is not None:
                self._ledger.increment(model_ref)
