# Project AI Completion Plan

## 1. Goal

Build a local AI development assistant that accepts a project task, lets a coding agent make changes, lets a separate review agent inspect those changes, and repeats the cycle until the review approves or the task is escalated.

## 2. Current Starting Point

- The coding, task, review, and supervisor modules exist.
- The supervisor already supports approval, revision, escalation, and a maximum of three rounds.
- Tools are split between coding and review agents.
- The application currently depends on a local OpenAI-compatible server such as LM Studio.
- Runtime dependencies are now declared in `requirement.txt`, installed in `.venv`, and pass `pip check`.
- The UI is currently only a terminal banner and project-setup questionnaire.
- There are no automated tests yet.

### Cleanup completed

- Removed the duplicate interactive runner from `supervisor.py`.
- Kept `main.py` as the single CLI entry point.
- Removed unused imports, dead variables, and unnecessary comments from the existing modules.
- Deferred OpenAI client creation in `sample.py` until the sample function is called.
- Confirmed the cleaned modules compile and import successfully.
- Installed `pyfiglet` and the declared application dependencies.

### Orchestration smoke test completed

- Mocked-agent test passed for reviewer feedback followed by a second round and approval.
- Mocked-agent test passed for escalation when `max_rounds` is reached.
- The real LM Studio endpoint at `http://127.0.0.1:1234/v1` was unavailable during testing, so model response quality and task precision still require a live-model test.

### Live model test completed

- LM Studio became reachable and exposed both configured models.
- File-creation test: failed verification. The coding agent claimed it created `live_test_calculator.py`, but the file was not present, and the review agent incorrectly approved the result.
- Code-update test: failed verification. The coding agent claimed it added type hints to `app_ui.py`, but the requested changes were absent from the actual file. The review agent returned malformed output in both rounds, so the supervisor escalated.
- Current conclusion: the orchestration loop can route and repeat, but it cannot yet provide reliable task completion or precision because filesystem verification and structured review-output validation are missing.

### Local-model tool execution fixed

- Local models that return JSON tool requests as plain text are now normalized into native LangChain tool calls.
- Create, update, and edit requests are routed to the coding agent and require actual file-tool execution.
- A live creation test successfully created `example_live.py`, received reviewer approval, and produced executable output `[3, 5, 7, 9]`.
- The temporary test file was removed after validation.

### Verification guard added

- The supervisor now snapshots project files before each coding round.
- Reported files are checked for project-root safety, existence, and actual content changes.
- A reviewer `approve` is overridden when the coding agent reports a missing or unchanged file.
- Review instructions now require actual file inspection and a structured final response without tool-call text.
- Regression test passed for missing-file claims and unchanged-file claims.

### Review-response parsing fixed

- The supervisor now accepts only the three documented verdict values.
- It requires a non-empty `SUMMARY` and a valid `ISSUES` section.
- Malformed output, including tool-call snippets, is converted into controlled `request_changes` feedback instead of being treated as an unknown verdict.
- Valid single-line and multi-line issue formats pass parsing tests.

## 3. Target User Flow

1. Start the application.
2. Check or configure the local model connection.
3. Enter a task and optional project context.
4. Select the appropriate primary agent.
5. Let the coding agent inspect and modify the project.
6. Let the review agent inspect the result without editing.
7. Repeat revisions up to the configured limit.
8. Display the final status, changed files, review findings, and round history.
9. Return a useful error when the model server, dependency, tool, or task is unavailable.

## 4. Delivery Milestones

### Milestone 1: Make the baseline runnable

- Complete `requirement.txt` with every imported runtime package.
- Add a `.env.example` for model URL, API key, model names, and review-round limit.
- Move hard-coded model settings into configuration.
- Remove duplicate CLI startup behavior between `main.py` and `supervisor.py`.
- Add a startup check with a readable error for missing packages or unavailable LM Studio.

Acceptance check: importing all application modules succeeds and starting the CLI reaches the task prompt.

### Milestone 2: Stabilize the tool boundary

- Enforce project-root path validation for every file operation, not only the validator tool.
- Replace substring command blocking with parsed executable and argument validation.
- Add command timeouts and return exit codes plus stderr clearly.
- Remove unused or duplicate tool imports.
- Confirm the review agent has no write, move, copy, delete, or shell tools.

Acceptance check: safe file reads and approved commands work; outside-root paths and dangerous commands are rejected by tests.

### Milestone 3: Make orchestration reliable

- Handle agent exceptions without losing the round history.
- Validate structured coding and review responses.
- Record changed files from tool activity when the model omits them.
- Retry a failed agent call once, then escalate with the actual error.
- Make `max_rounds` validation explicit and configurable.

Acceptance check: approval, revision, discussion, agent failure, and max-round scenarios are covered by automated tests.

### Milestone 4: Add a usable interface

- Keep the CLI as the first supported interface.
- Add a small FastAPI endpoint only after the core functions are stable.
- Return structured JSON for status, summaries, history, and errors.
- Add request validation and prevent concurrent tasks from corrupting shared state.

Acceptance check: a user can submit a task through the CLI and API and receive the same structured result.

### Milestone 5: Quality and release readiness

- Add unit tests for routing, parsing, tool restrictions, and supervisor loop behavior.
- Add integration tests using a fake OpenAI-compatible model instead of requiring LM Studio.
- Add logging with secrets and prompt contents protected.
- Document installation, model setup, supported commands, limitations, and troubleshooting.
- Add a repeatable test command and basic CI validation.

Acceptance check: a clean environment can install dependencies, run tests, and start the application using documented steps.

## 5. Recommended Restart Order

Work in small, verifiable slices:

1. Remove duplicated agent-graph setup shared by `coding_agent.py`, `task_agent.py`, and `review_agent.py`.
2. Complete the remaining configuration cleanup.
3. Add import and startup health checks.
4. Add tool security tests and fixes.
5. Expand supervisor behavior tests using mocked agents and malformed-agent-output cases.
6. Add a model-backed integration test with LM Studio.
7. Add the FastAPI interface.
8. Finish documentation and release cleanup.

Do not start with a web UI. The core loop must be deterministic and testable first.

## 6. First Work Session

The first implementation session completed the initial code cleanup. The next implementation session should continue with the remaining Milestone 1 work:

1. Extract the repeated LangGraph construction into one shared helper.
2. Inventory imports and update `requirement.txt`.
3. Add environment-based model configuration.
4. Make all agents use that configuration.
5. Add startup checks and verify the CLI reaches `Enter a task:`.

After that passes, commit the milestone separately before changing tool security or orchestration behavior.

## 7. Definition Of Done

The project is complete when a clean installation can accept a task, safely modify only the selected project, review the changes, revise them when needed, report a trustworthy final verdict, and pass the automated test suite without requiring hard-coded local machine settings.