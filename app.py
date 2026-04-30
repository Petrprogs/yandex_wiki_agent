import streamlit as st
from agent import Agent
import uuid
import time
import json
import os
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
    st.caption("Модель: qwen2.5:3b")
    st.caption("Эмбеддер: bge-m3")
    st.caption("Поиск: гибридный с реранкером")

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

    # Вызываем агента с измерением времени
    with st.chat_message("assistant"):
        with st.spinner("Ищу в вики и анализирую..."):
            try:
                start_time = time.time()
                answer = agent.chat(prompt, st.session_state.chat_history)
                generation_time = time.time() - start_time
                
                st.markdown(answer)
                st.caption(f"⏱️ Время генерации: {generation_time:.1f} сек")
                
                # Сохраняем время в сообщении
                msg_with_time = {
                    "role": "assistant", 
                    "content": answer,
                    "generation_time": generation_time
                }
                
            except Exception as e:
                st.error(f"Произошла ошибка: {str(e)}")
                answer = "Извините, произошла ошибка при обработке запроса. Пожалуйста, попробуйте позже или переформулируйте запрос."
                st.markdown(answer)
                msg_with_time = {"role": "assistant", "content": answer}

    # Сохраняем ответ в истории
    st.session_state.messages.append(msg_with_time)
    # Обновляем историю чата для агента
    st.session_state.chat_history.append({"role": "user", "content": prompt})
    st.session_state.chat_history.append({"role": "assistant", "content": answer})
    # Ограничиваем историю
    st.session_state.chat_history = st.session_state.chat_history[-20:]
    
    # Сохраняем данные сессии в файл
    save_session_data(st.session_state.session_id, st.session_state.messages, st.session_state.chat_history)