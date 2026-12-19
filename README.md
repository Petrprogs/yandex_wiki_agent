# yandex_wiki_agent

MCP-сервер (`yandex-wiki-mcp`, stdio) для работы ИИ-агента с Yandex Wiki:
поиск статей, получение страниц (Markdown/GFM), оглавления, разделов и поиск
по содержимому страницы.

## Транспорт и авторизация

По умолчанию (`WIKI_TRANSPORT=worker`) запросы выполняет **браузерное
расширение** из `extension/` в вашем реальном браузере, где вы уже вошли в
Yandex Wiki: отдельное окно Playwright не открывается, заголовки/куки не
захватываются и не хранятся. Сервер держит только localhost WebSocket-мост
(`ws://127.0.0.1:28766/ws/worker`) и пересылает вызовы расширению; если
сессия истекла, расширение выводит вкладку вики на передний план, и агент
просит вас войти и повторить.

Прежний путь (Playwright-профиль + захваченные заголовки в
`yandex_headers.json` + `curl_cffi`) сохранён за `WIKI_TRANSPORT=playwright`
— для сценариев без браузера пользователя (сервер/cron). Учтите: при
истёкшей сессии он может показывать капчу или требовать ручной вход в
корпоративном IdP (ADFS).

Установка расширения и настройка — см. [`extension/README.md`](extension/README.md).

## Запуск

```bash
./run_server.sh        # venv + python server.py (stdio MCP)
```

## Переменные окружения

| Переменная          | По умолчанию | Смысл |
|---------------------|--------------|-------|
| `WIKI_TRANSPORT`    | `worker`     | `worker` / `playwright` |
| `WIKI_BRIDGE_HOST`  | `127.0.0.1`  | Адрес моста воркера |
| `WIKI_BRIDGE_PORT`  | `28766`      | Порт моста воркера |
| `WIKI_WORKER_TOKEN` | —            | Токен расширения (необязательно) |
| `DEBUG_MODE`        | `false`      | Дамп HTML/JSON страницы в файлы `html`/`temp.json` (playwright-путь) |

## Инструменты

- `search_wiki` — поиск по вики (`order_by`, `cluster`, `page_size`)
- `fetch_wiki_page` — страница целиком в GFM
- `search_page_content` — поиск строки внутри страницы с контекстом
- `get_page_outline` — заголовки страницы (уровни 1–6)
- `get_page_section` — раздел по заголовку
- `wiki_worker_status` — состояние моста/расширения и текущего транспорта

## Структура

- `server.py` — MCP-сервер (stdio), инструменты
- `wiki_worker.py` — WebSocket-мост к расширению-воркеру
- `extension/` — MV3-расширение «Yandex Wiki Agent Bridge» (Chromium)
- `extension-firefox/` — тот же воркер для Firefox (MV2)
- `wiki_api.py` — поиск/страницы: диспетчеризация по транспорту, парсинг
  заголовков и разделов
- `yfm_converter.py` — конвертер YFM → GFM
- `yandex_auth.py` — (playwright-путь) получение/обновление заголовков через
  отдельный профиль браузера
- `docs/` — локальная копия документации Diplodoc (синтаксис YFM); в репозиторий не входит

## Публикация расширений в магазины

См. [PUBLISHING.md](PUBLISHING.md): пакеты для Firefox AMO и Chrome Web Store собираются `./scripts/package-extensions.sh`.
