from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False)

    DATABASE_URL: str = "sqlite+aiosqlite:///filo.db"
    ANTHROPIC_API_KEY: str = ""
    BROKER_HOST: str = "0.0.0.0"
    BROKER_PORT: int = 8700
    LOG_LEVEL: str = "info"
    GROQ_API_KEY: str = ""
    LITELLM_MODEL: str = "claude-opus-4-6"
    FILO_AUTH_DISABLED: bool = True  # disable for local dev; set False to require API keys


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    """Force re-read of settings (used in tests that patch env vars)."""
    global _settings
    _settings = None
