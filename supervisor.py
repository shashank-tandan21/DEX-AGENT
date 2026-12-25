import logging
import os
import re
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List

from coding_agent import run_coding_agent
from task_agent import run_task_agent
from review_agent import run_review_agent

MAX_REVIEW_ROUNDS = 3
PROJECT_ROOT = Path(__file__).resolve().parent
VALID_VERDICTS = {"approve", "request_changes", "needs_discussion"}
ESCALATION_POLICY = "log_and_stop"
IGNORED_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "node_modules"}
logger = logging.getLogger(__name__)

FILE_TASK_PATTERN = re.compile(
    r"\b(create|make|write|update|modify|edit|change|delete|remove|fix|add|implement|refactor"
    r"|build|rename|move|copy|replace|convert|rewrite|insert|generate|improve|optimi[sz]e|debug)\b",
    re.IGNORECASE,
)
POLITE_PREFIX = re.compile(
    r"^\s*(?:(?:please|now|then|also|and|ok(?:ay)?|(?:can|could|would|will) you|how about (?:you|we)"
    r"|let'?s|i want you to|i need you to)\b[\s,]*)+",
    re.IGNORECASE,
)
INFORMATIONAL_PREFIXES = re.compile(
    r"^\s*(how|what|why|when|where|who|which|explain|describe|tell me|show me"
    r"|is|are|do|does|did|has|have|should|can|could|would|will)\b",
    re.IGNORECASE,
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
    request = POLITE_PREFIX.sub("", user_input)
    if INFORMATIONAL_PREFIXES.search(request) or NON_MUTATING_REQUESTS.search(request):
        return "task_agent"
    # "Fix ..." or "make it blue" is an instruction even when no file is named.
    if FILE_TASK_PATTERN.match(request.lstrip()):
        return "coding_agent"
    mentions_change = FILE_TASK_PATTERN.search(request) and FILE_TARGET_PATTERN.search(request)
    return "coding_agent" if mentions_change else "task_agent"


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


def _project_snapshot() -> Dict[str, str]:
    snapshot: Dict[str, str] = {}
    for folder, subfolders, names in os.walk(PROJECT_ROOT):
        subfolders[:] = [name for name in subfolders if name not in IGNORED_DIRS]
        for name in names:
            path = Path(folder) / name
            if path.is_file():
                snapshot[str(path.relative_to(PROJECT_ROOT))] = sha256(path.read_bytes()).hexdigest()
    return snapshot


def _verify_coding_result(files_text: str, before: Dict[str, str]) -> str:
    if not files_text:
        return "The coding agent did not report any changed files."

    issues: List[str] = []
    for raw_path in files_text.split(","):
        relative_path = raw_path.strip().removeprefix("- ").strip("`* ")
        if not relative_path:
            continue
        path = (PROJECT_ROOT / relative_path).resolve()
        if not path.is_relative_to(PROJECT_ROOT):
            issues.append(f"Reported path is outside the project: {relative_path}")
            continue
        key = str(path.relative_to(PROJECT_ROOT))
        if not path.is_file():
            if key in before:
                continue  # The file existed before, so this is a deletion.
            issues.append(f"Reported file does not exist: {relative_path}")
            continue
        current_hash = sha256(path.read_bytes()).hexdigest()
        if before.get(key) == current_hash:
            issues.append(f"Reported file was not changed: {relative_path}")
            continue
        if path.suffix.lower() == ".py":
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except (OSError, SyntaxError, UnicodeError) as error:
                issues.append(f"Python verification failed for {relative_path}: {error}")

    return " ".join(dict.fromkeys(issues))


def _log_escalation(round_number: int, reason: str) -> None:
    logger.warning(
        "Supervisor escalation at round %s; policy=%s; reason=%s",
        round_number,
        ESCALATION_POLICY,
        reason,
    )


def _changed_files(before: Dict[str, str], after: Dict[str, str]) -> str:
    changed = [
        path for path, digest in after.items()
        if before.get(path) != digest
    ]
    changed.extend(path for path in before if path not in after)
    return ", ".join(sorted(changed))


def _format_history(history: List[Dict[str, str]]) -> str:
    lines: List[str] = []
    for item in history:
        lines.append(f"Round {item['round']}: {item['verdict']}")
        if item.get("files"):
            lines.append(f"  Files: {item['files']}")
        if item.get("review_summary"):
            lines.append(f"  Review: {item['review_summary']}")
    return "\n".join(lines)


def _session_context(
    user_input: str,
    changed_files: str,
    coding_text: str,
    review_text: str,
) -> str:
    return (
        f"Previous user request: {user_input}\n"
        f"Files changed or targeted: {changed_files or 'none reported'}\n"
        f"Previous coding summary: {coding_text or 'none'}\n"
        f"Previous review summary: {review_text or 'none'}"
    )


def _direct_task_report(
    user_input: str,
    task_text: str,
) -> Dict[str, Any]:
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
        "session_context": _session_context(user_input, "", task_text, "not applicable"),
    }


