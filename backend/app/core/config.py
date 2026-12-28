"""Application settings, loaded from environment variables (see .env.example).

Secrets are typed as SecretStr so they never appear in reprs or logs.
"""

from functools import lru_cache
from typing import Annotated, Literal

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # The app connects as a non-owner role so PostgreSQL row-level security applies.
    database_url: str = "postgresql+asyncpg://jobhunter_app:jobhunter_app@localhost:5432/jobhunter"
    # Migrations run as the schema owner.
    migration_database_url: str = (
        "postgresql+psycopg://jobhunter:jobhunter@localhost:5432/jobhunter"
    )

    jwt_secret: SecretStr = Field(..., min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    cookie_secure: bool = True

    # Comma-separated Fernet keys; the first encrypts, all decrypt (supports rotation).
    encryption_keys: SecretStr

    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./data/uploads"
    s3_endpoint_url: str | None = None
    s3_bucket: str = "jobhunter-documents"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None
    s3_region: str = "us-east-1"

    redis_url: str = "redis://localhost:6379/0"
    celery_eager: bool = False  # run tasks inline (tests, simple local runs)
    checkpoint_backend: Literal["postgres", "memory"] = "postgres"

    # Job discovery
    discovery_interval_minutes: int = 45
    enabled_sources: Annotated[list[str], NoDecode] = ["greenhouse", "lever", "ashby",
                                                       "smartrecruiters", "workable", "adzuna"]
    adzuna_app_id: str = ""
    adzuna_app_key: SecretStr = SecretStr("")
    adzuna_country: str = "us"
    # TheirStack: one credit per job returned; the free plan has 350 a month.
    theirstack_api_key: SecretStr = SecretStr("")
    theirstack_monthly_credits: int = 300
    theirstack_min_interval_hours: float = 6.0
    theirstack_state_path: str = "./data/theirstack.json"
    mock_ats_base_url: str = "http://localhost:8100"

    # LLM (OpenAI). Without a key, agents use their deterministic paths only.
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6.2-sol"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2

    # Browser automation. Live navigation and submission to real employer sites stay OFF
    # until explicitly enabled; until then only the hosts below (the mock ATS) are reachable.
    live_submission_enabled: bool = False
    submission_allowed_hosts: Annotated[list[str], NoDecode] = [
        "localhost", "127.0.0.1", "mock-ats", "mock-ats.test"]
    browser_executable_path: str | None = None  # e.g. /usr/bin/google-chrome; else bundled
    browser_headless: bool = True
    browser_slow_mo_ms: int = Field(default=0, ge=0, le=5000)  # pause between actions (demos)
    browser_timeout_seconds: float = 20.0
    submit_timeout_seconds: float = 120.0  # covers slow confirmation pages

    # Email notifications (optional). Without SMTP_HOST, notifications stay in the app.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = "Job-Hunter <no-reply@localhost>"
    smtp_starttls: bool = True
    app_base_url: str = "http://localhost:3000"  # links in emails

    # Background work and recovery
    recovery_interval_minutes: int = 5
    worker_heartbeat_seconds: int = 60
    login_max_failures: int = 5
    login_window_minutes: int = 15
    rate_limit_backend: Literal["redis", "memory"] = "redis"

    max_upload_bytes: int = 10 * 1024 * 1024
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    @field_validator("jwt_secret")
    @classmethod
    def _real_jwt_secret(cls, v: SecretStr) -> SecretStr:
        if v.get_secret_value().startswith("change-me"):
            raise ValueError("JWT_SECRET is still the placeholder from .env.example. Generate "
                             "one with: openssl rand -base64 48")
        return v

    @field_validator("encryption_keys")
    @classmethod
    def _valid_encryption_keys(cls, v: SecretStr) -> SecretStr:
        """Checked at startup: a bad key used to pass here and then fail the first upload
        with a 500."""
        keys = [k.strip() for k in v.get_secret_value().split(",") if k.strip()]
        if not keys:
            raise ValueError("ENCRYPTION_KEYS is empty")
        for key in keys:
            try:
                Fernet(key.encode())
            except ValueError:
                raise ValueError(
                    "ENCRYPTION_KEYS must be Fernet keys (32 url-safe base64 bytes). Generate "
                    "one with: openssl rand -base64 32 | tr '+/' '-_'") from None
        return v

    @field_validator("cors_origins", "enabled_sources", "submission_allowed_hosts", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
