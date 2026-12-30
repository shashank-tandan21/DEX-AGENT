import logging
import os
import re
import sys
from pathlib import Path
from typing import Dict

import questionary

import agent_utils
import app_ui
import dashboard
import hardware
import llm
import memory
import model_setup
import preview
import privacy
import skills
import team as teams
import tool
from app_ui import get_project_setup, main as launch_app_ui, paint, rule
from config import (
    change_model_name,
    has_model_settings,
    load_settings,
    project_notes,
    project_team,
    save_project_memory,
    save_project_notes,
    save_project_team,
)
from supervisor import format_supervisor_report

EXIT_WORDS = {"exit", "quit", "stop", "/exit", "/quit"}
TEAM_WISH = re.compile(
    r"^\s*(?:\d|i\b|we\b|use\b|set ?up\b|please\b|my team\b|give me\b|(?:build|make|create)\b.{0,20}\bteam\b)", re.IGNORECASE
)
SHOWN_RECORDS = 10

HELP = """Tell me what to build, change, fix or explain. For example:
  Add a login page to app.py
  Fix the bug in calc.py: add should return the sum
  What does main.py do?

With a team, I split the work myself. You can also give it out:
  @worker1 create login.py  @worker2 create logout.py
  @tester1 check calc.py        @evaluator2 is app.py safe?

Type / to see the menu:
  /skills     teach your agents how you like things done
  /team       design your team, for example: /team 5 subagents, 2 evaluators, 1 tester
  /memory     what the agents remember about this project
  /settings   model, project, privacy and more
Type exit to leave. Ctrl+C stops a running task."""

MENU = {
    "/skills": "teach your agents how you like things done",
    "/team": "choose how many agents work for you",
    "/memory": "what the agents remember about this project",
    "/settings": "model, project, privacy and more",
}
SETTINGS = {
    "/model": "choose another model or server",
    "/auto": "let me pick the model, and switch when one fails",
    "/project": "work on another project folder",
    "/about": "tell me about this project",
    "/stack": "pick the project's language and framework",
    "/privacy": "where your code goes, and what is protected",
    "/status": "the model, project and team in use",
    "/help": "examples of what you can ask",
}
MORE_COMMANDS = {"/continue", "/clear", "/exit", "/quit"}
ARGUMENTS = {"/project": "Project folder (Enter keeps it): ", "/about": "About this project (Enter keeps it): "}
SKILL_HELP = """/skills                 open the skills menu
/skills new             write a skill
/skills add <path>      add a skill from a text file, or from a folder with a SKILL.md
/<skill> <request>      make every agent follow that skill, for example: /code-style Add a login page"""


def choose_project_root(folder: str = "") -> bool:
    """Use the given folder, DEX_PROJECT_ROOT or the current folder; ask when none is usable."""
    chosen = folder or os.getenv("DEX_PROJECT_ROOT", "")
    if not chosen:
        try:
            tool.set_project_root(Path.cwd())
            return True
        except ValueError:
            pass  # Started from DEX-AGENT's own folder, the home folder or similar.
    while True:
        chosen = chosen.strip().strip("\"'")
        if chosen.lower() in EXIT_WORDS:
            return False
        if chosen:
            try:
                tool.set_project_root(chosen)
                return True
            except (ValueError, OSError) as error:
                print(error)
        chosen = input("Project folder to work in: ")


def prepare_model() -> bool:
    if not has_model_settings():
        print("Welcome! First, choose the model you want to use.\n")
        return model_setup.run_setup()
    try:
        report = model_setup.connect(load_settings())
        problem = "" if report.ok else report.message
    except ValueError as error:
        problem = f"Invalid model configuration: {error}"
    if not problem:
        return True
    print(f"{problem}\nChoose a model to continue.\n")
    return model_setup.run_setup()


def load_notes() -> str:
    """Ask about a project once, then remember the answer."""
    notes = project_notes(tool.PROJECT_ROOT)
    if notes is None:
        print("Tell me about this project, or what you have done so far. Press Enter to skip.")
        notes = input("About: ").strip()
        save_project_notes(tool.PROJECT_ROOT, notes)
    return notes


def _model_in_use() -> str:
    model = load_settings().coding_model
    return llm.current_auto_model() if model == llm.AUTO else model


