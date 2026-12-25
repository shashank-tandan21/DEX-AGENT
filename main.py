from app_ui import get_project_setup, main as launch_app_ui
from health import run_startup_checks
from supervisor import format_supervisor_report, run_supervisor


def main() -> None:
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
    pending_request = ""

    while True:
        user_input = input("Your answer (or 'cancel'): " if pending_request else "Enter a task: ")
        if user_input.strip().lower() in {"exit", "quit", "stop"}:
            break
        if not user_input.strip():
            continue
        if pending_request:
            if user_input.strip().lower() == "cancel":
                pending_request = ""
                continue
            user_input = f"{pending_request}\nUser's answer: {user_input}"
        report = run_supervisor(
            user_input,
            lang_require=project_context,
            session_context=session_context,
        )
        session_context = report.get("session_context", session_context)
        pending_request = report.get("pending_request", "")
        print(format_supervisor_report(report))


if __name__ == "__main__":
    main()