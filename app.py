import streamlit as st
from agent import Agent
import uuid
import time
import json
from pathlib import Path

st.set_page_config(page_title="Корпоративный ассистент «Азбука Вкуса»", page_icon="📘")

# Папка для хранения сессий
SESSIONS_DIR = Path("./sessions")
SESSIONS_DIR.mkdir(exist_ok=True)

def save_session_data(session_id: str, messages: list, chat_history: list):
    """Сохраняет данные сессии в файл."""
    session_file = SESSIONS_DIR / f"{session_id}.json"
    data = {
        "messages": messages,
        "chat_history": chat_history
    }
    with open(session_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_session_data(session_id: str) -> tuple:
    """Загружает данные сессии из файла."""
    session_file = SESSIONS_DIR / f"{session_id}.json"
    if session_file.exists():
        try:
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("messages", []), data.get("chat_history", [])
        except Exception as e:
            print(f"Ошибка загрузки сессии {session_id}: {e}")
    return [], []

# ============= Управление сессиями агентов =============
@st.cache_resource
def get_agent_pool():
    """Словарь для хранения агентов по session_id."""
    return {}

def get_or_create_agent(session_id: str) -> Agent:
    """Возвращает агента для конкретной сессии, создаёт при необходимости."""
    pool = get_agent_pool()
    if session_id not in pool:
        pool[session_id] = Agent()
    return pool[session_id]

# ============= Инициализация сессии пользователя =============
query_params = st.query_params
query_session_id = query_params.get("session_id", [None])[0]

if query_session_id:
    st.session_state.session_id = query_session_id
elif "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
    st.query_params["session_id"] = st.session_state.session_id

# Загружаем сохраненные данные сессии
saved_messages, saved_chat_history = load_session_data(st.session_state.session_id)

if "messages" not in st.session_state:
    st.session_state.messages = saved_messages

if "chat_history" not in st.session_state:
    st.session_state.chat_history = saved_chat_history

# Сохраняем session_id в URL, если он ещё не записан
if not query_session_id:
    st.query_params["session_id"] = st.session_state.session_id

# Получаем агента для текущего пользователя
agent = get_or_create_agent(st.session_state.session_id)

# ============= Интерфейс =============
st.title("📘 Корпоративный ассистент «Азбука Вкуса»")
st.caption("Задайте вопрос по внутренней базе знаний Яндекс.Вики")

# Боковая панель с информацией о сессии
with st.sidebar:
    st.subheader("Информация о сессии")
    st.text(f"ID: {st.session_state.session_id[:8]}...")
    if st.button("Очистить историю"):
        st.session_state.messages = []
        st.session_state.chat_history = []  # очищаем историю чата
        # Сохраняем пустую историю в файл
        save_session_data(st.session_state.session_id, [], [])
        st.rerun()
    
    st.divider()
    st.caption("Модель: qwen3.5:2b")
    st.caption("Эмбеддер: bge-m3")
    st.caption("Поиск: гибридный с реранкером")
    
    # Статус индексации
    indexing_status = agent.get_indexing_queue_status()
    st.divider()
    st.caption("📊 Индексация")
    st.caption(f"В очереди: {indexing_status['queue_size']}")
    st.caption(f"Активных: {indexing_status['active_tasks']}")
    worker_status = "✅ Активен" if indexing_status['worker_alive'] else "❌ Остановлен"
    st.caption(f"Поток: {worker_status}")

# Отображение истории чата
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        # Отображаем время генерации для ответов ассистента
        if msg["role"] == "assistant" and "generation_time" in msg:
            st.caption(f"⏱️ Время генерации: {msg['generation_time']:.1f} сек")

# Поле ввода
if prompt := st.chat_input("Что нужно найти?"):
    # Добавляем вопрос пользователя
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    # Вызываем агента с измерением времени и потоковой передачей
    with st.chat_message("assistant"):
        try:
            start_time = time.time()
            
            # Создаём контейнер для потока ответа
            response_container = st.empty()
            full_answer = ""
            
            def stream_callback(chunk_text, is_final=False):
                """Callback для обробки потока текста из ollama"""
                global full_answer
                full_answer += chunk_text
                # Обновляем контейнер с текущим текстом в реальном времени
                response_container.markdown(full_answer)
            
            # Вызываем агента с callback для потока
            answer = agent.chat(prompt, st.session_state.chat_history, stream_callback=stream_callback)
            generation_time = time.time() - start_time
            
            # Финальный вывод (если используется streaming, full_answer уже выведен)
            if not full_answer:
                response_container.markdown(answer)
            
            st.caption(f"⏱️ Время генерации: {generation_time:.1f} сек")
            
            # Используем полный ответ (из потока или из возвращаемого значения)
            final_answer = full_answer if full_answer else answer
            
            # Сохраняем время в сообщении
            msg_with_time = {
                "role": "assistant", 
                "content": final_answer,
                "generation_time": generation_time
            }
            
        except Exception as e:
            print(e)
            st.error(f"Произошла ошибка: {str(e)}")
            answer = "Извините, произошла ошибка при обработке запроса. Пожалуйста, попробуйте позже или переформулируйте запрос."
            response_container.markdown(answer)
            msg_with_time = {"role": "assistant", "content": answer}

    # Сохраняем ответ в истории
    st.session_state.messages.append(msg_with_time)
    # Обновляем историю чата для агента
    st.session_state.chat_history.append({"role": "user", "content": prompt})
    st.session_state.chat_history.append({"role": "assistant", "content": msg_with_time["content"]})
    # Ограничиваем историю
    st.session_state.chat_history = st.session_state.chat_history[-20:]
    
    # Сохраняем данные сессии в файл
    save_session_data(st.session_state.session_id, st.session_state.messages, st.session_state.chat_history)