def run_supervisor(
    user_input: str,
    lang_require: str = "",
    max_rounds: int = MAX_REVIEW_ROUNDS,
    session_context: str = "",
) -> Dict[str, Any]:
    if isinstance(max_rounds, bool) or not isinstance(max_rounds, int) or max_rounds < 1:
        raise ValueError("max_rounds must be a positive integer")
    history: List[Dict[str, str]] = []
    coding_text = ""
    review_text = ""
    changed_files = ""
    task_context = (
        f"Project setup context:\n{lang_require or 'not provided'}\n\n"
        f"Conversation context from earlier requests:\n{session_context or 'none'}\n\n"
    )
    revision_task = f"{task_context}User request:\n{user_input}"
    primary_agent = _select_primary_agent(user_input)

    if primary_agent == "task_agent":
        try:
            task_result = run_task_agent(revision_task)
        except Exception as error:
            task_text = f"STATUS: error\nSUMMARY: Agent execution failed: {error}"
            _log_escalation(1, "task agent failure")
            return {
                "status": "escalated",
                "rounds": 1,
                "verdict": "needs_discussion",
                "agent_used": "task_agent",
                "coding_summary": task_text,
                "review_summary": "The task agent failed before completing the request.",
                "history": [],
                "session_context": _session_context(user_input, "", task_text, "agent failure"),
            }
        return _direct_task_report(
            user_input,
            _latest_message_content(task_result),
        )

    task_start: Dict[str, str] | None = None
    for round_number in range(1, max_rounds + 1):
        before_snapshot = _project_snapshot()
        if task_start is None:
            task_start = before_snapshot
        try:
            task_result = run_coding_agent(revision_task)
        except Exception as error:
            changed_files = _changed_files(task_start, _project_snapshot())
            coding_text = f"STATUS: error\nSUMMARY: Agent execution failed: {error}"
            if changed_files:
                coding_text += f"\nFILES LEFT CHANGED, NOT REVIEWED: {changed_files}"
            review_text = "VERDICT: needs_discussion\nSUMMARY: The task agent failed before completing the request.\nISSUES:\n- Agent execution failed."
            history.append(
                {
                    "round": str(round_number),
                    "verdict": "needs_discussion",
                    "files": changed_files,
                    "review_summary": "The task agent failed before completing the request.",
                    "agent": primary_agent,
                }
            )
            _log_escalation(round_number, "primary agent failure")
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": "needs_discussion",
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
            }
        coding_text = _normalize_labels(_latest_message_content(task_result))
        after_snapshot = _project_snapshot()
        reported_files = _extract_files(coding_text)
        round_files = _changed_files(before_snapshot, after_snapshot)
        # The filesystem, not the agent's report, decides what gets reviewed.
        changed_files = _changed_files(task_start, after_snapshot)

        question = _extract_question(coding_text, round_files)
        if question:
            review_text = "Waiting for the user's answer."
            history.append(
                {
                    "round": str(round_number),
                    "verdict": "needs_discussion",
                    "files": changed_files,
                    "review_summary": review_text,
                    "agent": primary_agent,
                }
            )
            return {
                "status": "needs_input",
                "rounds": round_number,
                "verdict": "needs_discussion",
                "agent_used": primary_agent,
                "coding_summary": question,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
                "pending_request": f"{user_input}\nYou asked: {question}",
            }

        files_to_verify = ", ".join(filter(None, [reported_files, changed_files]))
        verification_issue = _verify_coding_result(files_to_verify, task_start)
        if not round_files:
            verification_issue = verification_issue or "The coding agent did not change any project files."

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
            revision_task = (
                f"{task_context}"
                f"Original user request:\n{user_input}\n\n"
                f"Latest task agent summary:\n{coding_text}\n\n"
                f"Mechanical verification failures:\n{verification_issue}\n\n"
                "Fix every mechanical verification failure before returning the required structured summary."
            )
            continue

        touched_files = ", ".join(
            path if path in after_snapshot else f"{path} (deleted)"
            for path in changed_files.split(", ")
        )
        review_task = (
            "Review the implementation below and verify it matches the user request.\n\n"
            f"Project setup context:\n{lang_require or 'not provided'}\n\n"
            f"User request:\n{user_input}\n\n"
            f"Primary agent: {primary_agent}\n\n"
            f"Task agent summary:\n{coding_text}\n\n"
            f"Touched files: {touched_files}\n\n"
            "Supervisor verification: changes confirmed on disk\n\n"
            "Inspect the relevant files and return the required structured verdict."
        )
        try:
            review_text = _normalize_labels(_latest_message_content(run_review_agent(review_task)))
            verdict, parsing_issue = _parse_review_response(review_text)
            if parsing_issue:
                # The format is the reviewer's mistake, so ask the reviewer again, not the coder.
                review_text = _normalize_labels(
                    _latest_message_content(
                        run_review_agent(
                            f"{review_task}\n\nYour previous response was rejected: {parsing_issue} "
                            "Return only the required structure."
                        )
                    )
                )
                verdict, parsing_issue = _parse_review_response(review_text)
        except Exception as error:
            review_text = (
                "VERDICT: needs_discussion\n"
                "SUMMARY: The review agent failed before returning a verdict.\n"
                f"ISSUES:\n- Review agent execution failed: {error}"
            )
            verdict = "needs_discussion"
            review_summary = _extract_field(review_text, "SUMMARY")
            history.append(
                {
                    "round": str(round_number),
                    "verdict": verdict,
                    "files": changed_files,
                    "review_summary": review_summary,
                    "agent": primary_agent,
                }
            )
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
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
                "status": "complete",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
            }

        if verdict == "needs_discussion":
            _log_escalation(round_number, "review requested discussion")
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
            }

        revision_task = (
            f"{task_context}"
            f"Original user request:\n{user_input}\n\n"
            f"Latest task agent summary:\n{coding_text}\n\n"
            f"Review feedback:\n{review_text}\n\n"
            "Fix every blocking issue listed by the reviewer, keep the working changes, and return the required structured summary."
        )

    _log_escalation(max_rounds, "maximum review rounds reached")
    return {
        "status": "escalated",
        "rounds": max_rounds,
        "verdict": "request_changes",
        "agent_used": primary_agent,
        "coding_summary": coding_text,
        "review_summary": review_text,
        "history": history,
        "session_context": _session_context(user_input, changed_files, coding_text, review_text),
    }


def format_supervisor_report(report: Dict[str, Any]) -> str:
    lines = [
        f"Task status: {report['status']}",
        f"Primary agent: {report.get('agent_used', 'unknown')}",
        f"Review outcome: {report.get('verdict', 'unknown')}",
        f"Number of rounds: {report.get('rounds', 0)}",
    ]
    if report.get("coding_summary"):
        lines.append("Coding summary:")
        lines.append(report["coding_summary"])
    if report.get("review_summary"):
        lines.append("Review summary:")
        lines.append(report["review_summary"])
    if report.get("history"):
        lines.append("History:")
        lines.append(_format_history(report["history"]))
    return "\n".join(lines)
