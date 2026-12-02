"""Wire a gateway from settings: every provider with a key, recordings, limits, breaker."""

from __future__ import annotations

from proviso.config import Settings
from proviso.llm.breaker import CircuitBreaker
from proviso.llm.cassette import CassetteStore
from proviso.llm.gateway import LLMGateway
from proviso.llm.providers import PROVIDER_SPECS, OpenAICompatibleProvider, Provider
from proviso.llm.ratelimit import Limits, QuotaLedger, RateLimiter


def build_gateway(settings: Settings) -> LLMGateway:
    providers: dict[str, Provider] = {}
    for name, spec in PROVIDER_SPECS.items():
        key = settings.api_key(name)
        if key:
            providers[name] = OpenAICompatibleProvider(spec, key)
    limits = {ref: Limits(**values) for ref, values in settings.proviso_limits.items()}
    return LLMGateway(
        providers,
        cassettes=CassetteStore(settings.proviso_cassette_dir, settings.proviso_cassette_mode),
        limiter=RateLimiter(limits, ledger=QuotaLedger(settings.proviso_data_dir / "quota.json")),
        breaker=CircuitBreaker(),
    )