def choose_team(text: str) -> Dict[str, int] | None:
    """Turn the user's words into a team and save it. None when the words name no team."""
    if text.lower() in {"off", "normal", "default"}:
        team: Dict[str, int] = {}
    else:
        asked = teams.parse_team(text)
        if not asked:
            return None
        team, changes = teams.make_team(asked)
        print("\n".join(changes)) if changes else None
    save_project_team(tool.PROJECT_ROOT, team)
    print(f"Team: {teams.describe_team(team)}")
    if team:
        print(f"Members: supervisor, {', '.join(teams.member_names(team))}")
        settings = load_settings()
        warning = hardware.team_warning(team["workers"], _model_in_use(), settings.base_url)
        if warning:
            print(warning)
        if llm.is_local(settings.base_url):
            print("Your own model answers one agent at a time, so a big team is more careful, not faster.")
        else:
            print("Each agent uses your online quota, so a big team uses more of it.")
    return team


def is_team_wish(text: str) -> bool:
    """'I want 5 workers and 2 testers' changes the team, but 'add a page with 3 workers and 2 testers' is work."""
    asked = teams.parse_team(text)
    if len(asked) < 2 or not TEAM_WISH.search(text):
        return False
    team, _ = teams.make_team(asked)
    answer = input(f"Should I change your team to {teams.describe_team(team)}? [Y/n] ").strip().lower()
    return answer in {"", "y", "yes"}


def load_team() -> Dict[str, int]:
    """Ask once per project how the agents should work, then remember it."""
    team = project_team(tool.PROJECT_ROOT)
    if team is None:
        print("How should your agents work? Press Enter for the normal setup (1 coder and 1 reviewer),")
        print("or describe a team, for example: 5 subagents, 1 supervisor, 2 evaluators, 1 tester")
        answer = input("Team: ").strip()
        team = choose_team(answer) if answer else None
        if team is None:
            if answer:
                print("I did not understand that, so I will use the normal setup. Use /team to change it.")
            team = {}
            save_project_team(tool.PROJECT_ROOT, team)
    return team


MEMORY_HELP = """/memory                 show the latest tasks and where they are saved
/memory find <words>    search older tasks, for example: /memory find login.py
/memory rule <text>     add a rule that every agent always gets, for example: /memory rule Prices are whole cents
/memory forget <id>     delete one task or rule
/memory clear           delete everything you saved about this project
/memory share <name>    also save new tasks inside the project, so other people's agents know them,
                        and let your agents read theirs. The name is shown to them; it can be a nickname.
/memory share off       keep new tasks on this computer only
/memory off, /memory on save nothing (until you close the app, the agents still remember this chat)"""


def show_memory(notes: memory.Memory, records: list[dict]) -> None:
    if notes.rules():
        print("Project rules, which every agent gets:")
        print("\n".join(f"  #{record['id']} {rule}" for rule, record in notes.rules()) + "\n")
    for record in records[-SHOWN_RECORDS:]:
        print(notes.describe(record))
    if not notes.on:
        print("Memory is off: nothing is saved. /memory on turns it on.")
        return
    print(f"\n{len(notes.records)} tasks remembered. Saved in: {notes.file}")
    if notes.name:
        print(f"Shared as {notes.name} in: {notes.shared_folder}")


def sharing_hint(notes: memory.Memory) -> None:
    if notes.on and not notes.name and notes.others():
        print(f"Agents of {', '.join(notes.others()[:5])} left shared memory in this project.")
        print("To let your agents read it, and share your new tasks too: /memory share <your name>")


def change_memory(argument: str) -> None:
    project = tool.PROJECT_ROOT
    notes = memory.Memory(project)
    action, _, value = argument.partition(" ")
    action, value = action.lower(), value.strip()
    if not action:
        show_memory(notes, notes.records)
        sharing_hint(notes)
    elif action == "find" and value:
        print(notes.recall(value))
    elif action == "rule" and value:
        notes.save(value, "rule", "", "", [])
        print("Every agent gets this rule from now on.")
    elif action == "forget" and value:
        record_id = value.lstrip("#")
        removed = notes.forget(record_id) if re.fullmatch(r"[0-9a-f]{8}", record_id) else 0
        print("Deleted." if removed else "You have no such task. /memory shows the ids.")
    elif action == "clear":
        if input("Delete everything you saved about this project? This cannot be undone. [y/N] ").strip().lower() in {"y", "yes"}:
            print(f"{notes.forget()} tasks deleted. If you put shared memory in git, its history still has them.")
    elif action in {"on", "off"}:
        save_project_memory(project, off=action == "off")
        print("New tasks are saved again." if action == "on" else "New tasks are not saved. Older ones stay until /memory clear.")
    elif action == "share" and value.lower() == "off":
        save_project_memory(project, share="")
        print(f"New tasks stay on this computer. What you shared before is still in {notes.shared_folder}.")
    elif action == "share" and value in notes.others():
        print("Someone else in this project uses that name. Choose another one.")
    elif action == "share" and re.fullmatch(r"[\w-]{1,30}", value):
        save_project_memory(project, share=value, shared_as=value, off=False)
        print(f"New tasks are also saved in {notes.shared_folder}, for everyone who can open this project.")
        print("Recognised keys and passwords are removed first. Check the folder before you put it in git.")
        print("With an online model, that service also receives the parts of this memory that your agents read.")
    else:
        print(MEMORY_HELP)


