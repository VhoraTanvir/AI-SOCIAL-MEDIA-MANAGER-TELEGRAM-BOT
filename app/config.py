from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    admin_telegram_ids: str = ""  # comma-separated; parsed by .admin_ids
    telegram_webhook_url: str = ""
    telegram_webhook_secret: str = ""

    database_url: str = "sqlite+aiosqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"
    encryption_key: str = ""

    openai_api_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""

    @property
    def admin_ids(self) -> list[int]:
        return [int(x) for x in self.admin_telegram_ids.replace(" ", "").split(",") if x]


@lru_cache
def get_settings() -> Settings:
    return Settings()
