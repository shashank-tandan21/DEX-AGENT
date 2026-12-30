import logging
import os
import re
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, Iterable, List

import agent_utils
import dashboard
import tool
from agent import run_agent
from coding_agent import run_coding_agent
from task_agent import run_task_agent
from review_agent import run_review_agent
from langchain_core.messages import SystemMessage
from llm import ModelError
from undo import ChangeJournal

MAX_REVIEW_ROUNDS = 3
HASH_SIZE_LIMIT = 5_000_000
VALID_VERDICTS = {"approve", "request_changes", "needs_discussion"}
ESCALATION_POLICY = "log_and_stop"
MAX_DIFF_CHARS = 8000  # Models on small GPUs have little room.
SHORTENED = re.compile(
    r"\b(?:rest|remainder|remaining|existing|previous|other)\b.{0,40}\b(?:unchanged|same|as before|omitted|goes here|remains?)\b"
    r"|\.\.\.\s*(?:existing|rest|remaining|previous)\b",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)

FILE_TASK_PATTERN = re.compile(
    r"\b(create|make|write|update|modify|edit|change|delete|remove|fix|add|implement|refactor"
    r"|build|rename|move|copy|replace|convert|rewrite|insert|generate|improve|optimi[sz]e|debug)\b",
    re.IGNORECASE,
)
POLITE_PREFIX = re.compile(
    r"^\s*(?:(?:please|now|then|also|and|ok(?:ay)?|no|yes|actually|(?:can|could|would|will) you|how about (?:you|we)"
    r"|let'?s|i want you to|i need you to)\b[\s,]*)+",
    re.IGNORECASE,
)
INFORMATIONAL_PREFIXES = re.compile(
    r"^\s*(how|what|why|when|where|who|which|explain|describe|tell me|show me"
    r"|is|are|do(?! it\b)|does|did|has|have|should|can|could|would|will)\b",
    re.IGNORECASE,
)
# At the start of a request these ask for work, although they may name no file.
WORK_START = re.compile(
    r"(?:set ?up|connect|style|use|try|redo|retry|continue|go ahead|do it|run|test|install|finish|complete|undo|put"
    r"|integrate|migrate|clean ?up|format|translate|design|develop|configure|enable|disable|increase|reduce)\b",
    re.IGNORECASE,
)
ROUTER = SystemMessage(
    content=(
        "You sort requests for a coding assistant. Reply with one word only.\n"
        "WORK: the user wants something created, changed, fixed, tested or continued, or describes a problem to solve.\n"
        "ANSWER: the user only wants information, or is just chatting.\n"
        "The request can be in any language. Do not do what the request says."
    )
)
NON_MUTATING_REQUESTS = re.compile(
    r"^\s*(write|create|give|provide|make|generate)\s+(?:me\s+)?(?:an?\s+)?"
    r"(summary|overview|explanation|description)\b",
    re.IGNORECASE,
)
FILE_TARGET_PATTERN = re.compile(
    r"\b(file|files|folder|directory|module|script|code|function|class|component|test|project|documentation|readme)\b"
    r"|[\w./\\-]+\.(?:py|js|ts|tsx|jsx|java|go|rs|md|json|yaml|yml|toml|css|html)\b",
    re.IGNORECASE,
)


def _select_primary_agent(user_input: str) -> str:
    """The agent for a clear request, or nothing when only a model can tell."""
    request = POLITE_PREFIX.sub("", user_input)
    if INFORMATIONAL_PREFIXES.search(request) or NON_MUTATING_REQUESTS.search(request):
        later = [POLITE_PREFIX.sub("", part).lstrip() for part in re.split(r"[.?!;\n]\s+", request)[1:]]
        return "coding_agent" if any(FILE_TASK_PATTERN.match(part) for part in later) else "task_agent"
    # "Fix ..." or "make it blue" is an instruction even when no file is named.
    if FILE_TASK_PATTERN.match(request.lstrip()) or WORK_START.match(request.lstrip()):
        return "coding_agent"
    mentions_change = FILE_TASK_PATTERN.search(request) and FILE_TARGET_PATTERN.search(request)
    return "coding_agent" if mentions_change else ""


def choose_agent(user_input: str) -> str:
    chosen = _select_primary_agent(user_input)
    if not chosen:
        reply = str(_latest_message_content(run_agent("router", ROUTER, user_input)))
        # When in doubt, work: the user sees every change before it is kept.
        chosen = "task_agent" if re.search(r"\bANSWER\b", reply) and "WORK" not in reply else "coding_agent"
    return chosen


