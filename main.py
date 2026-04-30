from agent import Agent

def main():
    agent = Agent()
    print("Агент «Азбука Вкуса» (введите 'exit' для выхода)")
    while True:
        user_input = input("\nВы: ")
        if user_input.lower() in ("exit", "quit"):
            break
        answer = agent.chat(user_input)
        print(f"\nАссистент: {answer}")

if __name__ == "__main__":
    main()