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

# Настройте логгер для этого модуля
logger = logging.getLogger(__name__)

DEBUG_MODE = os.getenv("DEBUG_MODE", "false").lower() == "true"

def search(query, page_id=1, page_size=10, order_by="relevancy", highlight=False) -> List:
    logger.info(f"Search query='{query}', page_size={page_size}")
    payload = {
        "query": query,
        "page_id": page_id,
        "page_size": page_size,
        "order_by": order_by,
        "highlight": highlight,
    }
    r = curl_cffi.post(
        "https://wiki.yandex.ru/.gateway/root/wiki/search",
        json=payload,
        headers=YandexWikiHeaders().get_headers(),
    )
    # Не выводим в stdout, только в лог (stderr) при необходимости
    logger.debug(r.text)   # можно убрать, если не нужно
    data = r.json()
    pages = [item for item in data["results"] if item["type"] == "page"]
    logger.info(f"Получено {len(pages)} статей")
    for d in data["results"]:
        if "body" in d:
            d.pop("body")
    return data["results"]

def fetch_page(url) -> str:
    logger.info(f"Fetching {url}")
    if url.startswith("/"):
        url = "https://wiki.yandex.ru/" + url
    if "download=1" in url:
        logger.info("File detected, skip")
        url = url.split("/.files")[0]
        logger.info(f"Splitted url to {url}")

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
    title = soup.find("title").text if soup.find("title") else "Без названия"

    if script:
        logger.info("Article loaded from wiki")
        cleaned_json = script[-1].text.replace("window.__DATA__ = ", "")[:-1]
        script_json = json.loads(cleaned_json)

        if DEBUG_MODE:
            open("temp.json", "w").write(json.dumps(script_json, indent=4))

        current_page = script_json["preloadedState"]["pages"]["current"]
        md = script_json["preloadedState"]["pages"]["entities"][current_page]["content"]
        md = convert_yfm_to_gfm(md)
        open(title, "w").write(md)
        return md

    return ""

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
