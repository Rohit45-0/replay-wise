from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded only from the process environment or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="REPLYWISE_",
        extra="ignore",
    )

    environment: str = "development"
    database_url: str = "sqlite:///./replywise-dev.sqlite3"
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]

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

