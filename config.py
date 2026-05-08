
# Модели
#OLLAMA_MODEL = "qwen3.5:2b"  # генеративная модель
OLLAMA_MODEL = "ministral-3:3b"
EMBEDDING_MODEL = "qwen3-embedding:4b"  # для векторов
STREAM = True  # потоковая передача ответов от ollama

# Реранкер
RERANKER_TYPE = "local_cross_encoder"  # 'local_cross_encoder' или 'fastapi_server'
RERANKER_MODEL = "Qwen/Qwen3-Reranker-4B"  # для локального варианта
RERANKER_SERVER_URL = "http://localhost:8001/rerank"  # для fastapi варианта

# Векторное хранилище
CHROMA_PERSIST_DIR = "./chroma_db"
COLLECTION_NAME = "wiki_chunks"

# Параметры чанкинга
CHUNK_SIZE = 500  # слов
CHUNK_OVERLAP = 50


# Поиск
TOP_K_WIKI = 5  # результатов от ключевого поиска
TOP_K_VECTOR = 10  # чанков от семантического поиска
TOP_K_FINAL = 10

# Агент
MAX_ROUNDS = 5  # макс. число вызовов инструментов
