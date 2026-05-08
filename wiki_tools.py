import base64
import re
import time
import traceback
from index_wiki import chunk_text
import wiki_api
from config import TOP_K_WIKI, TOP_K_VECTOR
from embeddings import embedder
from vector_store import vector_store

BASE_WIKI_URL = "https://wiki.yandex.ru"

def _normalize_url(url: str) -> str:
    """Приводит относительные URL к абсолютным."""
    if url.startswith("/"):
        return BASE_WIKI_URL + url
    return url

def _extract_snippet(text: str, max_length: int = 300) -> str:
    """Извлекает чистый текст до max_length символов."""
    # Удаляем лишние пробелы и обрезаем
    clean = re.sub(r'\s+', ' ', text).strip()
    if len(clean) <= max_length:
        return clean
    return clean[:max_length] + "..."

def wiki_keyword_search(query: str, top_k: int = TOP_K_WIKI):
    """Точный поиск по ключевым словам."""
    try:
        raw_results = wiki_api.search(query, page_size=top_k)
    except Exception as e:
        print(traceback.format_exc())
        return {"error": f"Ошибка поиска в вики: {e}"}

    formatted = []
    for item in raw_results:
        # Пропускаем файлы без текстового содержимого или обрабатываем отдельно
        if item.get("type") == "file":
            # Проверяем, можно ли декодировать base64 (если это текстовый файл)
            body = item.get("body", "")
            snippet = "[Файл: содержимое может быть не текстовым]"
            # Попробуем декодировать первые 200 символов как текст для превью
            try:
                decoded_bytes = base64.b64decode(body)
                decoded_text = decoded_bytes.decode('utf-8', errors='ignore')
                snippet = _extract_snippet(decoded_text)
            except Exception:
                pass
        else:
            body = item.get("body", "")
            snippet = _extract_snippet(body)

        formatted.append({
            "title": item.get("title", "Без названия"),
            "url": _normalize_url(item.get("url", "")),
            "snippet": snippet,
            "type": item.get("type"),
            "slug": item.get("slug")  # может пригодиться для get_full_page
        })
    return formatted

def vector_semantic_search(query: str, top_k: int = TOP_K_VECTOR):
    if vector_store.count() == 0:
        return {"error": "Векторный индекс пуст. Выполните индексацию."}
    q_vec = embedder.encode_query(query)   # уже список float
    results = vector_store.search(q_vec, top_k)
    return results

def get_full_page(url: str):
    """
    Получает полный текст страницы по URL или slug.
    Ожидается, что wiki_module имеет метод get_page(slug) или get_page_by_url(url).
    Если нет — адаптируйте под свой API.
    """
    print(f"Вызван инструмент get_full_page с url_or_slug={url}")
    try:
        if url.startswith("http"):
            slug = url.replace(BASE_WIKI_URL, "").lstrip("/")
        else:
            slug = url.lstrip("/")
        page = wiki_api.fetch_page(url)   # должно вернуть объект с title, body, url
        return {
            "title": page["title"],
            "url": _normalize_url(page["url"]),
            "full_markdown": page["body"]
        }
    except AttributeError:
        return {"error": "Метод get_page не реализован в wiki_module. Необходимо добавить."}
    except Exception as e:
        return {"error": f"Не удалось загрузить страницу: {e}"}

def lazy_index_page(url_or_slug: str, force_update: bool = False):
    url = _normalize_url(url_or_slug) if url_or_slug.startswith("/") else url_or_slug
    if not force_update and vector_store.page_indexed(url):
        return False

    full_page = get_full_page(url_or_slug)
    if "error" in full_page:
        print(f"Ошибка загрузки страницы {url}: {full_page['error']}")
        return False

    text = full_page.get("full_markdown", "")
    if not text:
        return False

    if vector_store.page_indexed(url):
        vector_store.remove_page(url)

    chunks = chunk_text(text)
    passages = [f"passage: {chunk}" for chunk in chunks]  # префикс для bge-m3
    embs = embedder.encode_passages(passages)  # список списков float

    batch = []
    for i, chunk in enumerate(chunks):
        batch.append({
            "id": f"{full_page.get('title', 'page')}_{i}_{int(time.time())}",
            "text": passages[i],           # сохраняем текст с префиксом
            "metadata": {
                "title": full_page.get("title", ""),
                "source_url": url,
                "chunk_index": i
            },
            "embedding": embs[i]
        })
    vector_store.add_chunks(batch)
    return True

# Маппинг имён инструментов к функциям
TOOLS_MAP = {
    "wiki_keyword_search": wiki_keyword_search,
    "vector_semantic_search": vector_semantic_search,
    "get_full_page": get_full_page
}