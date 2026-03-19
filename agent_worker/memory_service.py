import logging
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)


class MemoryService:
    def __init__(self):
        self.memory_store = {}

    async def search(
        self, query: str, top_k: int = 5, filters: Optional[Dict[str, str]] = None
    ) -> List[Dict]:
        results = []

        for mem_id, mem_data in self.memory_store.items():
            if filters:
                match = True
                for key, value in filters.items():
                    if mem_data.get("metadata", {}).get(key) != value:
                        match = False
                        break
                if not match:
                    continue

            similarity = self._compute_similarity(query, mem_data.get("content", ""))
            results.append(
                {
                    "id": mem_id,
                    "content": mem_data.get("content", ""),
                    "similarity_score": similarity,
                    "metadata": mem_data.get("metadata", {}),
                }
            )

        results.sort(key=lambda x: x["similarity_score"], reverse=True)
        return results[:top_k]

    def _compute_similarity(self, query: str, content: str) -> float:
        query_lower = query.lower()
        content_lower = content.lower()

        query_words = set(query_lower.split())
        content_words = set(content_lower.split())

        if not query_words or not content_words:
            return 0.0

        intersection = query_words & content_words
        union = query_words | content_words

        return len(intersection) / len(union) if union else 0.0

    async def store(self, mem_id: str, content: str, metadata: Optional[Dict] = None):
        self.memory_store[mem_id] = {"content": content, "metadata": metadata or {}}
        logger.info(f"Stored memory: {mem_id}")

    async def delete(self, mem_id: str):
        if mem_id in self.memory_store:
            del self.memory_store[mem_id]
            logger.info(f"Deleted memory: {mem_id}")
