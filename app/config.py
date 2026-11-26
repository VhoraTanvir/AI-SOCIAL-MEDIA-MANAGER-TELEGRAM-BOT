from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_bot_token: str = ""
    admin_telegram_ids: str = ""  # comma-separated; parsed by .admin_ids
    telegram_webhook_url: str = ""
    telegram_webhook_secret: str = ""
    public_base_url: str = ""  # e.g. https://my-service.onrender.com (derived from webhook URL if empty)

    database_url: str = "sqlite+aiosqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"
    encryption_key: str = ""

    openai_api_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""

    default_timezone: str = "Asia/Kolkata"
    max_video_bytes: int = 2 * 1024**3
    storage_dir: str = "/tmp/smm-videos"
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "auto"

    @property
    def admin_ids(self) -> list[int]:
        return [int(x) for x in self.admin_telegram_ids.replace(" ", "").split(",") if x]

    @property
    def base_url(self) -> str:
        if self.public_base_url:
            return self.public_base_url.rstrip("/")
        return self.telegram_webhook_url.split("/webhook")[0].rstrip("/")

    @property
    def google_redirect_uri(self) -> str:
        return f"{self.base_url}/oauth/google/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
