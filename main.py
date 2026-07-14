from supervisor import format_supervisor_report, run_supervisor


def main() -> None:
    while True:
        user_input = input("Enter a task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        report = run_supervisor(user_input)
        print(format_supervisor_report(report))


if __name__ == "__main__":
    main()