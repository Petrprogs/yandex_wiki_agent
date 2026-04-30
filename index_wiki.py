import wiki_api
from config import CHUNK_SIZE, CHUNK_OVERLAP
from embeddings import embedder
from vector_store import vector_store

def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Разбивает текст на чанки заданного размера в словах."""
    words = text.split()
    chunks = []
    for i in range(0, len(words), chunk_size - overlap):
        chunk = " ".join(words[i:i + chunk_size])
        chunks.append(chunk)
    return chunks