def choose_command(title: str, menu: Dict[str, str]) -> str:
    """A menu of commands. Returns what the user could also have typed."""
    choices = [questionary.Choice(f"{command:<10} {about}", value=command) for command, about in menu.items()]
    command = questionary.select(title, choices=[*choices, questionary.Choice("Back", value="")]).ask() or ""
    if command in ARGUMENTS:
        value = input(ARGUMENTS[command]).strip()
        return f"{command} {value}" if value else ""
    return command


def is_command(name: str) -> bool:
    return f"/{name}" in {*MENU, *SETTINGS, *MORE_COMMANDS}


def keep_skill(skill: skills.Skill) -> None:
    """Show a skill and save it when the user agrees."""
    if is_command(skill.name):
        print(f"/{skill.name} is already a command. Give the skill another name.")
        return
    print(f"\n{paint(skill.name, 'bold')}: {skill.description}\n\n{skill.text}\n")
    print("Your agents will follow this text. It cannot give them more rights.")
    if skills.find(skill.name):
        print(f"This replaces your skill {skill.name}.")
    if input("Save this skill? [y/N] ").strip().lower() in {"y", "yes"}:
        print(f"Saved in: {skills.save(skill)}\nYour agents use it when it fits. To be sure, type: /{skill.name} <your request>")
    else:
        print("Not saved.")


def write_skill() -> None:
    name = input("Name, for example code-style: ").strip()
    if not name:
        return
    about = input("When should your agents use it? ").strip()
    print("Write the instructions. An empty line ends them.")
    lines = []
    while line := input("  ").rstrip():
        lines.append(line)
    keep_skill(skills.read(f"---\ndescription: {about}\n---\n" + "\n".join(lines), name))


def manage_skills(argument: str) -> None:
    action, _, value = argument.partition(" ")
    action, value = action.lower(), value.strip().strip("\"'")
    try:
        if action == "new":
            write_skill()
        elif action == "add" and value:
            keep_skill(skills.load(Path(value).expanduser()))
        elif action:
            print(SKILL_HELP)
        else:
            skills_menu()
    except (ValueError, OSError) as error:
        print(error)


def skills_menu() -> None:
    new, add, back = "Write a new skill", "Add a skill from a file or folder", "Back"
    mine = {f"{skill.name}: {skill.description[:70]}": skill for skill in skills.installed()}
    choice = questionary.select("Your skills" if mine else "You have no skills yet", choices=[*mine, new, add, back]).ask()
    if choice == new:
        write_skill()
    elif choice == add:
        path = input("File or folder: ").strip().strip("\"'")
        if path:
            keep_skill(skills.load(Path(path).expanduser()))
    elif choice in mine:
        skill = mine[choice]
        print(f"\n{skill.text}\n\nTo use it, type: /{skill.name} <your request>")
        delete = "Delete it"
        if questionary.select(skill.name, choices=["Keep it", delete]).ask() == delete:
            skills.remove(skill.name)
            print("Deleted.")


def ask_permission(question: str) -> bool:
    with dashboard.paused():
        print(f"\n{paint('PERMISSION NEEDED', 'bold', 'yellow')}\n{app_ui.plain(question)}")
        try:
            return input("Allow it this time? [y/N] ").strip().lower() in {"y", "yes"}
        except (EOFError, KeyboardInterrupt):
            return False


def approve_changes(changes: dict, warning: str = "") -> bool:
    with dashboard.paused(come_back=False):  # The work is over.
        return preview.approve_changes(changes, warning)


def show_progress(message: str) -> None:
    member = agent_utils.current_member.get()
    dashboard.message(f"  [{member.name}] {message.strip()}" if member else message)


