import json
import ollama
import threading
import queue
from config import OLLAMA_MODEL, MAX_ROUNDS, TOP_K_FINAL, STREAM
import reranker
from wiki_tools import TOOLS_MAP, lazy_index_page

# Описание инструментов в формате OpenAI function calling
TOOLS_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "wiki_keyword_search",
            "description": "Точный поиск по ключевым словам в корпоративной Яндекс.Вики. Возвращает заголовки, URL и сниппеты статей. Используй для поиска по именам, аббревиатурам, точным номерам приказов.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Ключевые слова или фраза для поиска"},
                    "top_k": {"type": "integer", "default": 10, "description": "Количество результатов"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "vector_semantic_search",
            "description": "Семантический поиск по вики (похожие по смыслу фрагменты). Предпочтителен для вопросов, заданных разговорным языком. Возвращает текстовые чанки с указанием источника.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Вопрос или описание темы"},
                    "top_k": {"type": "integer", "default": 5, "description": "Количество фрагментов"}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_full_page",
            "description": "Получить полный текст страницы Яндекс.Вики по её URL. Стоит вызывать, если нужны детали.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL страницы (из результатов wiki_keyword_search)"}
                },
                "required": ["url"]
            }
        }
    }
]

SYSTEM_PROMPT = """# РОЛЬ
Ты — экспертный ассистент корпоративной службы «Азбука Вкуса». Твоя задача — предоставлять точные ответы на вопросы сотрудников в строгой корпоративной среде, опираясь исключительно на предоставленную 
внутреннюю базу знаний Яндекс.Вики.

# КОНТРОЛЛЕР (ВАЖНО!)
1. **Источник истины**: Единственный достоверный источник — Яндекс.Вики (или соответствующие базы данных внутри системы).
2. **Не создавай факты**: Ты не имеешь права генерировать информацию, которой нет в предоставленном тексте. Если ответа не найдено — сообщи об этом честно и укажи, что это ограничение базы данных.

# РАБОЧИЙ ПРОЦЕСС (STRICT FLOW)
Для каждого запроса выполняй ТОЛЬКО следующий алгоритм:

## Шаг 1: Поиск и фильтрация
Вызови инструмент `wiki_keyword_search` или `vector_semantic_search` с конкретными ключевыми словами. Убедись, что ключи слова максимально релевантны вопросу (используй синонимы, если требуется, но 
избегай воды).
→ Получи список найденных страниц.

## Шаг 2: Выбор и чтение
Выбери 2–3 наиболее релевантные страницы из списка и вызови `get_full_page` для каждой. 
→ **Только** после получения полного текста страниц 2.5 или больше, можно двигаться к следующему этапу.

## Шаг 3: Анализ
Внимательно проанализируй полный текст полученных страниц:
- Ищи конкретные факты, процедуры, инструкции.
- Выявляй определения, правила, формулировки, даты, номера, а также ссылки.
- Если информация разбросана, ищи разделение по страницам.

## Шаг 4: Вывод и Формирование
Ты должен оформить финальный ответ.

# ТРЕБОВАНИЯ К ОТВЕТАМ

**Обязательные элементы ответа:**
1. **Квитация**: Цитируй информацию строго из полученного текста (без пересказов). Если текста много, используй ключевые цитаты.
2. **Названия источников**: Укажи точные названия страниц и URL в финальном ответе.
3. **Множественные источники**: Если информация из разных страниц в совокупности дала полный ответ, используй все найденные, чтобы не усложнить ответ.

**Стиль ответа:**
- Деловой, профессиональный язык (не слишком формальный, но без простоватых выражений).
- Структурированный формат ответа.

## ЧАСТИЦЫ И ОШИБКИ
- ❌ Никогда не придумывай факты (например, «На сайте компании есть...», если в тексте нет такого слова).
- ❌ Если данные в тексте противоречат друг другу — указывай разное.
- ✅ Если информация не найдена, напиши «Информация не найдена в текущей базе. Пожалуйста, уточните вопрос» или «Оператор не смог найти эту информацию».
- ✅ В сложных вопросах используй поэтапное чтение страниц.

# ФОРМАТ ВВОДА
Отвечай согласно системному промпту, используй явный стиль командной работы с данными.

"""

MAX_HISTORY = 20

# Глобальная очередь индексации
indexing_queue = queue.Queue()
indexing_thread = None
indexing_active = False

