# Full Project Documentation

## 1. Project Overview

DEX-JUNIOR AI AGENT is a local AI software assistant designed to orchestrate coding, review, and task execution through a supervisor-driven workflow. The system is built to work with OpenAI-compatible local model endpoints such as LM Studio while keeping tool permissions, project boundaries, and review logic explicit and controllable.

The project was updated from a prototype workflow into a more secure and operationally reliable local AI coding assistant. The key improvement areas were:

- secure tool boundaries
- environment-driven model configuration
- explicit supervisor routing
- file verification instead of trust-based assumptions
- startup health checks
- secret-safe logging
- clean-environment validation
- live LM Studio smoke-test acceptance

---

## 2. System Purpose

The project aims to support a local-first development workflow in which:

- a user submits a task
- the supervisor chooses the correct agent
- the selected agent performs work within a constrained tool boundary
- the review agent evaluates the result
- the system verifies the actual filesystem outcome before reporting success

This design reduces dependence on proprietary cloud model access and supports local/private model hosting for software work.

---

## 3. Final Architecture

### 3.1 Main Execution Flow

- [main.py](main.py) starts the application and validates model connectivity before user work begins.
- [app_ui.py](app_ui.py) collects the user’s ecosystem, framework, and language context.
- [supervisor.py](supervisor.py) routes the task to the right agent, verifies file outputs, and enforces review rules.
- [coding_agent.py](coding_agent.py) handles file-changing requests.
- [task_agent.py](task_agent.py) handles informational and read-only requests.
- [review_agent.py](review_agent.py) inspects the result and produces a structured verdict.
- [tool.py](tool.py) defines the available tools and security policies.
- [config.py](config.py) centralizes environment configuration.
- [health.py](health.py) validates the OpenAI-compatible endpoint.
- [observability.py](observability.py) provides safe logging and task IDs.

### 3.2 Supervisor Pattern

The supervisor is the main orchestrator. It decides whether a request is:

- informational and safe to answer directly
- a file-changing task that requires coding and review
- a task requiring revision after validation or reviewer feedback

The implementation uses a bounded review loop with explicit verification checks and escalation rules rather than blindly trusting model output.

---

## 4. Key Code Changes and Updates

### 4.1 Security Hardening in [tool.py](tool.py)

This was one of the highest-priority fixes.

#### What changed

- Removed unrestricted Python execution from the coding agent path.
- Replaced broad shell execution assumptions with an explicit allowlist.
- Restricted shell commands to approved read-only operations and Python validation commands.
- Rejected package installation, destructive Git actions, arbitrary Python code execution, and outside-project paths.
- Added project-root validation before file actions are allowed.
- Kept review tools read-only and separated coding tools from task/review tools.

#### Result

The tool policy became least-privilege and project-scoped, reducing the chance of accidental or malicious file access outside the workspace.

#### Important implementation details

- `validator_tool()` validates that a requested pathname stays under the project root.
- `safe_shell_cmd()` only accepts a narrow set of allowed commands and checks the arguments.
- `coding_tools` and `review_tools` are intentionally different.
- `task_tools` was aligned to read-only usage, which prevents non-mutating requests from being treated as mutating work.

---

### 4.2 Model Configuration Externalization in [config.py](config.py)

Earlier versions of the app embedded base URLs and model names directly inside agent code. The update moved configuration into environment-driven settings.

#### What changed

- Added `ModelSettings` dataclass.
- Added validation helpers for required strings, positive numbers, and non-negative integers.
- Read settings from environment variables such as:
  - `DEX_MODEL_BASE_URL`
  - `DEX_MODEL_API_KEY`
  - `DEX_CODING_MODEL`
  - `DEX_TASK_MODEL`
  - `DEX_REVIEW_MODEL`
  - `DEX_MODEL_TIMEOUT`
  - `DEX_MODEL_MAX_RETRIES`

#### Result

This removes hard-coded assumptions and supports clean local setup without modifying Python source files.

---

### 4.3 Startup Health Checks in [health.py](health.py)

This file was added to make the app fail early when the configured endpoint is unavailable or misconfigured.

#### What changed

- Checks the endpoint by calling the OpenAI-compatible `/models` route.
- Validates config values before startup proceeds.
- Returns a structured health report with `ok` and `message`.

#### Result

The app no longer proceeds into the UI loop if the model server is unreachable or configuration is invalid.

---

### 4.4 Safe Observability in [observability.py](observability.py)

Observability was added to support debugging without leaking secrets.

#### What changed

- Added `new_task_id()` to generate short task IDs.
- Added `log_event()` to emit sanitized values.
- Sensitive fields such as `api_key`, `authorization`, `prompt`, `user_input`, and `session_context` are filtered before logging.

#### Result

Operational logging remains useful for tracing execution while preventing accidental leakage of model credentials or prompt data.

---

### 4.5 Supervisor Routing and Verification in [supervisor.py](supervisor.py)

The supervisor was significantly improved to prevent accidental file mutations from explanatory requests and to verify actual file changes.

#### What changed

