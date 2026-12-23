from functools import lru_cache
from typing import Annotated, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded only from the process environment or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="REPLYWISE_",
        extra="ignore",
    )

    environment: Literal["development", "test", "staging", "production"] = "production"
    database_url: str = "sqlite:///./replywise-dev.sqlite3"
    cors_origins: Annotated[list[str], NoDecode] = []
    public_url: str = "http://127.0.0.1:8000"
    region: str = "us-east-1"
    cognito_client: str = ""
    cognito_pool: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    calendar_enabled: bool = False
    microsoft_id: str = ""
    microsoft_secret: str = ""
    vault_key: str = ""
    model: str = ""
    stripe_key: str = ""
    stripe_price: str = ""
    stripe_webhook: str = ""
    support_email: str = ""
    enterprise_topic: str = ""
    trial_days: int = 14
    allow_dev_routes: bool = False

    @property
    def secure_cookies(self) -> bool:
        return self.environment in {"production", "staging"} or self.public_url.startswith("https://")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def creates_schema_on_start(self) -> bool:
        return self.environment.lower() in {"development", "test"}


@lru_cache
def get_settings() -> Settings:
    return Settings()

