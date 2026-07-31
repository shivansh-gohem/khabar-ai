from abc import ABC, abstractmethod

class BaseLLMProvider(ABC):
    """
    Abstract base class for all LLM providers.
    """
    
    @abstractmethod
    async def generate(self, system_prompt: str, user_prompt: str, temperature: float = 0.3, max_tokens: int = 3000) -> str:
        """
        Generate a text response from the LLM.
        
        Args:
            system_prompt: Instructions for the model behavior.
            user_prompt: The actual task or data for the model.
            temperature: Sampling temperature.
            max_tokens: Max output tokens.
            
        Returns:
            The generated text string.
        """
        pass
