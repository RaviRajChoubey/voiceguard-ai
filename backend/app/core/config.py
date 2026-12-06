"""Application configuration powered by Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.engines.invariant_engine.policy import (
    MANDATORY_INVARIANTS,
    default_enabled_invariants_dict,
    validate_enabled_invariants_map,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent
DEFAULT_SQLITE_PATH = (BACKEND_DIR / "voiceguard.db").as_posix()


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or repository .env file."""

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = Field(default="development")
    app_name: str = Field(default="VoiceGuard AI")
    app_version: str = Field(default="1.0.0")
    log_level: str = Field(default="INFO")

    # Database: PostgreSQL in production/Docker; canonical backend/voiceguard.db in local dev
    database_url: str = Field(default=f"sqlite:///{DEFAULT_SQLITE_PATH}")
    run_migrations_on_startup: bool = Field(default=True)

    # Redis & Celery
    redis_url: str = Field(default="redis://localhost:6379/0")
    celery_broker_url: str = Field(default="redis://localhost:6379/0")
    celery_result_backend: str = Field(default="redis://localhost:6379/1")
    celery_task_always_eager: bool = Field(default=True)

    # Distributed Rate Limiting & Proxy Trust
    rate_limit_backend: str = Field(default="auto")  # auto | redis | memory
    trusted_proxy_cidrs: str = Field(default="")
    rate_limit_redis_socket_timeout: float = Field(default=0.35, ge=0.05, le=5.0)
    rate_limit_redis_cooldown_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    rate_limit_fail_closed_buckets: str = Field(default="users_admin,policy_write,audit_verify")
    auth_failure_threshold: int = Field(default=5, ge=1, le=50)
    auth_failure_window_seconds: float = Field(default=60.0, ge=5.0)
    auth_lockout_seconds: float = Field(default=60.0, ge=5.0)

    # Optional LLM Provider (deterministic + semantic fallback runs if api_key is empty)
    llm_provider: str = Field(default="fallback")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="gpt-4o-mini")
    llm_base_url: str = Field(default="https://api.openai.com/v1")
    llm_timeout_seconds: float = Field(default=15.0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)

    # Safety & Scoring Policy Defaults
    default_escalation_risk_threshold: float = Field(default=80.0)
    default_max_financial_commitment_usd: float = Field(default=500.0)
    enabled_invariants: Optional[Dict[str, bool]] = Field(default=None)
    auto_seed_demo_data: bool = Field(default=True)

    # Security & CORS
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
    )
    auth_required: bool = Field(default=True)
    api_access_token: str = Field(default="")
    default_reviewer_id: str = Field(default="rev-secops-01")
    default_reviewer_name: str = Field(default="Principal Safety Reviewer")

    @field_validator("database_url")
    @classmethod
    def normalize_default_relative_sqlite_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned == "sqlite:///./voiceguard.db":
            return f"sqlite:///{DEFAULT_SQLITE_PATH}"
        return cleaned

    @field_validator("api_access_token")
    @classmethod
    def strip_api_access_token(cls, value: str) -> str:
        return (value or "").strip()

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [o.strip() for o in value.split(",") if o.strip()]
        for origin in origins:
            if origin == "*" or "*" in origin:
                raise ValueError(
                    "Wildcard '*' is not permitted in CORS_ORIGINS; specify explicit origin URLs."
                )
            if not (origin.startswith("http://") or origin.startswith("https://")):
                raise ValueError(
                    f"Invalid CORS origin '{origin}': must start with http:// or https://."
                )
        return ",".join(origins)

    @field_validator("enabled_invariants", mode="before")
    @classmethod
    def validate_global_enabled_invariants(cls, value: Any) -> Optional[Dict[str, bool]]:
        if value is None:
            return None
        return validate_enabled_invariants_map(value, require_all_mandatory=False)

    @model_validator(mode="after")
    def validate_production_constraints(self) -> "Settings":
        if self.is_production and self.database_url.startswith("sqlite"):
            raise ValueError(
                "SQLite database fallback is not allowed when ENVIRONMENT=production; configure PostgreSQL DATABASE_URL."
            )
        if self.is_production and self.is_auth_required and not self.api_access_token.strip():
            raise ValueError(
                "API_ACCESS_TOKEN must be configured when ENVIRONMENT=production."
            )
        return self

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def trusted_proxy_cidr_list(self) -> List[str]:
        return [c.strip() for c in self.trusted_proxy_cidrs.split(",") if c.strip()]

    @property
    def fail_closed_rate_limit_buckets(self) -> set[str]:
        return {b.strip() for b in self.rate_limit_fail_closed_buckets.split(",") if b.strip()}

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def is_auth_required(self) -> bool:
        return self.auth_required or self.is_production

    @property
    def mandatory_invariants(self):
        return MANDATORY_INVARIANTS

    @property
    def effective_default_invariants(self) -> Dict[str, bool]:
        merged = default_enabled_invariants_dict()
        if self.enabled_invariants:
            merged.update(self.enabled_invariants)
        for inv_id in MANDATORY_INVARIANTS:
            merged[inv_id] = True
        return merged

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
