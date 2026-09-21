from app_ui import get_project_setup, main as launch_app_ui
from health import run_startup_checks
from observability import configure_logging
from supervisor import format_supervisor_report, run_supervisor


def main() -> None:
    configure_logging()
    health = run_startup_checks()
    if not health.ok:
        print(f"Startup checks failed: {health.message}")
        print("Start the configured model server and verify your DEX_* settings before retrying.")
        return
    launch_app_ui()
    ecosystem, framework, language = get_project_setup()
    project_context = (
        f"Ecosystem: {ecosystem}\n"
        f"Framework: {framework}\n"
        f"Language: {language}"
    )
    session_context = ""

    while True:
        user_input = input("Enter a task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        if not user_input.strip():
            continue
        report = run_supervisor(
            user_input,
            lang_require=project_context,
            session_context=session_context,
        )
        session_context = report.get("session_context", session_context)
        print(format_supervisor_report(report))


if __name__ == "__main__":
    main()