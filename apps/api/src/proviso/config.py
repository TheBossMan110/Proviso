"""Settings, read from environment variables and an optional ``.env`` file."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from proviso.llm.cassette import CassetteMode


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    cerebras_api_key: SecretStr | None = None

    proviso_agent_model: str = "gemini:gemini-flash-lite-latest"
    proviso_router_model: str = "groq:openai/gpt-oss-20b"
    proviso_synth_model: str = "groq:openai/gpt-oss-120b"

    proviso_data_dir: Path = Path(".proviso")
    proviso_cassette_dir: Path = Path("cassettes")
    proviso_cassette_mode: CassetteMode = CassetteMode.AUTO
    proviso_limits: dict[str, dict[str, int]] = Field(default_factory=dict)

    def api_key(self, provider: str) -> str | None:
        secret = getattr(self, f"{provider}_api_key", None)
        if not isinstance(secret, SecretStr):
            return None
        value = secret.get_secret_value().strip()
        return value or None
