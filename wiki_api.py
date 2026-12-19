import json
import os
import re
import logging
from typing import Dict, List, Optional

import curl_cffi
from bs4 import BeautifulSoup
from html_to_markdown import convert

from yandex_auth import YandexWikiHeaders
from yfm_converter import convert_yfm_to_gfm
from wiki_worker import get_bridge

# Настройте логгер для этого модуля
logger = logging.getLogger(__name__)

DEBUG_MODE = os.getenv("DEBUG_MODE", "false").lower() == "true"

# Транспорт: "worker" — запросы выполняет браузерное расширение в живом
# браузере пользователя (см. wiki_worker.py / extension/); "playwright" —
# прежний путь через захваченные заголовки + curl_cffi.
def _transport() -> str:
    return os.getenv("WIKI_TRANSPORT", "worker").lower()

VALID_ORDER_BY = ("relevancy", "modified_date", "creation_date")

def search(
    query,
    page_id=1,
    page_size=10,
    order_by="relevancy",
    highlight=False,
    cluster=None,
) -> List:
    logger.info(f"Search query='{query}', page_size={page_size}")
    if order_by not in VALID_ORDER_BY:
        raise ValueError(f"order_by must be one of {list(VALID_ORDER_BY)}, got {order_by!r}")

    filters = {"type": "page", "show_obsolete": False}
    if cluster:
        filters["cluster"] = cluster

    payload = {
        "query": query,
        "page_id": page_id,
        "page_size": page_size,
        "order_by": order_by,
        "highlight": highlight,
        "filters": filters,
    }
    if _transport() == "worker":
        data = get_bridge().call_sync("wiki_search", payload)
    else:
        r = curl_cffi.post(
            "https://wiki.yandex.ru/.gateway/root/wiki/search",
            json=payload,
            headers=YandexWikiHeaders().get_headers(),
        )
        # Не выводим в stdout, только в лог (stderr) при необходимости
        logger.debug(r.text)   # можно убрать, если не нужно
        data = r.json()
    results_raw = data.get("results") if isinstance(data, dict) else None
    if results_raw is None:
        raise RuntimeError(f"Gateway не вернул results: {str(data)[:300]}")
    pages = [item for item in results_raw if item.get("type") == "page"]
    logger.info(f"Получено {len(pages)} статей")
    for d in pages:
        if "body" in d:
            d.pop("body")
    return pages

def _absolute_url(url) -> str:
    if url.startswith("/"):
        url = "https://wiki.yandex.ru" + url
    elif url.startswith("homepage"):
        url = "https://wiki.yandex.ru/" + url
    if "download=1" in url:
        logger.info("File detected, skip")
        url = url.split("/.files")[0]
        logger.info(f"Splitted url to {url}")
    return url


def fetch_page(url) -> str:
    logger.info(f"Fetching {url}")
    url = _absolute_url(url)

    if _transport() == "worker":
        # Расширение само открывает страницу в фоновой вкладке и возвращает
        # title/content из window.__DATA__ — заголовки/куки трогать не нужно.
        data = get_bridge().call_sync("wiki_fetch_page", {"url": url}) or {}
        md = convert_yfm_to_gfm(data.get("content") or "")
        if not md.strip():
            raise RuntimeError(f"Пустое содержимое страницы {url} (расширение не нашло контент)")
        return _prepend_title(md, data.get("title") or "")

    r = curl_cffi.get(
        url,
        headers=YandexWikiHeaders().get_headers(),
        impersonate="chrome",
        allow_redirects=True
    )
    soup = BeautifulSoup(r.text)

    if DEBUG_MODE:
        open("html", "w").write(r.text)

    script = soup.select('script:-soup-contains("window.__DATA__")')

    if script:
        logger.info("Article loaded from wiki")
        cleaned_json = script[-1].text.replace("window.__DATA__ = ", "")[:-1]
        script_json = json.loads(cleaned_json)

        if DEBUG_MODE:
            open("temp.json", "w").write(json.dumps(script_json, indent=4))

        current_page = script_json["preloadedState"]["pages"]["current"]
        entity = script_json["preloadedState"]["pages"]["entities"][current_page]
        page_title = entity.get("title", "").strip()
        md = entity.get("content") or ""
        md = convert_yfm_to_gfm(md)
        return _prepend_title(md, page_title)

    return ""


def _prepend_title(md: str, page_title: str) -> str:
    """Prepend the page title as an h1 heading.

    Yandex Wiki stores the page title separately from the body content, so the
    converted markdown would otherwise lose the first-level heading. If the
    body already starts with an h1 it is left untouched.
    """
    page_title = (page_title or "").strip()
    if not page_title:
        return md
    if re.match(r"^#\s", md.lstrip()):
        return md
    return "# {}\n\n{}".format(page_title, md)

# ========== ПАРСИНГ ОГЛАВЛЕНИЯ ==========
def parse_headings(md: str) -> List[Dict[str, any]]:
    """
    Извлекает все заголовки Markdown (уровни 1–6) и возвращает список
    с уровнем и текстом заголовка.
    """
    headings = []
    for line in md.splitlines():
        match = re.match(r'^(#{1,6})\s+(.*)$', line)
        if match:
            level = len(match.group(1))
            title = match.group(2).strip()
            headings.append({'level': level, 'title': title})
    return headings

# ========== ИЗВЛЕЧЕНИЕ РАЗДЕЛА ПО ЗАГОЛОВКУ ==========
def get_section_by_title(md: str, title: str, fuzzy: bool = True) -> Optional[str]:
    """
    Ищет первый заголовок, содержащий (если fuzzy=True) или точно совпадающий
    (если fuzzy=False) с искомой строкой (регистронезависимо).
    Возвращает содержимое раздела: от найденного заголовка до следующего
    заголовка того же или более высокого уровня (т.е. с меньшим числом #).
    Если ничего не найдено, возвращает None.
    """
    lines = md.splitlines()
    start_idx = None
    found_level = None

    for i, line in enumerate(lines):
        match = re.match(r'^(#{1,6})\s+(.*)$', line)
        if match:
            level = len(match.group(1))
            heading_text = match.group(2).strip()
            if fuzzy:
                if title.lower() in heading_text.lower():
                    start_idx = i
                    found_level = level
                    break
            else:
                if heading_text.lower() == title.lower():
                    start_idx = i
                    found_level = level
                    break

    if start_idx is None:
        return None

    # Ищем конец раздела (следующий заголовок с уровнем <= found_level)
    end_idx = len(lines)
    for j in range(start_idx + 1, len(lines)):
        match = re.match(r'^(#{1,6})\s+(.*)$', lines[j])
        if match:
            next_level = len(match.group(1))
            if next_level <= found_level:
                end_idx = j
                break

    section = "\n".join(lines[start_idx:end_idx])
    return section
