import logging
import re
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List

from coding_agent import run_coding_agent
from observability import log_event, new_task_id
from task_agent import run_task_agent
from review_agent import run_review_agent

MAX_REVIEW_ROUNDS = 3
PROJECT_ROOT = Path(__file__).resolve().parent
VALID_VERDICTS = {"approve", "request_changes", "needs_discussion"}
ESCALATION_POLICY = "log_and_stop"
logger = logging.getLogger(__name__)

FILE_TASK_KEYWORDS = {
    "create",
    "make",
    "write",
    "update",
    "modify",
    "edit",
    "change",
    "delete",
    "remove",
}
INFORMATIONAL_PREFIXES = re.compile(
    r"^\s*(how|what|why|when|where|who|explain|describe|tell me|can you explain)\b",
    re.IGNORECASE,
)
NON_MUTATING_REQUESTS = re.compile(
    r"^\s*(write|create|give|provide)\s+(?:me\s+)?(?:a\s+)?"
    r"(summary|overview|explanation|description)\b",
    re.IGNORECASE,
)
FILE_TARGET_PATTERN = re.compile(
    r"\b(file|files|folder|directory|module|script|code|function|class|component|test|project|documentation|readme)\b"
    r"|[\w./\\-]+\.(?:py|js|ts|tsx|jsx|java|go|rs|md|json|yaml|yml|toml|css|html)\b",
    re.IGNORECASE,
)


def _select_primary_agent(user_input: str) -> str:
    lowered = user_input.lower()
    if INFORMATIONAL_PREFIXES.search(user_input) or NON_MUTATING_REQUESTS.search(user_input):
        return "task_agent"
    has_file_operation = any(
        re.search(rf"\b{re.escape(keyword)}\b", lowered)
        for keyword in FILE_TASK_KEYWORDS
    )
    has_file_target = bool(FILE_TARGET_PATTERN.search(user_input))
    return "coding_agent" if has_file_operation and has_file_target else "task_agent"


def _latest_message_content(result: Dict[str, Any]) -> str:
    messages = result.get("messages", [])
    if not messages:
        return ""
    last_message = messages[-1]
    return getattr(last_message, "content", "") or ""


def _extract_field(text: str, field_name: str) -> str:
    pattern = rf"(?im)^{re.escape(field_name)}\s*:\s*(.+)$"
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""


def _extract_verdict(text: str) -> str:
    verdict = _extract_field(text, "VERDICT").lower()
    return verdict if verdict in VALID_VERDICTS else ""


def _extract_files(text: str) -> str:
    return _extract_field(text, "FILES")


def _parse_review_response(text: str) -> tuple[str, str]:
    verdict = _extract_verdict(text)
    summary = _extract_field(text, "SUMMARY")
    if not verdict:
        return "", "VERDICT must be approve, request_changes, or needs_discussion."
    if not summary:
        return "", "SUMMARY must contain a non-empty sentence."
    if not re.search(r"(?im)^ISSUES\s*:\s*(?:none|(?:\r?\n\s*-\s*.+))", text):
        return "", "ISSUES section is missing or empty."
    return verdict, ""


def _project_snapshot() -> Dict[str, str]:
    snapshot: Dict[str, str] = {}
    for path in PROJECT_ROOT.rglob("*"):
        if not path.is_file() or ".venv" in path.parts or "__pycache__" in path.parts:
            continue
        snapshot[str(path.relative_to(PROJECT_ROOT))] = sha256(path.read_bytes()).hexdigest()
    return snapshot