def show_privacy() -> None:
    settings = load_settings()
    local = llm.is_local(settings.base_url)
    print(f"Your code goes to: {privacy.where_data_goes(settings.base_url, local)}")
    print(f"Passwords and keys hidden from the model in this session: {privacy.hidden_count()}")
    print("""Always on:
  - Secret files (.env, private keys, .git, cloud logins) cannot be read, changed or copied.
  - Keys and passwords written inside code are replaced before anything is sent to a model.
    Unusual ones can be missed, and names, emails and other personal data are not hidden.
  - Agents work only inside this project folder and cannot run programs.
  - Running tests and searching the web need your yes, every time.
  - LangSmith conversation uploads are switched off.
  - Agents change a temporary copy without your secret files. You see every change before it
    reaches your project. The copy is deleted afterwards.
    (Projects over 500 MB are too large to copy: there, changes you decline are undone.)
  - Work that is not approved is undone. A copy stays in your temporary folder.
Saved on this computer: your model choice, project notes, team, skills, and your API key only if you agreed.
The model you chose reads the names of your skills with every task, and the text of a skill when it is used.""")
    notes = memory.Memory(tool.PROJECT_ROOT)
    if not notes.on:
        print("Project memory: off, nothing is saved.")
        return
    print(f"Project memory: {len(notes.records)} tasks in {notes.file}")
    print("  Your requests and the agents' reports, without recognised keys and passwords. Not your code.")
    print("  The agents, and so the model you chose, read the parts that fit their work. /memory help shows how to delete it.")
    print(f"  Shared with everyone who can open the project, as {notes.name}." if notes.name else "  Not shared with anyone else.")


def show_status(notes: str) -> None:
    settings = load_settings()
    model = settings.coding_model
    if model == llm.AUTO:
        current = llm.current_auto_model()
        model = f"auto, now using {current}" if current else "auto"
    print(f"Model:   {model}  ({settings.base_url})")
    if hardware.is_this_computer(settings.base_url):
        print(f"Card:    {hardware.describe_card()}")
    print(f"Project: {tool.PROJECT_ROOT}")
    print(f"Team:    {teams.describe_team(project_team(tool.PROJECT_ROOT) or {})}")
    print(f"Privacy: {privacy.where_data_goes(settings.base_url, llm.is_local(settings.base_url))}")
    print(f"About:   {notes or 'nothing yet, use /about to tell me'}")
    remembered = memory.Memory(tool.PROJECT_ROOT)
    print(f"Memory:  {len(remembered.records)} earlier tasks" + ("" if remembered.on else ", saving is off"))


def recover_from(problem: str) -> bool:
    """A model failed: let the user decide. Returns True to run the request again."""
    print(f"\n{problem}")
    again, auto, other, stop = "Try again", "Auto: let DEX-AGENT pick a working model", "Choose another model", "Stop"
    using_auto = load_settings().coding_model == llm.AUTO
    choice = questionary.select(
        "What should I do?", choices=[again, other, stop] if using_auto else [auto, again, other, stop]
    ).ask()
    if choice == again:
        llm.try_all_again()
    elif choice == auto:
        change_model_name(llm.AUTO)
    elif choice == other:
        return model_setup.change_model()
    return choice in {again, auto}


def run_request(user_input: str, notes: str) -> dict:
    while True:
        about = f"What the user said about the project: {notes}" if notes else ""
        team = project_team(tool.PROJECT_ROOT)
        with dashboard.live(user_input, load_settings().coding_model):
            report = teams.run_team(user_input, team or {}, about)
        problem = report.get("model_problem")
        # The supervisor has undone any half-finished changes, so the request can safely start over.
        if not problem or not recover_from(problem):
            return report


def show_report(report: dict) -> None:
    heading, _, rest = app_ui.plain(format_supervisor_report(report)).partition("\n")
    if report["status"] == "complete":
        mark, colour = "✓ ", "green"
    elif report["status"] in {"needs_input", "declined", "stopped"} or report.get("progress"):
        mark, colour = "● ", "yellow"
    else:
        mark, colour = "✗ ", "red"
    if report.get("agent_used") == "task_agent" and report["status"] == "complete":
        print(f"\n{heading}" + (f"\n{rest}" if rest else ""))  # An answer needs no mark.
    else:
        print(f"\n{paint(mark + heading, 'bold', colour)}" + (f"\n{rest}" if rest else ""))


