import json
import os
import logging
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent


class YandexWikiHeaders:
    def __init__(self, user_data_dir=None, headers_file=None):
        self.user_data_dir = str(user_data_dir or BASE_DIR / "yandex_wiki_profile")
        self.headers_file = str(headers_file or BASE_DIR / "yandex_headers.json")
        self.headers = None

    def _load_headers_from_file(self):
        """Загружает сохраненные хедеры из файла"""
        if os.path.exists(self.headers_file):
            try:
                with open(self.headers_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Ошибка загрузки хедеров из файла: {e}")
        return None

    def _save_headers_to_file(self, headers):
        """Сохраняет хедеры в файл"""
        try:
            with open(self.headers_file, 'w', encoding='utf-8') as f:
                json.dump(headers, f, indent=2, ensure_ascii=False)
            logger.info(f"Хедеры сохранены в {self.headers_file}")
        except Exception as e:
            logger.error(f"Ошибка сохранения хедеров: {e}")

    def _test_headers(self, headers):
        """Тестирует хедеры запросом к API"""
        url = "https://wiki.yandex.ru/.gateway/root/wiki/getUserFeatures"
        try:
            response = requests.post(url, headers=headers, timeout=10)
            if response.status_code == 200:
                logger.info(f"Хедеры валидны (статус: {response.status_code})")
                return True
            else:
                logger.warning(f"Хедеры невалидны. Статус: {response.status_code}")
                return False
        except Exception as e:
            logger.error(f"Ошибка при тестировании хедеров: {e}")
            return False

    def _refresh_headers_with_playwright(self, interactive=True):
        """
        Обновляет хедеры через playwright.
        Если interactive=False, не ждёт ввода и выбрасывает исключение.
        """
        logger.info("Обновляем хедеры через Playwright...")

        with sync_playwright() as p:
            browser = p.chromium.launch_persistent_context(
                user_data_dir=self.user_data_dir,
                headless=False,
                viewport={'width': 1280, 'height': 720}
            )

            page = browser.pages[0] if browser.pages else browser.new_page()
            captured_headers = {}

            def intercept_request(request):
                if "getUserFeatures" in request.url:
                    headers = dict(request.headers)
                    captured_headers.update(headers)
                    logger.debug("Перехвачены заголовки")

            page.on("request", intercept_request)

            # Открываем страницу
            page.goto("https://wiki.yandex.ru?skipPromo=1", wait_until="load")
            page.wait_for_timeout(2000)
            # Пробуем найти кнопку "Перейти в Вики", которая обычно появляется при протухших хедерах
            if "Yandex Cloud Auth" in page.title():
                print("Требуется вход в аккаунт. Попытка использовать существующий вход")
                accounts = page.query_selector_all("a[class='g-menu__item g-menu__item_interactive login-history__item']")
                if len(accounts) > 0:
                    print("Выбран первый аккаунт списка")
                    accounts[0].click()
                    page.wait_for_timeout(1000)
                if "Log in" in page.title():
                    print("Обнаружено перенаправление на SSO яндекса")
                    accounts = page.query_selector_all("div[class*=AccountSuggestList-list-item]")
                    if len(accounts) > 0:
                        print("Выбран первый аккаунт списка")
                        accounts[0].click()
                        page.wait_for_timeout(1000)
                    if "/adfs/" in page.url or "adfs." in page.url:
                        print("Требуется вход через корпоративный IdP (ADFS). Ожидание 30сек")
                        page.wait_for_timeout(30000)

            logger.info("Обновляем страницу...")
            page.reload()
            page.wait_for_timeout(3000)

            if captured_headers:
                captured_headers["Cookie"] = "; ".join(
                    [f"{c['name']}={c['value']}" for c in browser.cookies("https://wiki.yandex.ru")]
                )
                captured_headers["content-type"] = "application/json"
                self._save_headers_to_file(captured_headers)
                browser.close()
                return captured_headers
            else:
                logger.error("Не удалось перехватить заголовки!")
                browser.close()
                raise RuntimeError("Не удалось получить заголовки Yandex Wiki")

    def get_headers(self):
        """
        Получает валидные хедеры для API

        Returns:
            dict: Словарь с хедерами
        """
        # Пытаемся загрузить сохраненные хедеры
        saved_headers = self._load_headers_from_file()

        if saved_headers:
            logger.info("Найдены сохраненные хедеры. Проверяем их валидность...")
            if self._test_headers(saved_headers):
                self.headers = saved_headers
                return self.headers
            else:
                logger.warning("Сохраненные хедеры устарели. Обновляем...")
                self.headers = self._refresh_headers_with_playwright()
        else:
            logger.warning("Сохраненные хедеры не найдены.")
            self.headers = self._refresh_headers_with_playwright()

        return self.headers


# Вспомогательная функция для ручного получения хедеров (можно запускать отдельно)
def main():
    logging.basicConfig(level=logging.INFO)
    yandex_headers = YandexWikiHeaders()
    headers = yandex_headers.get_headers()
    if headers:
        print(json.dumps(headers, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