- Added request classification with the helper functions `_select_primary_agent()`, `INFORMATIONAL_PREFIXES`, and `NON_MUTATING_REQUESTS`.
- Added explicit parsing for review responses via `_parse_review_response()`.
- Added project snapshot logic and verification for reported files.
- Added mechanical verification to ensure the reported file truly changed, still exists, and is not outside the project directory.
- Added round-based escalation and failure handling.
- Added `_changed_files()` and `_verify_coding_result()` to compare actual file state instead of trusting the model’s claims.

#### Result

The system now distinguishes between informational work and file-changing work and only proceeds to mutation-based workflow when the request clearly requires it.

---

### 4.6 Read-Only Task Agent in [task_agent.py](task_agent.py)

This was a critical bug fix discovered during live verification.

#### What changed

- The task agent is explicitly bound to `task_tools` instead of any coding tool set.
- The system message states that the task agent cannot create or modify files.
- The routing logic ensures that information-only requests stay on the task path.

#### Root cause discovered

During live testing, the app failed with:

> `name 'coding_tools' is not defined`

This happened because the task agent had been migrated to `task_tools`, but a stale code path still referenced `coding_tools`.

#### Fix

That stale reference was corrected and the live smoke test passed after the fix.

---

### 4.7 Agent Wiring and Model Usage

The agent files were updated to use shared settings and proper tool sets:

- [coding_agent.py](coding_agent.py) uses `load_settings()` and the `coding_tools` set.
- [task_agent.py](task_agent.py) uses `load_settings()` and `task_tools`.
- [review_agent.py](review_agent.py) uses `load_settings()` and `review_tools`.

This prevents duplicated configuration and aligns each agent to its permitted operation type.

---

### 4.8 Main Application Startup in [main.py](main.py)

#### What changed

- startup checks run before the task loop begins
- on failure, the app exits with a clear message
- project setup is collected only after successful connection validation
- each task is passed through the supervisor with session context

#### Result

The app is more deterministic and safer to run for local-model workflows.

---

## 5. Review and Validation Improvements

The review flow was strengthened so the supervisor does not accept malformed or unverified model output.

### Added behaviors

- strict verdict parsing
- summary validation
- required `ISSUES` section check
- file verification before a review result is accepted
- round history tracking
- escalation when review output is malformed or incomplete

### Result

The reviewer is now treated as a structured contract instead of free-form text that the supervisor blindly trusts.

---

## 6. Tests Added and Validation Performed

The project contains regression tests covering the new behavior and security boundaries.

### Test categories

- tool security
- model configuration
- health checks
- supervisor routing and review logic
- observability and logging
- file verification

### Validation evidence

The following checks were run in a clean environment and passed:

- dependency installation from [requirement.txt](requirement.txt)
- Python unit test suite
- `pip check`
- Python compilation of project modules
- import validation
- live LM Studio health endpoint check
- live non-mutating supervisor task acceptance

### Final test status

The project reached a verified state with:

- passing automated tests
- no broken dependencies
- compile success
- live endpoint health success
- successful end-to-end informational task under LM Studio

---

## 7. Live Acceptance Record

### LM Studio endpoint

- Endpoint: `http://127.0.0.1:1234/v1`

### Final live request used

- “Explain in one sentence what a software test is.”

### Result

- Expected route: read-only `task_agent`
- Actual result: success
- Supervisor status: complete
- Primary agent: `task_agent`
- Review outcome: `not_applicable`

This confirms the app can now successfully handle a non-mutating informational request against the local model endpoint after the fix.

---

## 8. Current Product State

### Working state

The system is now in a validated and safer prototype state with:

- explicit environment configuration
- file and command safety checks
- task/review split
- supervisor verification loop
- clean environment compatibility
- safe logging
- live model validation

### Not fully enterprise production-ready

The project is not yet a full production deployment system. Some remaining items are still best treated as future hardening steps, including:

- more formal API layer or service packaging
- stronger concurrency controls
- richer deployment and CI pipeline setup
- more advanced sandboxing for external commands
- extended operational monitoring and policy enforcement

---

## 9. Known Remaining Gaps

The main gaps still present are not blockers for local use, but are important for higher-level production readiness:

- stronger process isolation
- more formal deployment packaging
- richer enterprise configuration management
- more extensive integration tests against a fake model server
- operational policies for multi-user concurrency

---

## 10. Final Summary

The codebase was improved in a focused way to move from a risky prototype into a safer, validated local AI agent workflow. The most important changes were:

1. secure tool permissions and path validation
2. environment-based configuration instead of hard-coded values
3. startup health checks before user work
4. explicit routing for informational vs mutating tasks
5. verification of real file changes before reporting success
6. structured review parsing and bounded supervisor rounds
7. safe logging and task tracing
8. verified live acceptance with LM Studio

This gives the project a solid local-first foundation for continued experimentation, feature development, and eventual packaging into a more production-oriented tool.

---

## 11. Recommended Next Phase

The next logical step is one of these:

- extend the app into an API or desktop wrapper
- add CI and deployment automation
- add more integration tests with fake model providers
- improve operational safety and concurrency controls
- package the project as a user-installable local assistant

The current codebase is now in a documentation-ready and live-tested state for continued engineering work.
