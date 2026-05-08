from playwright.sync_api import sync_playwright
import json
import os
import requests

class YandexWikiHeaders:
    def __init__(self, user_data_dir="./yandex_wiki_profile", headers_file="./yandex_headers.json"):
        self.user_data_dir = user_data_dir
        self.headers_file = headers_file
        self.headers = None
    
    def _load_headers_from_file(self):
        """Загружает сохраненные хедеры из файла"""
        if os.path.exists(self.headers_file):
            try:
                with open(self.headers_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"⚠️ Ошибка загрузки хедеров из файла: {e}")
        return None
    
    def _save_headers_to_file(self, headers):
        """Сохраняет хедеры в файл"""
        try:
            with open(self.headers_file, 'w', encoding='utf-8') as f:
                json.dump(headers, f, indent=2, ensure_ascii=False)
            print(f"✅ Хедеры сохранены в {self.headers_file}")
        except Exception as e:
            print(f"⚠️ Ошибка сохранения хедеров: {e}")
    
    def _test_headers(self, headers):
        """Тестирует хедеры запросом к API"""
        url = "https://wiki.yandex.ru/.gateway/root/wiki/getUserFeatures"
        try:
            response = requests.post(url, headers=headers, timeout=10)
            if response.status_code == 200:
                print(f"✅ Хедеры валидны! (статус: {response.status_code})")
                return True
            else:
                print(f"❌ Хедеры невалидны. Статус: {response.status_code}")
                return False
        except Exception as e:
            print(f"❌ Ошибка при тестировании хедеров: {e}")
            return False
    
    def _refresh_headers_with_playwright(self):
        """Обновляет хедеры через playwright"""
        print("\n🔄 Обновляем хедеры через Playwright...")
        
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
                    
                    print("\n" + "="*60)
                    print("✅ ПЕРЕХВАЧЕННЫЕ ЗАГОЛОВКИ:")
                    print("="*60)
                    for key, value in headers.items():
                        print(f"{key}: {value}")
                    print("="*60)
                    
                    if 'cookie' in headers:
                        print("\n🍪 COOKIES:")
                        cookies = headers['cookie'].split('; ')
                        for cookie in cookies:
                            print(f"  {cookie}")
            
            page.on("request", intercept_request)
            
            # Открываем страницу
            page.goto("https://wiki.yandex.ru")
            
            print("\n🔓 Авторизуйтесь в браузере, если требуется...")
            input("✅ После авторизации и появления страницы нажмите Enter для продолжения...")
            
            # Обновляем страницу чтобы перехватить запрос
            print("🔄 Обновляем страницу...")
            page.reload()
            
            # Ждем немного для перехвата
            page.wait_for_timeout(3000)
            
            
            
            if captured_headers:
                captured_headers["Cookie"] = "; ".join([f"{c['name']}={c['value']}" for c in browser.cookies("https://wiki.yandex.ru")])
                captured_headers["content-type"] = "application/json"
                self._save_headers_to_file(captured_headers)
                browser.close()
                return captured_headers
            else:
                print("⚠️ Не удалось перехватить заголовки!")
                browser.close()
                return None
            
    def get_headers(self, force_refresh=False):
        """
        Получает валидные хедеры для API
        
        Args:
            force_refresh: Принудительно обновить хедеры
        
        Returns:
            dict: Словарь с хедерами
        """
        if force_refresh:
            print("🔄 Принудительное обновление хедеров...")
            self.headers = self._refresh_headers_with_playwright()
            return self.headers
        
        # Пытаемся загрузить сохраненные хедеры
        saved_headers = self._load_headers_from_file()
        
        if saved_headers:
            print("📂 Найдены сохраненные хедеры. Проверяем их валидность...")
            
            # Тестируем сохраненные хедеры
            if self._test_headers(saved_headers):
                self.headers = saved_headers
                return self.headers
            else:
                print("⚠️ Сохраненные хедеры устарели. Обновляем...")
                self.headers = self._refresh_headers_with_playwright()
        else:
            print("📂 Сохраненные хедеры не найдены. Создаем новые...")
            self.headers = self._refresh_headers_with_playwright()
        
        return self.headers

def main():
    # Пример использования
    yandex_headers = YandexWikiHeaders()
    
    # Получаем валидные хедеры
    headers = yandex_headers.get_headers()
    
    if headers:
        print("\n" + "="*60)
        print("🎯 ИТОГОВЫЕ ЗАГОЛОВКИ ДЛЯ ИСПОЛЬЗОВАНИЯ:")
        print("="*60)
        print(json.dumps(headers, indent=2, ensure_ascii=False))
        
        # Пример использования хедеров для запроса
        url = "https://wiki.yandex.ru/.gateway/root/wiki/getUserFeatures"
        try:
            response = requests.post(url, headers=headers, timeout=10)
            print(f"\n📊 Тестовый запрос к API: статус {response.status_code}")
            if response.status_code == 200:
                print("✅ API успешно отвечает с вашими хедерами!")
                print(f"📦 Данные: {response.text}")
        except Exception as e:
            print(f"❌ Ошибка запроса: {e}")
    else:
        print("❌ Не удалось получить хедеры")

if __name__ == "__main__":
    main()