import json
import ollama
from config import OLLAMA_MODEL, MAX_ROUNDS, TOP_K_FINAL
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

SYSTEM_PROMPT = """Ты — ассистент компании «Азбука Вкуса». Твоя задача —  отвечать на вопросы сотрудников, используя внутреннюю базу знаний Яндекс.Вики.
Твои действия — строго по следующей схеме:
1.	Вызови wiki_keyword_search с продуманными ключевыми словами (или vector_semantic_search для смыслового поиска).  
2.	Получив список страниц, обязательно выбери 2–3 наиболее релевантные и вызови get_full_page для каждой, чтобы прочитать полный текст.  
3.	Внимательно анализируй полный текст — ищи конкретные факты, процедуры, инструкции, определения.  
4.	Если в текстах нет ответа, попробуй изменить поисковый запрос (используй синонимы, аббревиатуры) и повтори шаги 1–2.  
5.	Если после 3–5 попыток информации всё ещё нет, сообщи, что нужная информация отсутствует или уточни вопрос.
Перед формированием ответа:
·	Конкретно цитируй информацию из полного текста — не пересказывай своими словами.  
·	Указывай точные названия страниц и URL.  
·	Если есть несколько источников, используй их все, чтобы дать точный и полный ответ.  
·	Не придумывай факты, основывайся только на содержимом базы.
Обрати внимание:
·	В случае сложных вопросов, которые требуют объединения информации из нескольких страниц, делай это поэтапно.  
·	В ответе используй понятный и деловой стиль, избегай излишней формальности или неясных выражений.

"""

MAX_HISTORY = 20

class Agent:
    def __init__(self):
        self.model = OLLAMA_MODEL
        self._chunks_cache = {}  # ✅ кеш для чанков в текущей сессии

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

    def chat(self, user_query: str, chat_history: list = None) -> str:
        """chat_history: список сообщений в формате [{"role": "user", "content": "..."}, ...]"""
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
                options={"temperature": 0.8, "num_thread": 8}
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
                # Попутная ленивая индексация для get_full_page
                if tool_name == "get_full_page" and "error" not in tool_result:
                    print("Вызов индексации")
                    lazy_index_page(tool_result["url"])
                tool_msg = {
                    "role": "tool",
                    "tool_call_id": tc.get("id", "unknown"),
                    "name": tool_name,
                    "content": json.dumps(tool_result, ensure_ascii=False)
                }
                working.append(tool_msg)
        else:
            # Исчерпан лимит раундов, получим финальный ответ без инструментов
            response = ollama.chat(model=self.model, messages=working, tools=None)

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
            final_response = ollama.chat(model=self.model, messages=working, tools=None)
            answer = final_response["message"]["content"]
        else:
            answer = response["message"]["content"] if "message" in response else "Не удалось сформулировать ответ."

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