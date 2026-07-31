import uuid
import logging
from qdrant_client import QdrantClient
from qdrant_client.http.models import Distance, VectorParams, PointStruct

from llm.embeddings import EmbeddingsManager

logger = logging.getLogger(__name__)

class RAGSystem:
    """Retrieval-Augmented Generation system using Qdrant."""
    
    def __init__(self, collection_name: str = "khabar_news", db_path: str = "./qdrant_data"):
        self.collection_name = collection_name
        self.client = QdrantClient(path=db_path)
        self.embedder = EmbeddingsManager()
        self._ensure_collection()

    def _ensure_collection(self):
        """Ensure the Qdrant collection exists."""
        collections = self.client.get_collections().collections
        if not any(c.name == self.collection_name for c in collections):
            logger.info(f"Creating Qdrant collection '{self.collection_name}'")
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=384, distance=Distance.COSINE),
            )

    def ingest_articles(self, articles: list[dict]):
        """Embed and store articles in Qdrant."""
        if not articles:
            return

        points = []
        for a in articles:
            # Combine title and description for embedding
            title = a.get("title", "")
            desc = a.get("description", "")
            text = f"{title}. {desc}"
            
            vector = self.embedder.get_embedding(text)
            
            payload = {
                "title": title,
                "description": desc,
                "source": a.get("source", ""),
                "pub_date": a.get("pub_date", "")
            }
            
            points.append(
                PointStruct(
                    id=str(uuid.uuid4()),
                    vector=vector,
                    payload=payload
                )
            )
            
        if points:
            self.client.upsert(
                collection_name=self.collection_name,
                points=points
            )
            logger.info(f"Ingested {len(points)} articles into RAG system.")

    def search(self, query: str, limit: int = 3) -> list[dict]:
        """Search for the most relevant articles."""
        vector = self.embedder.get_embedding(query)
        hits = self.client.search(
            collection_name=self.collection_name,
            query_vector=vector,
            limit=limit
        )
        return [hit.payload for hit in hits]
