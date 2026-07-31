from typing import Optional

from .base import BaseLLMProvider
from .groq_provider import GroqProvider
from .openai_provider import OpenAIProvider
from .ollama_provider import OllamaProvider
from config import get_settings

settings = get_settings()

def get_llm_provider() -> BaseLLMProvider:
    """
    Factory to get the active LLM provider based on config.
    """
    provider_type = settings.ACTIVE_LLM_PROVIDER.lower()
    
    if provider_type == "groq":
        return GroqProvider()
    elif provider_type == "openai":
        return OpenAIProvider()
    elif provider_type == "ollama":
        return OllamaProvider()
    else:
        raise ValueError(f"Unknown LLM provider: {provider_type}")