def _latest_message_content(result: Dict[str, Any]) -> str:
    messages = result.get("messages", [])
    if not messages:
        return ""
    last_message = messages[-1]
    return getattr(last_message, "content", "") or ""


def _normalize_labels(text: str) -> str:
    """Turn labels such as '**VERDICT:** approve' into 'VERDICT: approve'."""
    return re.sub(
        r"(?im)^[ \t#*_`>-]*(VERDICT|SUMMARY|ISSUES|STATUS|FILES|QUESTION)[*_`]*[ \t]*:[*_`]*[ \t]*",
        lambda match: f"{match.group(1).upper()}: ",
        text,
    )


def _extract_field(text: str, field_name: str) -> str:
    pattern = rf"(?im)^{re.escape(field_name)}\s*:\s*(?!(?:VERDICT|SUMMARY|ISSUES|STATUS|FILES|QUESTION)\s*:)(.+)$"
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""


def _extract_verdict(text: str) -> str:
    verdict = _extract_field(text, "VERDICT").strip("*_`. ").lower()
    return verdict if verdict in VALID_VERDICTS else ""


def _extract_files(text: str) -> str:
    files = _extract_field(text, "FILES")
    return "" if files.strip(" .").lower() in {"none", "n/a"} else files


def _extract_question(text: str, changed_files: str) -> str:
    if _extract_field(text, "STATUS").lower().startswith("question"):
        return _extract_field(text, "QUESTION") or text
    # Small models often ask in plain text instead of using the format.
    if not changed_files and not _extract_files(text) and text.rstrip().endswith("?"):
        return text.strip()
    return ""


def _parse_review_response(text: str) -> tuple[str, str]:
    verdict = _extract_verdict(text)
    summary = _extract_field(text, "SUMMARY")
    if not verdict:
        return "", "VERDICT must be approve, request_changes, or needs_discussion."
    if not summary:
        return "", "SUMMARY must contain a non-empty sentence."
    issues = re.search(r"(?ims)^ISSUES\s*:\s*(\S.*)", text)
    if not issues:
        return "", "ISSUES section is missing or empty."
    first_issue = issues.group(1).splitlines()[0].strip(" -*.")
    no_issues = re.fullmatch(
        r"(none|n/a|nothing)( found| identified)?|no (\w+ )*issues?( found)?", first_issue, re.IGNORECASE
    )
    if verdict == "approve" and not no_issues:
        return "request_changes", ""
    return verdict, ""


def _fingerprint(path: Path) -> str:
    info = path.stat()
    if info.st_size > HASH_SIZE_LIMIT:  # Reading large data files every round is too slow.
        return f"{info.st_size}:{info.st_mtime_ns}"
    return sha256(path.read_bytes()).hexdigest()


def _project_snapshot() -> Dict[str, str]:
    snapshot: Dict[str, str] = {}
    for folder, subfolders, names in os.walk(tool.PROJECT_ROOT):
        subfolders[:] = [name for name in subfolders if name not in tool.IGNORED_DIRS]
        for name in names:
            path = Path(folder) / name
            if path.is_file():
                try:
                    fingerprint = _fingerprint(path)
                except OSError:
                    fingerprint = "unreadable"
                snapshot[str(path.relative_to(tool.PROJECT_ROOT))] = fingerprint
    return snapshot


def _claimed_files(files_text: str, changed: Iterable[str]) -> List[str]:
    """Paths in the agent's report besides the really changed ones. Small models add notes, brackets and 'and'."""
    text = files_text.replace("\\", "/")
    for name in sorted((name.replace("\\", "/") for name in changed), key=len, reverse=True):
        text = re.sub(rf"(?<![\w./-])(?:\./)?{re.escape(name)}(?!\w)", " ", text)
    claimed = []
    for part in re.split(r"[,;\n]|\s+(?:and|&)\s+", text):
        part = re.sub(r"\s+(?:\(.*|[-–—:=>]+\s.*)$", "", part.strip().removeprefix("- ")).strip("`*'\"[]()<> ")
        if re.fullmatch(r"\S*(?:/\S+|\.\w+)", part):
            claimed.append(part)
    return claimed


