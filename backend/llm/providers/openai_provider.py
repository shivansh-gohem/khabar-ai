import asyncio
import logging

from .base import BaseLLMProvider
from config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

class OpenAIProvider(BaseLLMProvider):
    def __init__(self, model_name: str = "gpt-4o-mini"):
        self.model_name = model_name
        
        # Delayed import so the package isn't strictly required if not used
        import openai 
        self.client = openai.AsyncOpenAI(api_key=settings.OPENAI_API_KEY)
        
    async def generate(self, system_prompt: str, user_prompt: str, temperature: float = 0.3, max_tokens: int = 3000) -> str:
        response = await asyncio.wait_for(
            self.client.chat.completions.create(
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
