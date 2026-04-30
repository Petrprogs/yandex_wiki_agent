import chromadb
from chromadb.config import Settings
from config import CHROMA_PERSIST_DIR, COLLECTION_NAME

class VectorStore:
    def __init__(self):
        self.client = chromadb.PersistentClient(
            path=CHROMA_PERSIST_DIR,
            settings=Settings(anonymized_telemetry=False)
        )
        self.collection = self.client.get_or_create_collection(
            name=COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"}
        )
        self._cached_count = None  # ✅ кеш количества документов

    def add_chunks(self, chunks):
        """
        chunks: список dict с ключами:
            id, text, metadata, embedding (list[float])
        """
        ids = [c["id"] for c in chunks]
        documents = [c["text"] for c in chunks]
        metadatas = [c["metadata"] for c in chunks]
        embeddings = [c["embedding"] for c in chunks]
        self.collection.add(
            ids=ids,
            documents=documents,
            metadatas=metadatas,
            embeddings=embeddings
        )
        self._cached_count = None  # ✅ инвалидируем кеш при добавлении

    def search(self, query_embedding, top_k):
        """
        query_embedding: список float одномерный
        ✅ Добавлена предварительная проверка на пустоту коллекции
        """
        if self.count() == 0:
            return []
            
        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k
        )
        output = []
        for i in range(len(results["ids"][0])):
            output.append({
                "text": results["documents"][0][i],
                "source_title": results["metadatas"][0][i].get("title", ""),
                "source_url": results["metadatas"][0][i].get("source_url", ""),
                "score": 1 - results["distances"][0][i]
            })
        return output

    def page_indexed(self, page_url: str) -> bool:
        result = self.collection.get(
            where={"source_url": page_url},
            limit=1
        )
        return len(result["ids"]) > 0

    def remove_page(self, page_url: str):
        self.collection.delete(where={"source_url": page_url})
        self._cached_count = None  # ✅ инвалидируем кеш при удалении

    def count(self):
        """✅ Кешированное количество документов для избежания лишних запросов."""
        if self._cached_count is None:
            self._cached_count = self.collection.count()
        return self._cached_count

vector_store = VectorStore()