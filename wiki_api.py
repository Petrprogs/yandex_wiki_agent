import json
import os
import re

import curl_cffi
from bs4 import BeautifulSoup
from html_to_markdown import convert

from yandex_auth import YandexWikiHeaders

# Флаг для отладки (сохранять временные файлы)
DEBUG_MODE = os.getenv("DEBUG_MODE", "false").lower() == "true"

def search(query, page_id=1, page_size=10, order_by="relevancy", highlight=False):
    print(f"[WIKI API]: Вызван поиск query='{query}, page_size={page_size}'")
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
    print(r.text)
    data = r.json()
    print(f"[WIKI API]: получено {len([item for item in data["results"] if item["type"] == "page"])} статей")
    return data["results"]

def fetch_page(url):
    print(f"Fetching {url}")
    if url.startswith("/"):
        url = "https://wiki.yandex.ru/" + url
    if "download=1" in url:
        print("File detected, skip")
        url = url.split("/.files")[0]
        print(f"Splitted url to {url}")
    
    r = curl_cffi.get(
        url,
        headers=YandexWikiHeaders().get_headers(),
        impersonate="chrome",
        allow_redirects=True
    )
    soup = BeautifulSoup(r.text)
    
    # ✅ Отладочная запись только если включен DEBUG_MODE
    if DEBUG_MODE:
        open("html", "w").write(r.text)
    
    script = soup.select('script:-soup-contains("window.__DATA__")')
    title = soup.find("title").text if soup.find("title") else "Без названия"
    
    if script:
        print("Article loaded from wiki")
        cleaned_json = script[-1].text.replace("window.__DATA__ = ", "")[:-1]
        script_json = json.loads(cleaned_json)
        
        # ✅ Отладочная запись только если включен DEBUG_MODE
        if DEBUG_MODE:
            open("temp.json", "w").write(json.dumps(script_json, indent=4))
        
        current_page = script_json["preloadedState"]["pages"]["current"]
        md = convert(
            script_json["preloadedState"]["pages"]["entities"][current_page]["html"]
        )
        regex_html_img = re.compile(
            r"(!\[(.*?)\]\(data:image\/[a-zA-Z\+]*;\w*,([a-zA-Z0-9+\/=_]+)\))",
            flags=re.MULTILINE | re.UNICODE,
        )
        regex_md_img = re.compile(
            r"(!\[(.*?)\]\([a-zA-Z0-9+\/=_\-\.]+\))", flags=re.MULTILINE | re.UNICODE
        )
        result = regex_html_img.sub("", md.content)
        result = regex_md_img.sub("", result)
        
        return {"title": title, "url": url, "body": result}
        
    return {"title": "", "url": url, "body": ""}