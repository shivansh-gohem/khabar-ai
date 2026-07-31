import asyncio
import groq
import logging

from .base import BaseLLMProvider
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

class GroqProvider(BaseLLMProvider):
    def __init__(self, model_name: str = "llama-3.3-70b-versatile"):
        self.model_name = model_name
        self.client = groq.Groq(api_key=settings.GROQ_API_KEY)
        
    async def generate(self, system_prompt: str, user_prompt: str, temperature: float = 0.3, max_tokens: int = 3000) -> str:
        response = await asyncio.wait_for(
            asyncio.to_thread(
                self.client.chat.completions.create,
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
            ),
            timeout=60,
        )
        return response.choices[0].message.content.strip()