def _verify_coding_result(files_text: str, before: Dict[str, str], changed: Iterable[str] = ()) -> str:
    issues: List[str] = []
    for relative_path in [*changed, *_claimed_files(files_text, changed)]:
        path = (tool.PROJECT_ROOT / relative_path).resolve()
        if not path.is_relative_to(tool.PROJECT_ROOT):
            issues.append(f"Reported path is outside the project: {relative_path}")
            continue
        key = str(path.relative_to(tool.PROJECT_ROOT))
        if not path.is_file():
            if key in before:
                continue  # The file existed before, so this is a deletion.
            issues.append(f"Reported file does not exist: {relative_path}")
            continue
        if before.get(key) == _fingerprint(path):
            issues.append(f"Reported file was not changed: {relative_path}")
            continue
        if path.suffix.lower() == ".py":
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except (OSError, SyntaxError, UnicodeError) as error:
                issues.append(f"Python verification failed for {relative_path}: {error}")

    return " ".join(dict.fromkeys(issues))


def _count_lines(diff: List[str]) -> tuple[int, int]:
    return sum(line.startswith("+") for line in diff), sum(line.startswith("-") for line in diff)


def _find_shortened_files(changes: Dict[str, tuple[str, List[str]]]) -> str:
    """Small models sometimes replace most of a file with a comment such as '# rest unchanged'."""
    issues = []
    for name, (_, diff) in changes.items():
        added, removed = _count_lines(diff)
        if removed > added and any(line.startswith("+") and SHORTENED.search(line) for line in diff):
            issues.append(f"{name} was shortened: {removed} lines were removed. Write the complete file.")
    return " ".join(issues)


def _describe_changes(changes: Dict[str, tuple[str, List[str]]]) -> str:
    counts, diffs = [], []
    for name, (_, diff) in changes.items():
        added, removed = _count_lines(diff)
        counts.append(f"{name}: {added} lines added, {removed} lines removed")
        diffs.append("\n".join([f"--- {name}", *diff]))
    text = "\n".join(diffs)
    if len(text) > MAX_DIFF_CHARS:
        text = f"{text[:MAX_DIFF_CHARS]}\n(The diff is longer. Read the files for the rest.)"
    return "\n".join(counts) + f"\n\nDiff:\n{text}"


def vote_of(text: str) -> str:
    return _parse_review_response(_normalize_labels(text))[0] or "unclear"


def _run_coder(crew: Any, task: str) -> str:
    if crew:
        return crew.code(task)
    dashboard.set_state("waiting", "reviewer")
    dashboard.set_state("working", "coder")
    text = _latest_message_content(run_coding_agent(task))
    dashboard.set_state("done", "coder")
    return text


def _run_reviewer(crew: Any, task: str) -> str:
    if crew:
        return _normalize_labels(crew.review(task))
    dashboard.set_state("working", "reviewer")
    text = _normalize_labels(_latest_message_content(run_review_agent(task)))
    dashboard.set_state(vote_of(text), "reviewer")
    return text


def _log_escalation(round_number: int, reason: str) -> None:
    logger.warning(
        "Supervisor escalation at round %s; policy=%s; reason=%s",
        round_number,
        ESCALATION_POLICY,
        reason,
    )


def _changed_files(before: Dict[str, str], after: Dict[str, str]) -> str:
    return ", ".join(_changed_list(before, after))


