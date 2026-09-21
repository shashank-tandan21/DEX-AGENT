# Production Readiness Remediation Plan

## Purpose

The current project is a working prototype, but several areas are only partially reliable or are not ready for production. This document explains the planned fixes without changing the implementation yet.

## Current Status

| Area | Current state | Target state |
|---|---|---|
| Module structure | Working | Keep the existing separation of concerns |
| Dependency installation | Working in the current virtual environment | Reproducible clean installation |
| Supervisor orchestration | Partially ready | Deterministic, tested, and observable |
| Review loop | Partially ready | Reliable structured responses and bounded retries |
| Error handling | Partially ready | Clear user-facing failures and recoverable retries |
| Model configuration | Not ready | Environment-based, validated configuration |
| Tool security | Not ready | Project-scoped and least-privilege execution |
| Automated tests | Not ready | Unit, integration, and security-boundary coverage |
| Deployment | Not ready | Health checks, logging, configuration, and repeatable startup |

## Remediation Order

The fixes should be implemented in this order because later work depends on earlier safety guarantees:

1. Secure the tool boundary.
2. Move model settings into validated configuration.
3. Make request routing explicit and safe.
4. Harden supervisor and review contracts.
5. Add automated tests.
6. Add startup health checks and operational logging.
7. Run clean-environment and live-model acceptance tests.

## Completed In This Work Session

- Removed unrestricted `Python_REPL` access from the coding agent.
- Replaced substring-based shell blocking with an explicit command policy.
- Restricted shell execution to project-scoped inspection commands and Python validation commands.
- Rejected arbitrary Python `-c` execution, package installation, Git commands, and outside-project paths.
- Added regression tests in `test_tool_security.py` for the coding/review tool split and shell policy.
- Updated the README and wiring guide to match the current tool permissions.
- Added shared environment-based model configuration in `config.py`.
- Added `.env.example` and configuration tests for defaults, overrides, and invalid values.
- Wired coding, task, and review agents to use configurable models, timeouts, and retry limits.
- Restricted the task agent to read-only tools and aligned its prompt with that boundary.
- Made supervisor routing intent-aware so informational requests do not enter the coding loop.
- Added explicit `max_rounds` validation and supervisor routing/parser contract tests.
- Added mocked supervisor tests for approval, revision, malformed review, agent failures, and round-limit escalation.
- Added direct verification tests for missing, unchanged, and outside-project files.
- Added startup health checks for configuration and the OpenAI-compatible `/models` endpoint.
- Added health tests for reachable, unavailable, malformed, and invalid startup states.
- Added task-scoped structured lifecycle logging with secret and prompt filtering.
- Added observability tests for task IDs, sensitive-field filtering, and supervisor events.
- Clean-environment validation passed: dependency consistency and the complete automated test suite are healthy.
- Live-model acceptance initially exposed and fixed a stale `coding_tools` reference in the read-only task agent.
- After the fix, LM Studio health checks and a live non-mutating supervisor task completed successfully.

### Live Acceptance Record - 2026-09-19

- Endpoint: `http://127.0.0.1:1234/v1`
- Startup health check: passed; `/models` was reachable.
- Live request: `Explain in one sentence what a software test is.`
- Expected route: read-only `task_agent`, with review skipped.
- Initial result: failed with `name 'coding_tools' is not defined`.
- Root cause: `task_agent.py` had been migrated to `task_tools`, but `normalize_tool_call()` still received the removed `coding_tools` name.
- Fix: changed the task-agent normalization call to use `task_tools`.
- Retest result: passed with `Task status: complete`, `Primary agent: task_agent`, and `Review outcome: not_applicable`.
- Post-fix checks: 28 tests passed, all Python modules compiled, and `pip check` reported no broken requirements.

The remaining items below are still planned work.

## 1. Secure the Tool Boundary

### Problem

The coding agent currently has access to `PythonREPLTool`, file-management tools, shell commands, package installation, and Git commands. Project-root validation only protects the explicit validator tool; it does not constrain every operation.

### Planned fix

- Remove `PythonREPLTool` from the default coding-agent tool set.
- Replace the broad shell allowlist with explicit command policies.
- Parse the executable and arguments before execution.
- Permit only approved commands and approved argument shapes.
- Reject package installation, destructive Git operations, process control, network downloads, and command chaining by default.
- Apply project-root validation to every file operation.
- Resolve paths and reject traversal, absolute paths outside the project, symlinks that escape the project, and unexpected working directories.
- Keep review tools read-only and verify this boundary with tests.
- Add subprocess environment restrictions, timeout handling, output limits, and clear stderr reporting.

### Acceptance checks

- A tool cannot read or write outside the configured project root.
- The coding agent cannot invoke Python code through a general-purpose REPL.
- Commands such as `git reset`, `git clean`, package installation, downloads, and command chaining are rejected.
- Approved read, test, and formatting commands still work.
- The review agent has no write, move, copy, delete, shell, or Python execution tools.

## 2. Move Model Configuration Into Configuration

### Problem

The model URL, API key, and model names are hard-coded in the agent modules. Startup does not validate that the configured endpoint is available.

### Planned fix

- Add a configuration module that reads values from environment variables or a local configuration file.
- Provide a `.env.example` with safe placeholder values.
- Configure separately:
  - model base URL
  - API key
  - coding model
  - task model
  - review model
  - request timeout
  - maximum review rounds
- Validate required values at startup.
- Never log API keys or full authorization headers.
- Add a connection health check before accepting a task.
- Add bounded retry behavior for temporary model connection failures.

