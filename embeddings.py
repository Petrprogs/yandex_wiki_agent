import ollama
from config import EMBEDDING_MODEL
from functools import lru_cache
import hashlib

class Embedder:
    def __init__(self):
        self.model_name = EMBEDDING_MODEL
        self._embedding_cache = {}  # кеш для ускорения
        # Проверим наличие модели в Ollama (при первом использовании)
        try:
            ollama.embeddings(model=self.model_name, prompt="test")
        except Exception as e:
            print(e)
            raise RuntimeError(f"Модель эмбеддингов {self.model_name} не найдена в Ollama. Загрузите: ollama pull {self.model_name}")

    def _get_cache_key(self, text: str) -> str:
        """Генерирует ключ кеша для текста."""
        return hashlib.md5(text.encode()).hexdigest()

    def encode_query(self, text: str):
        """Эмбеддинг для поискового запроса (один текст) с кешем."""
        cache_key = self._get_cache_key(f"query: {text}")
        if cache_key in self._embedding_cache:
            return self._embedding_cache[cache_key]
        
        resp = ollama.embeddings(model=self.model_name, prompt=f"query: {text}")
        embedding = resp["embedding"]
        self._embedding_cache[cache_key] = embedding
        return embedding

    def encode_passages(self, texts: list[str]):
        """Эмбеддинги для набора документов (чанков) с кешем и батчингом."""
        embeddings = []
        uncached_texts = []
        uncached_indices = []
        
        # Первый проход: проверяем кеш
        for i, t in enumerate(texts):
            cache_key = self._get_cache_key(f"passage: {t}")
            if cache_key in self._embedding_cache:
                embeddings.append((i, self._embedding_cache[cache_key]))
            else:
                uncached_texts.append(t)
                uncached_indices.append(i)
        
        # Второй проход: кодируем некешированные тексты
        if uncached_texts:
            # Батчируем по 10 текстов за раз для оптимизации
            batch_size = 10
            for batch_start in range(0, len(uncached_texts), batch_size):
                batch_end = min(batch_start + batch_size, len(uncached_texts))
                batch = uncached_texts[batch_start:batch_end]
                batch_indices = uncached_indices[batch_start:batch_end]
                
                # Кодируем батч
                for t, idx in zip(batch, batch_indices):
                    resp = ollama.embeddings(model=self.model_name, prompt=f"passage: {t}")
                    embedding = resp["embedding"]
                    cache_key = self._get_cache_key(f"passage: {t}")
                    self._embedding_cache[cache_key] = embedding
                    embeddings.append((idx, embedding))
        
        # Сортируем по исходному порядку
        embeddings.sort(key=lambda x: x[0])
        return [emb for _, emb in embeddings]

embedder = Embedder()