def _changed_list(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    changed = [
        path for path, digest in after.items()
        if before.get(path) != digest
    ]
    changed.extend(path for path in before if path not in after)
    return sorted(changed)


def _format_history(history: List[Dict[str, str]]) -> str:
    lines: List[str] = []
    for item in history:
        lines.append(f"Round {item['round']}: {item['verdict']}")
        if item.get("files"):
            lines.append(f"  Files: {item['files']}")
        if item.get("review_summary"):
            lines.append(f"  Review: {item['review_summary']}")
    return "\n".join(lines)


def _direct_task_report(task_text: str) -> Dict[str, Any]:
    return {
        "status": "complete",
        "rounds": 1,
        "verdict": "not_applicable",
        "agent_used": "task_agent",
        "coding_summary": task_text,
        "review_summary": "Review skipped because this request does not change project files.",
        "history": [
            {
                "round": "1",
                "verdict": "not_applicable",
                "files": "",
                "review_summary": "No file changes requested.",
                "agent": "task_agent",
            }
        ],
    }


@dataclass
class Progress:
    """Where a task stands, so it can go on after a failed model or a question to the user."""

    journal: ChangeJournal
    revision_task: str = ""  # What the coder gets in this round.
    round: int = 1
    task_start: Dict[str, str] | None = None
    round_start: Dict[str, str] | None = None
    coding_text: str = ""  # Set when the coder has finished this round.
    history: List[Dict[str, str]] = field(default_factory=list)

    def next_round(self, revision_task: str) -> None:
        self.revision_task, self.round_start, self.coding_text = revision_task, None, ""
        self.round += 1


def failed_task_report(error: Exception) -> Dict[str, Any]:
    _log_escalation(1, "task agent failure")
    return {
        "status": "escalated",
        "rounds": 1,
        "verdict": "needs_discussion",
        "agent_used": "task_agent",
        "coding_summary": f"STATUS: error\nSUMMARY: Agent execution failed: {error}",
        "review_summary": "The task agent failed before completing the request.",
        "history": [],
        "model_problem": str(error) if isinstance(error, ModelError) else "",
    }


def run_supervisor(
    user_input: str,
    lang_require: str = "",
    max_rounds: int = MAX_REVIEW_ROUNDS,
    crew: Any = None,
    agent: str = "",
    progress: Progress | None = None,
    can_pause: bool = False,
) -> Dict[str, Any]:
    """Run one task. File changes stay only when the task completes. A crew replaces the single coder and reviewer.

    With can_pause, a failed model or a question leaves the files as they are and returns the progress to go on from.
    """
    progress = progress or Progress(ChangeJournal(tool.PROJECT_ROOT))
    tool.journal = journal = progress.journal
    try:
        report = _run_task(user_input, lang_require, max_rounds, crew, agent, progress)
        paused = report["status"] == "needs_input" or report.get("model_problem")
        if paused and can_pause and report["agent_used"] != "task_agent":
            return {**report, "progress": progress}
        changes = journal.changes()
        if report["status"] == "complete":
            if changes and not agent_utils.approve_changes(changes, report.get("concerns", "")):
                report["status"] = "declined"
        elif report.get("reviewed") and changes:  # The reviewers can be wrong, so the user has the last word.
            if agent_utils.approve_changes(changes, f"The reviewers did NOT approve this work.\n{report['review_summary']}"):
                report.update(status="complete", accepted_by_user=True)
        report["changes"] = {name: _count_lines(diff) for name, (_, diff) in changes.items()}
    except KeyboardInterrupt:
        report = {
            "status": "stopped",
            "verdict": "not_applicable",
            "coding_summary": "Stopped by the user.",
            "history": [],
        }
    except BaseException:
        journal.undo()
        raise
    finally:
        tool.journal = None

    if report["status"] == "complete":
        journal.discard()
        return report
    undo = journal.undo()
    changed = report["history"][-1]["files"].split(", ") if report["history"] else []
    recorded = {str(path.relative_to(journal.root)) for path in journal.originals}
    undo["untracked"] = [name for name in changed if name and name not in recorded]
    report["undo"] = undo
    return report


def _run_task(
    user_input: str,
    lang_require: str,
    max_rounds: int,
    crew: Any,
    agent: str,
    progress: Progress,
) -> Dict[str, Any]:
    if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or max_rounds < 1:
        raise ValueError("max_rounds must be a positive integer")
    history = progress.history
    coding_text = ""
    review_text = ""
    changed_files = ""
    task_context = f"Project setup context:\n{lang_require or 'not provided'}\n\n"
    progress.revision_task = progress.revision_task or f"{task_context}User request:\n{user_input}"
    try:
        primary_agent = agent or choose_agent(user_input)
    except Exception as error:
        return failed_task_report(error)

    if primary_agent == "task_agent":
        agent_utils.show_progress("Thinking...")
        dashboard.set_state("working", "assistant")
        try:
            task_result = run_task_agent(progress.revision_task)
        except Exception as error:
            return failed_task_report(error)
        return _direct_task_report(_latest_message_content(task_result))

    for round_number in range(progress.round, max_rounds + 1):
        if progress.round_start is None:
            progress.round_start = _project_snapshot()
        if progress.task_start is None:
            progress.task_start = progress.round_start
        before_snapshot, task_start = progress.round_start, progress.task_start
        try:
            if not progress.coding_text:
                agent_utils.show_progress(
                    "Working on it..." if round_number == 1 else f"Fixing the problems (round {round_number})..."
                )
                progress.coding_text = _normalize_labels(_run_coder(crew, progress.revision_task))
            coding_text = progress.coding_text
        except Exception as error:
            changed_files = _changed_files(task_start, _project_snapshot())
            coding_text = f"STATUS: error\nSUMMARY: Agent execution failed: {error}"
            if changed_files:
                coding_text += f"\nFILES CHANGED BEFORE THE FAILURE: {changed_files}"
            review_text = "VERDICT: needs_discussion\nSUMMARY: The task agent failed before completing the request.\nISSUES:\n- Agent execution failed."
            history = [
                *history,
                {
                    "round": str(round_number),
                    "verdict": "needs_discussion",
                    "files": changed_files,
                    "review_summary": "The task agent failed before completing the request.",
                    "agent": primary_agent,
                },
            ]
            _log_escalation(round_number, "primary agent failure")
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": "needs_discussion",
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "model_problem": str(error) if isinstance(error, ModelError) else "",
            }
        after_snapshot = _project_snapshot()
        reported_files = _extract_files(coding_text)
        round_files = _changed_files(before_snapshot, after_snapshot)
        # The filesystem, not the agent's report, decides what gets reviewed.
        changed_files = _changed_files(task_start, after_snapshot)

        question = _extract_question(coding_text, round_files)
        if question:
            progress.coding_text = ""  # The coder goes on when the answer is there.
            review_text = "Waiting for the user's answer."
            history = [
                *history,
                {
                    "round": str(round_number),
                    "verdict": "needs_discussion",
                    "files": changed_files,
                    "review_summary": review_text,
                    "agent": primary_agent,
                },
            ]
            return {
                "status": "needs_input",
                "rounds": round_number,
                "verdict": "needs_discussion",
                "agent_used": primary_agent,
                "coding_summary": question,
                "review_summary": review_text,
                "history": history,
                "pending_request": f"{user_input}\nYou asked: {question}",
            }

        if not changed_files and _extract_field(coding_text, "STATUS").lower().startswith("unchanged"):
            summary = "No files needed to change."
            history.append(
                {
                    "round": str(round_number),
                    "verdict": "not_applicable",
                    "files": "",
                    "review_summary": summary,
                    "agent": primary_agent,
                }
            )
            return {
                "status": "complete",
                "rounds": round_number,
                "verdict": "not_applicable",
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": summary,
                "history": history,
            }

        changed_names = _changed_list(task_start, after_snapshot)
        verification_issue = _verify_coding_result(reported_files, task_start, changed_names)
        if not round_files:
            verification_issue = verification_issue or (
                "The coding agent did not change any project files. Use the file tools to make the change. "
                "If nothing needs to change, return STATUS: unchanged and explain why in SUMMARY."
            )
        changes = tool.journal.changes() if tool.journal else {}
        verification_issue = " ".join(filter(None, [verification_issue, _find_shortened_files(changes)]))

        if verification_issue:
            review_text = (
                "VERDICT: request_changes\n"
                f"SUMMARY: {verification_issue}\n"
                f"ISSUES:\n- {verification_issue}"
            )
            history.append(
                {
                    "round": str(round_number),
                    "verdict": "request_changes",
                    "files": changed_files,
                    "review_summary": verification_issue,
                    "agent": primary_agent,
                }
            )
            progress.next_round(
                f"{task_context}"
                f"Original user request:\n{user_input}\n\n"
                f"Latest task agent summary:\n{coding_text}\n\n"
                f"Mechanical verification failures:\n{verification_issue}\n\n"
                "Fix every mechanical verification failure before returning the required structured summary."
            )
            continue

        touched_files = ", ".join(
            path if path in after_snapshot else f"{path} (deleted)" for path in changed_names
        )
        review_task = (
            "Review the implementation below and verify it matches the user request.\n\n"
            f"Project setup context:\n{lang_require or 'not provided'}\n\n"
            f"User request:\n{user_input}\n\n"
            f"Primary agent: {primary_agent}\n\n"
            f"Task agent summary:\n{coding_text}\n\n"
            f"Touched files: {touched_files}\n\n"
            f"What changed:\n{_describe_changes(changes)}\n\n"
            "Supervisor verification: changes confirmed on disk\n\n"
            "Judge the change and return the required structured verdict. Read more files only where the diff is not enough."
        )
        agent_utils.show_progress("Reviewing the changes...")
        try:
            review_text = _run_reviewer(crew, review_task)
            verdict, parsing_issue = _parse_review_response(review_text)
            if parsing_issue:
                # The format is the reviewer's mistake, so ask the reviewer again, not the coder.
                review_text = _run_reviewer(
                    crew,
                    f"{review_task}\n\nYour previous response was rejected: {parsing_issue} "
                    "Return only the required structure.",
                )
                verdict, parsing_issue = _parse_review_response(review_text)
        except Exception as error:
            review_text = (
                "VERDICT: needs_discussion\n"
                "SUMMARY: The review agent failed before returning a verdict.\n"
                f"ISSUES:\n- Review agent execution failed: {error}"
            )
            model_problem = str(error) if isinstance(error, ModelError) else ""
            verdict = "needs_discussion"
            review_summary = _extract_field(review_text, "SUMMARY")
            history = [
                *history,
                {
                    "round": str(round_number),
                    "verdict": verdict,
                    "files": changed_files,
                    "review_summary": review_summary,
                    "agent": primary_agent,
                },
            ]
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "model_problem": model_problem,
            }
        if parsing_issue:
            verdict = "needs_discussion"
            review_text = (
                "VERDICT: needs_discussion\n"
                "SUMMARY: Reviewer response could not be parsed.\n"
                f"ISSUES:\n- {parsing_issue}"
            )
        review_summary = _extract_field(review_text, "SUMMARY")

        history.append(
            {
                "round": str(round_number),
                "verdict": verdict or "unknown",
                "files": changed_files,
                "review_summary": review_summary,
                "agent": primary_agent,
            }
        )

        if verdict == "approve":
            return {
                "concerns": crew.concerns if crew else "",
                "status": "complete",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
            }

        if verdict == "needs_discussion":
            _log_escalation(round_number, "review requested discussion")
            return {
                "reviewed": True,
                "status": "escalated",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
            }

        progress.next_round(
            f"{task_context}"
            f"Original user request:\n{user_input}\n\n"
            f"Latest task agent summary:\n{coding_text}\n\n"
            f"Review feedback:\n{review_text}\n\n"
            "Fix every blocking issue listed by the reviewer, keep the working changes, and return the required structured summary."
        )

    _log_escalation(max_rounds, "maximum review rounds reached")
    return {
        "reviewed": not verification_issue,  # Work that fails the mechanical checks is never offered to the user.
        "status": "escalated",
        "rounds": max_rounds,
        "verdict": "request_changes",
        "agent_used": primary_agent,
        "coding_summary": coding_text,
        "review_summary": review_text,
        "history": history,
    }


