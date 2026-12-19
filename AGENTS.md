# AGENTS.md — yandex_wiki_agent

MCP-сервер (`yandex-wiki-mcp`, stdio) для ИИ-агента: поиск по Yandex Wiki,
полные страницы в GFM, оглавления, разделы по заголовкам, поиск по
содержимому. Авторизация — через браузерное расширение-воркер в живом
браузере пользователя (без отдельного окна и без хранимых секретов).

## Стек

- Python (venv в проекте), `mcp` SDK (stdio-сервер), зависимости — `requirements.txt`:
  `mcp`, `curl_cffi`, `beautifulsoup4`, `html-to-markdown`, `playwright`, `requests`, `websockets`.
- Расширения: Chrome MV3 (`extension/`) и Firefox MV2 (`extension-firefox/`), чистый JS, сборщиков нет.
- Тестов нет. Проверка перед коммитом: `py_compile` изменённых .py, `node --check` изменённых .js,
  для Firefox ещё `npx web-ext lint --source-dir extension-firefox`.

## Структура

- `server.py` — MCP-сервер: инструменты `search_wiki`, `fetch_wiki_page`, `search_page_content`,
  `get_page_outline`, `get_page_section`, `wiki_worker_status`. stdout — протокол, `print()` туда нельзя.
- `wiki_worker.py` — WS-мост к расширению (`ws://127.0.0.1:28766/ws/worker`): протокол
  `hello/caps/call/result/ping` как в shop-agent-web, heartbeat 15с/дроп 90с, `call_sync` для executor-потоков.
- `wiki_api.py` — поиск/страницы: диспетчеризация по транспорту, парсинг заголовков и разделов.
- `yfm_converter.py` — конвертер YFM → GFM (таблицы, ноты→alerts, cuts→details, табы, медиа, инлайн).
- `yandex_auth.py` — фолбэк-транспорт playwright: профиль Chromium + захваченные заголовки.
- `extension/`, `extension-firefox/` — воркеры в браузере: фоновая вкладка wiki,
  fetch в контексте страницы, перехват gateway-заголовков через webRequest.
- `scripts/package-extensions.sh` — сборка `dist/*.zip` для сторов (в гит не входит).
- `PUBLISHING.md` — публикация в AMO / Chrome Web Store, готовые тексты листингов.
- `docs/` — локальная копия документации Diplodoc (справка по YFM). В репозиторий НЕ трекается.

## Транспорт и авторизация

- `WIKI_TRANSPORT=worker` (по умолчанию): запросы выполняет расширение в браузере пользователя;
  сервер только форвардит вызовы по WS. Нет воркера — честная ошибка «расширение не подключено»,
  без тихого фолбэка и без всплывающих окон.
- `WIKI_TRANSPORT=playwright`: легаси-путь — `yandex_headers.json` + curl_cffi, обновление через
  отдельный persistent-профиль Playwright. Нужен только без браузера пользователя (сервер/cron).
  Секреты (`yandex_headers.json`, профиль) — только локально, в гит не попадают (см. `.gitignore`).
- Истёкшая сессия автоматически не чинится: headless ловит капчу, headed под Xvfb упирается в
  корпоративный IdP. Расширение при уходе вкладки на логин выводит её на передний план
  и возвращает `AUTH_REQUIRED` — человек входит сам. Детект ADFS — обобщённый
  (`adfs.*`, `/adfs/` в URL), конкретные корпоративные хосты в код не добавлять.

## Расширения: нюансы, уже наступившие на грабли

- Версии в обоих манифестах держать синхронно (сейчас 0.1.5), бампить вместе.
  Firefox AMO guid `yandex-wiki-bridge@local` не менять — это идентичность аддона.
- Firefox MV2: сокет живёт в persistent background page (offscreen не нужен);
  страница — инжект `content.js` + `tabs.sendMessage`; для `requestHeaders` нужен
  `webRequestBlocking` (слушатель только читает, ничего не модифицирует).
- Относительный fetch из Firefox content script бросает «is not a valid URL» — только абсолютные URL.
- content.js: ОДИН слушатель, диспатч через текущие `window.__wikiBridgePage` функции.
  Несколько слушателей от прошлых инжекций ломают sendMessage (Firefox может принять
  ответ первого, устаревшего). Guard на повторную регистрацию обязателен.
- Gateway-заголовки (`x-csrf-token`, `x-org-id`, `x-collab-org-id`) не равны кукам — перехватываются
  из собственных запросов страницы (webRequest). Кэш пуст/старше 5 мин → background перезагружает
  вкладку и ждёт свежие. После ответа без `results` — ошибка с телом gateway, не KeyError.
- Вкладки: активного таба пользователя не трогать никогда; свои фоновые закрывать после ~90с простоя.
- Временный аддон Firefox исчезает после перезапуска браузера — грузить заново
  (`about:debugging` → Load Temporary Add-on). По факту загруженного кода судить по версии в попапе.

## Публикация

- Firefox: подпись AMO каналом **unlisted** (аддон `c084b38b43ba4768ba2c` на аккаунте владельца).
  Креды AMO лежат НЕ здесь, а в sibling-проекте `../vseinstrumenti_mcp/.amo-keys`
  (`WEB_EXT_API_KEY/SECRET`, файл 0600). Подпись — как в shop build-скрипте: креды через
  временный web-ext config `.mjs` (mode 600), не в argv/логи. Новый аддон/версия может
  уйти на ручное ревью (`Approval: timeout exceeded` — нормально, версия в очереди).
- Chrome: только ручная загрузка в Web Store ($5 developer account), пакет — `dist/yandex-wiki-agent-chrome.zip`.
- Релизы на GitHub (`Petrprogs/yandex_wiki_agent`, публичный) собирают подписанный XPI + оба zip.
- После смены кода расширений: бамп версии → `scripts/package-extensions.sh` → переподпись → новый релиз.

## Конвенции для правок

- Перед коммитом: `venv/bin/python -m py_compile` изменённых .py, `node --check` изменённых .js.
- Ошибки инструментов — текстом (`Error: ...`), не исключениями наружу: MCP-хендлер так и делает,
  а воркер-ошибки должны оставаться понятными агенту (офлайн → «включите расширение», AUTH → «войдите»).
- Секреты и личные данные в репозиторий не класть: никаких локальных абсолютных путей
  (только относительные/`$HOME`), никаких корпоративных хостов/почт. Пути — от файла/проекта.
- Авторство коммитов в этом репозитории — GitHub noreply (`Petrprogs <76732207+Petrprogs@users.noreply.github.com>`),
  локальный git-config уже выставлен. Историю не переписывать без необходимости.
- `docs/` не трекать (игнорируется), `dist/`, `*.xpi`, `*.zip`, `amo.env`, `.amo-upload-uuid` — тоже.
