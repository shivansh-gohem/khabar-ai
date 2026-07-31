import logging
from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

class EmbeddingsManager:
    """Handles generating embeddings using sentence-transformers."""
    
    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        logger.info(f"Loading embedding model: {model_name}")
        self.model = SentenceTransformer(model_name)
    
    def get_embedding(self, text: str) -> list[float]:
        """Convert a text string into an embedding vector."""
        return self.model.encode(text).tolist()

    def get_embeddings(self, texts: list[str]) -> list[list[float]]:
        """Batch convert text strings into embedding vectors."""
        embeddings = self.model.encode(texts)
        return embeddings.tolist()
