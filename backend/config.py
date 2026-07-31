"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    """Central configuration for Khabar AI."""

    # Telegram
    TELEGRAM_TOKEN: str

    # Admin API Key for securing /admin endpoints
    ADMIN_API_KEY: str = "khabar_admin_secret"

    # Google Gemini (kept for backward compat, not used in main pipeline)
    GEMINI_API_KEY: str = ""

    # LLM Providers Configuration
    ACTIVE_LLM_PROVIDER: str = "groq" # groq, openai, ollama
    
    # Groq (free, fast LLM inference)
    GROQ_API_KEY: str = ""
    
    # OpenAI 
    OPENAI_API_KEY: str = ""
    
    # Ollama
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # NewsData (free tier, 200 requests/day)
    NEWSDATA_API_KEY: str

    # NewsAPI (optional, secondary source)
    NEWSAPI_KEY: str = ""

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