def _verify_coding_result(files_text: str, before: Dict[str, str]) -> str:
    if not files_text:
        return "The coding agent did not report any changed files."

    issues: List[str] = []
    for raw_path in files_text.split(","):
        relative_path = raw_path.strip()
        if not relative_path:
            continue
        path = (PROJECT_ROOT / relative_path).resolve()
        if not path.is_relative_to(PROJECT_ROOT):
            issues.append(f"Reported path is outside the project: {relative_path}")
            continue
        if not path.is_file():
            issues.append(f"Reported file does not exist: {relative_path}")
            continue
        key = str(path.relative_to(PROJECT_ROOT))
        current_hash = sha256(path.read_bytes()).hexdigest()
        if before.get(key) == current_hash:
            issues.append(f"Reported file was not changed: {relative_path}")
            continue
        if path.suffix.lower() == ".py":
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except (OSError, SyntaxError, UnicodeError) as error:
                issues.append(f"Python verification failed for {relative_path}: {error}")

    return " ".join(issues)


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
    task_id = new_task_id()
    coding_text = ""
    review_text = ""
    revision_task = (
        f"Project setup context:\n{lang_require or 'not provided'}\n\n"
        f"Conversation context from earlier requests:\n{session_context or 'none'}\n\n"
        f"User request:\n{user_input}"
    )
    primary_agent = _select_primary_agent(user_input)
    log_event(
        logger,
        "supervisor_started",
        task_id=task_id,
        agent=primary_agent,
        max_rounds=max_rounds,
    )

    if primary_agent == "task_agent":
        try:
            task_result = run_task_agent(revision_task)
        except Exception as error:
            task_text = f"STATUS: error\nSUMMARY: Agent execution failed: {error}"
            log_event(logger, "task_agent_failed", task_id=task_id, error_type=type(error).__name__)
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
        report = _direct_task_report(
            user_input,
            _latest_message_content(task_result),
        )
        log_event(logger, "supervisor_completed", task_id=task_id, status=report["status"], rounds=1)
        return report

    for round_number in range(1, max_rounds + 1):
        log_event(logger, "coding_round_started", task_id=task_id, round=round_number, agent=primary_agent)
        before_snapshot = _project_snapshot()
        try:
            task_result = run_coding_agent(revision_task)
        except Exception as error:
            coding_text = f"STATUS: error\nSUMMARY: Agent execution failed: {error}"
            review_text = "VERDICT: needs_discussion\nSUMMARY: The task agent failed before completing the request.\nISSUES:\n- Agent execution failed."
            history.append(
                {
                    "round": str(round_number),
                    "verdict": "needs_discussion",
                    "files": "",
                    "review_summary": "The task agent failed before completing the request.",
                    "agent": primary_agent,
                }
            )
            _log_escalation(round_number, "primary agent failure")
            log_event(
                logger,
                "coding_agent_failed",
                task_id=task_id,
                round=round_number,
                error_type=type(error).__name__,
            )
            return {
                "status": "escalated",
                "rounds": round_number,
                "verdict": "needs_discussion",
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, "", coding_text, review_text),
            }
        coding_text = _latest_message_content(task_result)
        after_snapshot = _project_snapshot()
        reported_files = _extract_files(coding_text)
        actual_files = _changed_files(before_snapshot, after_snapshot)
        changed_files = reported_files or actual_files
        verification_issue = _verify_coding_result(changed_files, before_snapshot)
        if not actual_files:
            verification_issue = verification_issue or "The coding agent did not change any project files."

        if verification_issue:
            log_event(
                logger,
                "mechanical_verification_failed",
                task_id=task_id,
                round=round_number,
                issue=verification_issue[:160],
            )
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
                f"Project setup context:\n{lang_require or 'not provided'}\n\n"
                f"Original user request:\n{user_input}\n\n"
                f"Latest task agent summary:\n{coding_text}\n\n"
                f"Mechanical verification failures:\n{verification_issue}\n\n"
                "Fix every mechanical verification failure before returning the required structured summary."
            )
            continue

        review_task = (
            "Review the implementation below and verify it matches the user request.\n\n"
            f"Project setup context:\n{lang_require or 'not provided'}\n\n"
            f"User request:\n{user_input}\n\n"
            f"Primary agent: {primary_agent}\n\n"
            f"Task agent summary:\n{coding_text}\n\n"
            f"Touched files: {changed_files or 'not specified'}\n\n"
            f"Supervisor verification: {verification_issue or 'reported files exist and changed'}\n\n"
            "Inspect the relevant files and return the required structured verdict."
        )
        try:
            review_result = run_review_agent(review_task)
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
            log_event(
                logger,
                "review_agent_failed",
                task_id=task_id,
                round=round_number,
                error_type=type(error).__name__,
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
        review_text = _latest_message_content(review_result)
        verdict, parsing_issue = _parse_review_response(review_text)
        if parsing_issue:
            verdict = "request_changes"
            review_text = (
                "VERDICT: request_changes\n"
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
        log_event(
            logger,
            "review_completed",
            task_id=task_id,
            round=round_number,
            verdict=verdict or "unknown",
        )

        if verdict == "approve":
            report = {
                "status": "complete",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
            }
            log_event(logger, "supervisor_completed", task_id=task_id, status=report["status"], rounds=round_number)
            return report

        if verdict == "needs_discussion":
            _log_escalation(round_number, "review requested discussion")
            report = {
                "status": "escalated",
                "rounds": round_number,
                "verdict": verdict,
                "agent_used": primary_agent,
                "coding_summary": coding_text,
                "review_summary": review_text,
                "history": history,
                "session_context": _session_context(user_input, changed_files, coding_text, review_text),
            }
            log_event(logger, "supervisor_escalated", task_id=task_id, reason="needs_discussion", rounds=round_number)
            return report

        revision_task = (
            f"Project setup context:\n{lang_require or 'not provided'}\n\n"
            f"Original user request:\n{user_input}\n\n"
            f"Latest task agent summary:\n{coding_text}\n\n"
            f"Review feedback:\n{review_text}\n\n"
            "Fix every blocking issue listed by the reviewer, keep the working changes, and return the required structured summary."
        )

    _log_escalation(max_rounds, "maximum review rounds reached")
    report = {
        "status": "escalated",
        "rounds": max_rounds,
        "verdict": "request_changes",
        "agent_used": primary_agent,
        "coding_summary": coding_text,
        "review_summary": review_text,
        "history": history,
        "session_context": _session_context(user_input, changed_files, coding_text, review_text),
    }
    log_event(logger, "supervisor_escalated", task_id=task_id, reason="max_rounds", rounds=max_rounds)
    return report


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
