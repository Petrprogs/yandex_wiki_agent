from agent import Agent
import sys
import atexit

def main():
    agent = Agent()
    print("Агент «Азбука Вкуса» (введите 'exit' для выхода)")
    
    def stream_callback(chunk_text, is_final=False):
        """Callback для вывода потока текста в реальном времени"""
        sys.stdout.write(chunk_text)
        sys.stdout.flush()
    
    # Регистрируем функцию завершения
    atexit.register(agent.shutdown_indexing)
    
    try:
        while True:
            user_input = input("\nВы: ")
            if user_input.lower() in ("exit", "quit"):
                break
            print("\nАссистент: ", end="")
            answer = agent.chat(user_input, stream_callback=stream_callback)
            print()  # Переход на новую строку после потока
    finally:
        # Корректное завершение индексации
        agent.shutdown_indexing()

if __name__ == "__main__":
    main()