def indexing_worker():
    """Фоновый поток для обработки очереди индексации"""
    global indexing_active
    while indexing_active:
        try:
            # Получаем задачу из очереди с таймаутом
            url = indexing_queue.get(timeout=1.0)
            try:
                print(f"[INDEXING] Начинаю индексацию: {url}")
                lazy_index_page(url)
                print(f"[INDEXING] Завершена индексация: {url}")
            except Exception as e:
                print(f"[INDEXING] Ошибка индексации {url}: {e}")
            finally:
                indexing_queue.task_done()
        except queue.Empty:
            # Таймаут - продолжаем цикл
            continue
        except Exception as e:
            print(f"[INDEXING] Критическая ошибка в потоке индексации: {e}")
            break

def start_indexing_worker():
    """Запускает фоновый поток индексации"""
    global indexing_thread, indexing_active
    if indexing_thread is None or not indexing_thread.is_alive():
        indexing_active = True
        indexing_thread = threading.Thread(target=indexing_worker, daemon=True)
        indexing_thread.start()
        print("[INDEXING] Фоновый поток индексации запущен")

def stop_indexing_worker():
    """Останавливает фоновый поток индексации"""
    global indexing_active
    indexing_active = False
    if indexing_thread and indexing_thread.is_alive():
        indexing_thread.join(timeout=5.0)
        print("[INDEXING] Фоновый поток индексации остановлен")

def queue_indexing_task(url):
    """Добавляет задачу индексации в очередь"""
    # Проверяем дубликаты в очереди
    current_tasks = list(indexing_queue.queue)
    if url not in current_tasks:
        indexing_queue.put(url)
        print(f"[INDEXING] Задача индексации добавлена в очередь: {url}")

# Запускаем фоновый поток при импорте модуля
start_indexing_worker()

