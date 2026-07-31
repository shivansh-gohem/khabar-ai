import httpx
import logging
import asyncio

from .base import BaseLLMProvider
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

class OllamaProvider(BaseLLMProvider):
    def __init__(self, model_name: str = "llama3"):
        self.model_name = model_name
        self.base_url = settings.OLLAMA_BASE_URL.rstrip("/")
        
    async def generate(self, system_prompt: str, user_prompt: str, temperature: float = 0.3, max_tokens: int = 3000) -> str:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens
            }
        }
        
        async with httpx.AsyncClient() as client:
            try:
                response = await asyncio.wait_for(
                    client.post(url, json=payload, timeout=60.0),
                    timeout=65
                )
                response.raise_for_status()
                data = response.json()
                return data.get("message", {}).get("content", "").strip()
            except Exception as e:
                logger.error(f"Ollama generation failed: {e}")
                raise
