"""Lets the user choose a model server and model inside the terminal."""
import os
from concurrent.futures import ThreadPoolExecutor

import questionary

import hardware
from config import ModelSettings, change_model_name, load_settings, must_ask_key, save_model, use_model
from health import HealthReport, check_model_endpoint, list_models
from llm import AUTO, chat_models, check_model

LOCAL_SERVERS = {
    "LM Studio": "http://127.0.0.1:1234/v1",
    "Ollama": "http://127.0.0.1:11434/v1",
    "llama.cpp": "http://127.0.0.1:8080/v1",
    "Jan": "http://127.0.0.1:1337/v1",
    "vLLM": "http://127.0.0.1:8000/v1",
}
ONLINE_SERVICES = {
    "OpenRouter (has free models)": "https://openrouter.ai/api/v1",
    "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "Groq": "https://api.groq.com/openai/v1",
    "OpenAI": "https://api.openai.com/v1",
    "Mistral": "https://api.mistral.ai/v1",
    "DeepSeek": "https://api.deepseek.com/v1",
}
AUTO_CHOICE = "Auto: DEX-AGENT picks a model, and switches when one fails"
OTHER_SERVER = "Use another server or API key"
NO_KEY = "not-needed"
ONLINE = "Use an API key (online service)"
OTHER = "Enter a server address myself"
RETRY = "Look again for a model on this computer"
CANCEL = "Cancel"


def find_local_servers() -> dict[str, str]:
    def answers(url: str) -> bool:
        report, _ = list_models(url, NO_KEY, timeout=2)
        return report.ok or report.needs_key

    with ThreadPoolExecutor(len(LOCAL_SERVERS)) as pool:
        found = list(pool.map(answers, LOCAL_SERVERS.values()))
    return {name: url for (name, url), ok in zip(LOCAL_SERVERS.items(), found) if ok}


def clean_address(address: str) -> str:
    address = address.strip().rstrip("/")
    if address and "://" not in address:
        address = f"http://{address}"
    for ending in ("/chat/completions", "/models"):
        address = address.removesuffix(ending)
    if address.count("/") == 2:  # Only a host was given.
        address += "/v1"
    return address


def _choose_address() -> tuple[str, bool]:
    """Return the address and whether it always needs a key."""
    while True:
        print(f"{hardware.advice()}\n")
        print("Looking for model servers on this computer...")
        servers = find_local_servers()
        if not servers:
            print("None found. Start LM Studio's local server or Ollama and look again, or use an API key.")
        labels = {f"{name}  ({url})": url for name, url in servers.items()}
        choice = questionary.select(
            "Which model do you want to use?",
            choices=[*labels, *([] if servers else [RETRY]), ONLINE, OTHER, CANCEL],
        ).ask()
        if choice == RETRY:
            continue
        if choice == ONLINE:
            service = questionary.select("Which service is your key for?", choices=[*ONLINE_SERVICES, OTHER, CANCEL]).ask()
            if service in ONLINE_SERVICES:
                print("Note: your requests and the project files the agent reads are sent to this service.")
                return ONLINE_SERVICES[service], True
            choice = service
        if choice == OTHER:
            typed = questionary.text("Server address (for example http://127.0.0.1:1234/v1):").ask()
            return clean_address(typed or ""), False
        return labels.get(choice, ""), False


def ask_key() -> str:
    return (questionary.password("API key for this server:").ask() or "").strip()


def _choose_model(names: list[str], extra: str = "") -> str:
    models = chat_models(names)
    if not models:
        return (questionary.text("The server lists no models. Type the model name:").ask() or "").strip()
    choice = questionary.select(
        "Which model? Type to search.",
        choices=[AUTO_CHOICE, *models, *([extra] if extra else []), CANCEL],
        use_search_filter=True,
        use_jk_keys=False,
    ).ask()
    return {AUTO_CHOICE: AUTO, CANCEL: "", None: ""}.get(choice, choice)


def _model_works() -> bool:
    settings = load_settings()
    warning = hardware.model_warning(settings.coding_model, settings.base_url)
    if warning:
        print(warning)
    print("Checking that the model can use tools. The first answer can be slow while it loads...")
    problem = check_model(settings)
    if problem:
        print(problem)
    return not problem or bool(questionary.confirm("Use it anyway?", default=False).ask())


def _restore_environment(before: dict[str, str]) -> None:
    for name in [name for name in os.environ if name.startswith("DEX_")]:
        del os.environ[name]
    os.environ.update(before)


def _dex_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name.startswith("DEX_")}


def change_model() -> bool:
    """Choose another model on the same server, or go to the full setup."""
    settings = load_settings()
    report, names = list_models(settings.base_url, settings.api_key)
    if not report.ok:
        print(report.message)
        return run_setup()
    model = _choose_model(names, extra=OTHER_SERVER)
    if model == OTHER_SERVER:
        return run_setup()
    if not model:
        return False
    before = _dex_environment()
    os.environ.update(DEX_CODING_MODEL=model, DEX_TASK_MODEL=model, DEX_REVIEW_MODEL=model)
    works = _model_works()
    _restore_environment(before)
    if works:
        change_model_name(model)
        print("Ready.")
    return works


def run_setup() -> bool:
    """Ask for the server, key and model. Cancelling keeps the model used before."""
    before = _dex_environment()
    if _ask_for_model():
        return True
    _restore_environment(before)
    return False


def _ask_for_model() -> bool:
    while True:
        address, needs_key = _choose_address()
        if not address:
            return False
        key = ask_key() if needs_key else NO_KEY
        if not key:
            return False
        report, models = list_models(address, key)
        while report.needs_key:
            if key != NO_KEY:
                print("The server did not accept that key.")
            key = ask_key()
            if not key:
                return False
            report, models = list_models(address, key)
        if not report.ok:
            print(report.message)
            continue

        model = _choose_model(models)
        if not model:
            return False

        use_model(address, key, model)
        if not _model_works():
            continue
        keep_key = key == NO_KEY or bool(
            questionary.confirm(
                "Save the key on this computer? It is stored as plain text in your user folder.", default=False
            ).ask()
        )
        save_model(address, key if keep_key and key != NO_KEY else "", model, ask_key=not keep_key)
        print("Ready. Using auto mode." if model == AUTO else f"Ready. Using {model}.")
        return True


def connect(settings: ModelSettings) -> HealthReport:
    """Check the saved model, asking for a key when the server wants one."""
    # Some services list their models without checking the key, so do not rely on the check alone.
    report = HealthReport(False, "An API key is needed.", True) if must_ask_key() else check_model_endpoint(settings)
    while report.needs_key:
        print(f"{settings.base_url} needs an API key.")
        key = ask_key()
        if not key:
            return report
        use_model(settings.base_url, key)
        settings = load_settings()
        report = check_model_endpoint(settings)
    return report