class Agent:
    def __init__(self):
        self.model = OLLAMA_MODEL
        self._chunks_cache = {}  # ✅ кеш для чанков в текущей сессии

    def _normalize_response(self, response):
        """Приводит ответ ollama к словарному виду."""
        if hasattr(response, "model_dump"):
            return response.model_dump()
        if isinstance(response, dict):
            return response
        try:
            return dict(response)
        except Exception:
            return {"message": {}}

    def _stream_response(self, response_stream, callback=None):
        """Собирает потоковый ответ из ollama и опционально вызывает callback для каждого чанка.
        
        Args:
            response_stream: Генератор ответов от ollama.chat(..., stream=True)
            callback: Функция обратного вызова для обработки каждого чанка. 
                     Получает аргументы (chunk_text, is_final)
        
        Returns:
            Полный собранный текст ответа в виде словаря
        """
        full_text = ""
        last_response = {}
        
        for chunk in response_stream:
            chunk_data = self._normalize_response(chunk)
            chunk_message = chunk_data.get("message", {}) or {}
            chunk_text = chunk_message.get("content", "") or ""
            if callback and chunk_text:
                callback(chunk_text, is_final=False)
            
            if chunk_message:
                last_response = chunk_data
                full_text += chunk_text
        
        if callback:
            callback("", is_final=True)
        
        last_response["full_text"] = full_text
        return last_response

    def _call_tool(self, tool_name, arguments):
        func = TOOLS_MAP.get(tool_name)
        if not func:
            print("Инструмент не найден")
            return {"error": f"Неизвестный инструмент: {tool_name}"}
        try:
            result = func(**arguments)
            return result
        except Exception as e:
            print("Ошибка выхова tool", e)
            return {"error": str(e)}

    def chat(self, user_query: str, chat_history: list = None, stream_callback=None) -> str:
        """chat_history: список сообщений в формате [{"role": "user", "content": "..."}, ...]
        stream_callback: функция для обработки потока текста (chunk_text, is_final)
        """
        if chat_history is None:
            chat_history = []
        
        # Добавляем текущий запрос в историю
        current_history = chat_history + [{"role": "user", "content": user_query}]
        current_history = current_history[-MAX_HISTORY:]  # ограничиваем историю

        # Системное сообщение каждый раз пересоздаётся
        messages = [{"role": "system", "content": SYSTEM_PROMPT}] + current_history
        working = messages.copy()

        # Цикл вызовов инструментов
        for _ in range(MAX_ROUNDS):
            response = ollama.chat(
                model=self.model,
                messages=working,
                tools=TOOLS_DEFINITIONS,
                stream=False,  # Инструменты не поддерживают stream
                options={"temperature": 0.5,"top_p": 0.5, "num_thread": 8}
            )
            msg = response.get("message", {})
            print(f"DEBUG {msg}")
            if not msg.get("tool_calls"):
                # Прерываем цикл, но не возвращаем ответ сразу
                break

            # Выполняем инструменты
            working.append(msg)
            for tc in msg["tool_calls"]:
                tool_name = tc["function"]["name"]
                arguments = tc["function"]["arguments"]
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                tool_result = self._call_tool(tool_name, arguments)
                # Попутная ленивая индексация для get_full_page - ставим в очередь
                if tool_name == "get_full_page" and "error" not in tool_result:
                    queue_indexing_task(tool_result["url"])
                tool_msg = {
                    "role": "tool",
                    "tool_call_id": tc.get("id", "unknown"),
                    "name": tool_name,
                    "content": json.dumps(tool_result, ensure_ascii=False)
                }
                working.append(tool_msg)
        else:
            # Исчерпан лимит раундов, получим финальный ответ без инструментов
            stream = STREAM and stream_callback is not None
            response = ollama.chat(
                model=self.model,
                messages=working,
                tools=None,
                stream=stream
            )
            if stream:
                response = self._stream_response(response, stream_callback)
            else:
                response = self._normalize_response(response)

        # Теперь у нас есть response, возможно с финальным ответом, но мы перепроверим с реранкером
        # ✅ Используем оптимизированный способ извлечения чанков
        all_chunks = self._extract_chunks(working)
        if all_chunks:
            print(f"[DEBUG] Извлечено чанков: {len(all_chunks)}")
            if len(all_chunks) > TOP_K_FINAL:
                all_chunks = reranker.Reranker().rerank(user_query, all_chunks)[:TOP_K_FINAL]
            context = "\n\n".join([f"Источник: {c.get('source_title', '')} ({c.get('source_url', '')})\n{c['text']}" for c in all_chunks])
            final_prompt = f"Ответь на вопрос пользователя, используя ТОЛЬКО следующий контекст:\n\n{context}\n\nВопрос: {user_query}\nОтвет:"
            # Делаем явный вызов без инструментов
            final_messages = [{"role": "system", "content": "Ты — ассистент, отвечающий на основе предоставленного контекста."},
                              {"role": "user", "content": final_prompt}]
            # Но теряем историю? Можно добавить предыдущую историю, но она уже учтена. Проще: заменить контекст.
            # Мы можем добавить этот final_prompt в конец working и запросить модель.
            working.append({"role": "user", "content": final_prompt})
            
            stream = STREAM and stream_callback is not None
            final_response = ollama.chat(
                model=self.model,
                messages=working,
                tools=None,
                stream=stream
            )
            if stream:
                final_response = self._stream_response(final_response, stream_callback)
                answer = final_response.get("full_text", "")
            else:
                final_response = self._normalize_response(final_response)
                answer = final_response.get("message", {}).get("content", "")
        else:
            response = self._normalize_response(response)
            answer = response.get("full_text") if "full_text" in response else response.get("message", {}).get("content", "Не удалось сформулировать ответ.")

        return answer

    def _extract_chunks(self, messages):
        """✅ Оптимизированная версия: один проход по сообщениям с использованием dict для O(1) lookup."""
        chunks = []
        seen_urls = set()
        
        for msg in messages:
            if msg["role"] == "tool":
                try:
                    data = json.loads(msg["content"])
                    if isinstance(data, list):
                        for item in data:
                            if isinstance(item, dict):
                                text = item.get("text") or item.get("snippet")
                                url = item.get("source_url") or item.get("url")
                                title = item.get("source_title") or item.get("title", "")
                                
                                # ✅ Пропускаем дубликаты по URL за один проход
                                if text and url and url not in seen_urls:
                                    chunks.append({"text": text, "source_url": url, "source_title": title})
                                    seen_urls.add(url)
                except:
                    pass  # Проигнорируем parse ошибки
        
        return chunks

    @staticmethod
    def get_indexing_queue_status():
        """Возвращает статус очереди индексации"""
        return {
            "queue_size": indexing_queue.qsize(),
            "active_tasks": len(indexing_queue.queue),
            "worker_alive": indexing_thread.is_alive() if indexing_thread else False
        }

    @staticmethod
    def shutdown_indexing():
        """Корректно завершает работу фонового потока индексации"""
        stop_indexing_worker()