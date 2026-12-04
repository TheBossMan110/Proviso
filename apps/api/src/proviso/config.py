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
    proviso_router_fallbacks: list[str] = Field(
        default_factory=lambda: [
            "cerebras:gpt-oss-120b",
            "gemini:gemini-flash-lite-latest",
            "gemini:gemini-3.5-flash-lite",
        ]
    )
    proviso_synth_fallbacks: list[str] = Field(
        default_factory=lambda: [
            "cerebras:gpt-oss-120b",
            "gemini:gemini-3-flash-preview",
            "gemini:gemini-flash-latest",
            "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
        ]
    )
    # Live serving only: recorded reference runs use the agent model alone.
    proviso_agent_fallbacks: list[str] = Field(
        default_factory=lambda: ["gemini:gemini-3.5-flash-lite", "gemini:gemini-3-flash-preview"]
    )
    proviso_skills_dir: Path = Path("skills")
    # `proviso compile --no-policy` output: shown in the UI, never deployed.
    proviso_ablation_dir: Path = Path("ablations/no-policy")

    proviso_data_dir: Path = Path(".proviso")
    proviso_cassette_dir: Path = Path("cassettes")
    proviso_cassette_mode: CassetteMode = CassetteMode.AUTO
    proviso_limits: dict[str, dict[str, int]] = Field(default_factory=dict)

    # --- the web service -------------------------------------------------------------------
    proviso_database_url: str = "sqlite+aiosqlite:///.proviso/proviso.db"
    proviso_jwt_secret: SecretStr | None = None  # required in production
    proviso_api_url: str = "http://localhost:8000"  # public URL of this API (OAuth callback)
    proviso_web_url: str = "http://localhost:3000"  # the frontend, for redirects and CORS
    proviso_cors_origins: list[str] = Field(default_factory=list)  # extra allowed origins
    proviso_demo_logins: bool = True  # one-click demo personas
    proviso_world_seed: int = 7
    # The live world has already-refunded orders, which never appear in the recorded runs.
    proviso_prior_refund_rate: float = 0.2
    proviso_requests_per_minute: int = 8  # per user
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    proviso_operator_logins: list[str] = Field(default_factory=list)  # GitHub logins
    resend_api_key: SecretStr | None = None
    proviso_email_from: str = "Northwind via Proviso <onboarding@resend.dev>"
    # Deliver demo-persona emails (whose addresses are fake) to this inbox instead.
    proviso_email_redirect: str | None = None

    def api_key(self, provider: str) -> str | None:
        secret = getattr(self, f"{provider}_api_key", None)
        if not isinstance(secret, SecretStr):
            return None
        value = secret.get_secret_value().strip()
        return value or None