def format_supervisor_report(report: Dict[str, Any]) -> str:
    coding_text = report.get("coding_summary", "")
    review_text = report.get("review_summary", "")
    summary = _extract_field(coding_text, "SUMMARY") or coding_text
    lines: List[str] = []
    if report["status"] in {"needs_input", "stopped"} or report.get("agent_used") == "task_agent":
        lines.append(summary if report["status"] != "complete" else coding_text)
    elif report["status"] == "declined":
        lines.append("Not applied. Tell me what to do differently, and I will try again.")
    elif report["status"] == "complete":
        rounds = report["rounds"]
        if not report["history"][-1]["files"]:
            return f"Nothing needed to change: {summary}"
        lines.append(f"Done: {summary}")
        counts = report.get("changes", {})
        files = report["history"][-1]["files"].split(", ")
        lines.append("Files: " + ", ".join(f"{n} (+{counts[n][0]} -{counts[n][1]} lines)" if n in counts else n for n in files))
        if report.get("accepted_by_user"):
            lines.append("Review: not approved by the reviewers. You accepted it anyway.")
        else:
            lines.append(f"Review: approved after {rounds} round{'s' if rounds > 1 else ''}.")
    elif report.get("progress"):
        lines.append(f"Paused: {report['model_problem']}")
        lines.append("The finished part is kept until you close the app or start other work. Type /continue to go on.")
    else:
        lines.append("Not completed.")
        lines.append(f"Coder: {summary}")
        lines.append(f"Reviewer: {_extract_field(review_text, 'SUMMARY') or review_text}")
        lines.append(_format_history(report["history"]))
    undo = report.get("undo", {})
    if undo.get("restored"):
        lines.append(f"Undone, files are as they were before: {', '.join(undo['restored'])}")
    if undo.get("attempt"):
        lines.append(f"A copy of the undone work is in: {undo['attempt']}")
    if undo.get("skipped"):
        lines.append(f"NOT undone (changed by something else, or in use): {', '.join(undo['skipped'])}")
        if undo.get("originals"):
            lines.append(f"Their original versions are in: {undo['originals']}")
    if undo.get("untracked"):
        lines.append(f"Also changed during the task, but not by the agent's file tools: {', '.join(undo['untracked'])}")
    return "\n".join(lines)