def chat() -> None:
    notes = load_notes()
    load_team()
    pending_request = ""
    print()
    show_status(notes)
    sharing_hint(memory.Memory(tool.PROJECT_ROOT))
    print("\nWhat do you want to do? Type / for the menu, or /help for examples.")

    while True:
        settings = load_settings()
        place = "your computer" if llm.is_local(settings.base_url) else "online model"
        print("\n" + rule(f"{tool.PROJECT_ROOT.name}  |  {settings.coding_model}  |  {place}"))
        known = {**MENU, **{f"/{skill.name}": f"skill: {skill.description}" for skill in skills.installed()}}
        if teams.paused_request():
            known["/continue"] = "go on with the interrupted work"
        user_input = app_ui.ask_line("your answer (or 'cancel')> " if pending_request else "dex> ", known).strip()
        if user_input == "/":
            user_input = choose_command("What do you need?", MENU)
        if user_input.lower() == "/settings":
            user_input = choose_command("Settings", SETTINGS)
        command, _, argument = user_input.partition(" ")
        command, argument = command.lower(), argument.strip()
        if user_input.lower() in EXIT_WORDS:
            return
        if not user_input:
            continue
        if command == "/help":
            print(HELP)
        elif command == "/status":
            show_status(notes)
        elif command == "/skills":
            manage_skills(argument)
        elif command in {"/memory", "/clear"}:
            change_memory("clear" if command == "/clear" else argument)
        elif command == "/model":
            if not model_setup.change_model():
                print("Model not changed.")
        elif command == "/auto":
            change_model_name(llm.AUTO)
            print("Auto mode is on.")
        elif command == "/project":
            before = tool.PROJECT_ROOT
            if argument and choose_project_root(argument) and tool.PROJECT_ROOT != before:
                pending_request = ""
                teams.forget_paused()
                notes = load_notes()
                load_team()
            show_status(notes)
            sharing_hint(memory.Memory(tool.PROJECT_ROOT))
        elif command == "/privacy":
            show_privacy()
        elif command == "/team":
            if not argument:
                print(f"Team now: {teams.describe_team(project_team(tool.PROJECT_ROOT) or {})}")
                argument = input("New team, for example 5 subagents, 2 evaluators, 1 tester (Enter keeps it): ").strip()
            if argument and choose_team(argument) is None:
                print("I did not understand that. Example: /team 5 subagents, 2 evaluators, 1 tester")
        elif command in {"/about", "/stack"}:
            if command == "/stack":
                ecosystem, framework, language = get_project_setup()
                if not all((ecosystem, framework, language)):
                    print("Nothing changed.")
                    continue
                argument = f"Ecosystem: {ecosystem}, framework: {framework}, language: {language}"
            if argument:
                notes = argument
                save_project_notes(tool.PROJECT_ROOT, notes)
            show_status(notes)
        elif command == "/continue" and not teams.paused_request():
            print("There is no interrupted work.")
        elif command.startswith("/") and command != "/continue" and not skills.find(command[1:]):
            print(f"Unknown command {command}. Type / to see the menu.")
        elif command.startswith("/") and command != "/continue" and not argument:
            print(f"Add what you want, for example: {command} Add a login page")
        elif pending_request and user_input.lower() == "cancel":
            pending_request = ""
            teams.forget_paused()
        elif not pending_request and is_team_wish(user_input):
            choose_team(user_input)
        elif teams.read_assignments(user_input) and not project_team(tool.PROJECT_ROOT):
            print("You have no team yet. Example: /team 2 workers, 1 evaluator, 1 tester")
        else:
            if command == "/continue":
                user_input = teams.paused_request()
            elif command.startswith("/"):
                user_input = skills.request_with(command[1:], argument)
            if pending_request and command != "/continue":
                user_input = f"{pending_request}\nUser's answer: {user_input}"
            if command != "/continue":
                warning = hardware.task_warning(user_input, _model_in_use(), load_settings().base_url)
                if warning:
                    print(paint(warning, "yellow"))
            try:
                report = run_request(user_input, notes)
            except Exception as error:  # Keep the chat open; the supervisor has already undone any changes.
                print(f"Something went wrong: {error}")
                continue
            pending_request = report.get("pending_request", "")
            show_report(report)


def main(project_folder: str = "") -> None:
    logging.getLogger("supervisor").addHandler(logging.NullHandler())  # The chat shows problems itself.
    agent_utils.show_progress = show_progress
    agent_utils.ask_permission = ask_permission
    agent_utils.approve_changes = approve_changes
    app_ui.prepare_terminal()
    try:
        launch_app_ui()
        if prepare_model() and choose_project_root(project_folder):
            chat()
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        teams.forget_paused()
    print("Goodbye.")


def run() -> None:
    """Entry point of the installed `dex` command."""
    main(" ".join(sys.argv[1:]))


if __name__ == "__main__":
    run()
