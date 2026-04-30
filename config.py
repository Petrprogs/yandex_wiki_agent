
# Модели
OLLAMA_MODEL = "qwen2.5:3b"  # генеративная модель
EMBEDDING_MODEL = "bge-m3"  # для векторов

# Реранкер
RERANKER_TYPE = "local_cross_encoder"  # 'local_cross_encoder' или 'fastapi_server'
RERANKER_MODEL = "DiTy/cross-encoder-russian-msmarco"  # для локального варианта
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
TOP_K_FINAL = 3

# Агент
MAX_ROUNDS = 5  # макс. число вызовов инструментов
