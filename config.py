"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    """Central configuration for Khabar AI."""

    # Telegram
    TELEGRAM_TOKEN: str

    # Google Gemini (kept for backward compat, not used in main pipeline)
    GEMINI_API_KEY: str = ""

    # Groq (free, fast LLM inference — primary for script generation)
    GROQ_API_KEY: str

    # NewsData (free tier, 200 requests/day — primary for accurate news sourcing)
    NEWSDATA_API_KEY: str

    # Database
    DATABASE_URL: str  # e.g. postgresql+asyncpg://user:pass@host/db

    # Public URL for Telegram webhook (ngrok URL during dev)
    APP_URL: str

    # Delivery schedule
    DELIVERY_HOUR: int = 9
    DELIVERY_MINUTE: int = 0
    CACHE_GENERATION_HOUR: int = 8
    CACHE_GENERATION_MINUTE: int = 30

    # Audio
    AUDIO_DIR: str = "/tmp/khabar_audio"
    TTS_VOICE: str = "hi-IN-MadhurNeural"

    # Retry
    RETRY_DELAY_SECONDS: int = 300  # 5 minutes

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