### Acceptance checks

- A clean environment can configure the application without editing Python files.
- Missing or invalid configuration produces a readable startup error.
- The application reports an unavailable model endpoint before starting a task.
- Secrets are absent from logs and user-facing reports.

## 3. Make Request Routing Explicit

### Problem

The supervisor selects the coding agent through substring matching. Words such as `change` can appear in an explanatory question and incorrectly trigger the coding workflow.

### Planned fix

- Replace naive substring checks with explicit request classification.
- Detect clear file intent using word boundaries and request context.
- Treat ambiguous requests as non-mutating or ask the user to clarify.
- Ensure informational requests cannot cause file writes.
- Give the task agent a read-only tool set unless the supervisor explicitly promotes the request to a coding task.
- Remove the unreachable or redundant task-agent branch inside the coding review loop.

### Acceptance checks

- “Explain what a change request is” does not invoke file-editing tools.
- “Update `app_ui.py`” invokes the coding workflow.
- Ambiguous requests are clarified before mutation.
- Every mutating request passes through verification and review.

## 4. Harden Supervisor and Review Contracts

### Problem

The supervisor depends on model-produced text fields and treats malformed review responses as revision requests. Some documented supervisor behavior, such as retrying a failed agent once, is not implemented in the procedural supervisor.

### Planned fix

- Define typed result models for coding and review responses.
- Validate coding status, changed files, and summary before continuing.
- Keep actual filesystem changes as the source of truth rather than trusting model-reported files.
- Preserve round history when any agent fails.
- Retry transient agent failures once, then escalate with the actual error.
- Validate `max_rounds` explicitly and cap it to a safe range.
- Use a structured response format supported by the model API where possible; retain text parsing only as a fallback.
- Make malformed review output a distinct failure category in history.
- Ensure the final report distinguishes:
  - approved result
  - mechanical verification failure
  - reviewer rejection
  - agent failure
  - maximum-round escalation
- Either use `super_prompt.py` in the supervisor implementation or remove/update it so the documentation and implementation describe the same behavior.

### Acceptance checks

- Approval, revision, discussion, malformed output, agent failure, and maximum-round scenarios have deterministic tests.
- A reviewer cannot approve a missing, unchanged, or syntactically invalid reported file.
- The final report contains the actual failure reason and complete round history.
- The supervisor never reports success when verification failed.

## 5. Add Automated Tests

### Planned test layers

#### Unit tests

- Request routing.
- Review response parsing.
- File snapshot comparison.
- Changed-file verification.
- Project-root path validation.
- Shell command policy.
- Tool-set membership for coding and review agents.

#### Supervisor tests

Use mocked agents to cover:

- direct task response
- coding approval on the first round
- reviewer-requested revision followed by approval
- malformed reviewer response
- missing-file claim
- unchanged-file claim
- syntax failure
- coding-agent exception
- review-agent exception
- maximum-round escalation

#### Integration tests

- Use a fake OpenAI-compatible model server for deterministic tool calls.
- Run a real local-model test separately because model quality and tool-call formatting are variable.
- Verify that temporary test files are cleaned up.

### Acceptance checks

- Tests run with one documented command in a clean virtual environment.
- Security-boundary tests run without requiring a live model.
- CI performs compilation, dependency checks, tests, and basic import validation.

## 6. Add Startup Checks and Operational Controls

### Planned fix

- Add a startup command that validates dependencies, configuration, project-root access, and model connectivity.
- Configure structured logging with severity, round number, agent name, and task identifier.
- Avoid logging prompt contents, file contents, and secrets by default.
- Add request timeouts and output-size limits.
- Prevent concurrent tasks from sharing mutable supervisor state.
- Return structured error data for CLI and future API consumers.
- Make the project root an explicit configuration value instead of assuming the directory containing `tool.py` is always the user project.

### Acceptance checks

- Startup fails early with actionable diagnostics when prerequisites are missing.
- Logs support debugging without exposing secrets or sensitive source code.
- Two tasks cannot overwrite each other’s session context or review history.
- A task that times out exits in a bounded amount of time.

## 7. Production Gate

The project should not be called production-ready until all of these are true:

- Tool execution is least-privilege and project-scoped.
- Model configuration is externalized and validated.
- Informational requests cannot mutate files.
- Supervisor outcomes are based on verified filesystem state.
- Agent and review failures are bounded, reported, and tested.
- Automated tests pass in a clean environment.
- A fake-model integration test passes without LM Studio.
- A live-model acceptance test passes against the supported local endpoint.
- Startup health checks and safe logging are enabled.
- README setup instructions match the actual implementation.

## Suggested Implementation Sequence

### Phase 1: Safety

Secure file paths and shell execution, remove unrestricted Python execution, and test the coding/review tool split.

### Phase 2: Configuration

Add environment-based model settings, validation, timeouts, and connection checks.

### Phase 3: Reliability

Harden routing, typed result contracts, supervisor retries, review parsing, and escalation reporting.

### Phase 4: Verification

Add unit, supervisor, security, and fake-model integration tests.

### Phase 5: Release Readiness

Add startup diagnostics, structured logging, clean-install verification, CI, and documentation updates.

## Final Position

The existing project has a useful orchestration foundation, but the current partial and not-ready areas are caused mainly by unrestricted tools, implicit configuration, heuristic routing, and missing automated tests. Fixing those foundations first will make the supervisor loop trustworthy enough to extend with a future API or user interface.
