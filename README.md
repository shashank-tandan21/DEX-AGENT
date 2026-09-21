# DEX-JUNIOR AI AGENT

DEX-JUNIOR AI AGENT is a local, self-hosted AI development assistant built around a coding agent, review agent, and supervisor loop. The project is designed to help teams work with local or private models for software tasks while lowering costs and keeping quality strong enough to compete with frontier-model workflows.

The core idea is simple: keep AI development local, flexible, and cost-aware. Instead of paying continuously for premium model access and token-heavy cloud usage, the system is built to support a local model setup that can run from a private Docker environment, local server, or other self-hosted endpoint while maintaining reliable output quality.

This repository is still in active development, so the README reflects the current implementation and intended workflow rather than a finalized production release.

## Project purpose

The system is meant to act like a lightweight local software engineering workflow focused on privacy, control, and lower operating cost:

- a task is submitted by the user
- a coding agent reads and edits files
- a review agent inspects the result and returns a structured verdict
- a supervisor coordinates the loop and enforces revision or escalation rules

The goal is to keep the coding and review responsibilities separate while making it possible to run the project with a local model that balances cost and quality. The intention is to reduce the dependency on paid frontier-model APIs without sacrificing the quality needed for serious software work.

This is especially useful for teams that want their own AI stack, private model access, or a local offline-friendly environment for software work while still aiming for premium-level performance.

## Current architecture

The main project pieces are:

- [main.py](main.py) — CLI entry point; starts the UI and enters the supervisor loop.
- [app_ui.py](app_ui.py) — interactive terminal UI that asks the user about the project ecosystem, language, and framework.
- [supervisor.py](supervisor.py) — orchestrates the coding/review cycle, validates changed files, and parses review verdicts.
- [coding_agent.py](coding_agent.py) — LangGraph coding agent with file and command tools.
- [task_agent.py](task_agent.py) — task-oriented agent variant that can also handle project work.
- [review_agent.py](review_agent.py) — review-only agent that checks the implementation and returns structured feedback.
- [tool.py](tool.py) — shared tool definitions and split between coding and review capabilities.
- [prompt.py](prompt.py), [review_prompt.py](review_prompt.py), [super_prompt.py](super_prompt.py) — system prompts used by the agents.
- [agent_utils.py](agent_utils.py) — utility logic used to normalize tool calls from model output.
- [agent_wiring_guide.md](agent_wiring_guide.md) — notes on the LangGraph agent design and tool boundaries.
- [PROJECT_PLAN.md](PROJECT_PLAN.md) — project roadmap and implementation milestones.

## How the workflow works

1. The CLI starts through [main.py](main.py).
2. The user is prompted to choose an ecosystem and framework through [app_ui.py](app_ui.py).
3. The task enters the supervisor loop in [supervisor.py](supervisor.py).
4. The supervisor chooses the primary agent based on the task type.
5. The coding agent attempts the work using tools from [tool.py](tool.py).
6. The review agent examines the result and returns a verdict such as:
   - approve
   - request_changes
   - needs_discussion
7. If the review is not approved, the supervisor revises the task and runs another cycle.
8. The cycle stops when the result is approved or the round limit is reached.

## Key behaviors in the supervisor

The supervisor currently includes:

- max-round enforcement
- structured review parsing
- file verification against a project snapshot
- path safety checks for reported files
- escalation when the agent fails or the review output is malformed

This makes it more robust than a plain agent-to-agent loop, but it is still best described as a prototype workflow rather than a fully hardened production system.

## Tools and permissions

The shared tools in [tool.py](tool.py) include:

- file read/write/list/search actions
- project-scoped read and validation commands
- current time helper
- DuckDuckGo search
- path validation for project-root safety

The coding and review agents receive different subsets of tools:

- coding tools: file editing, project-scoped validation commands, and search
- review tools: mainly read-only inspection and validation tools

This separation is intentional and is documented in [agent_wiring_guide.md](agent_wiring_guide.md).

## Local model setup

This project expects a local OpenAI-compatible API endpoint. Configure it with environment variables before starting the application. Copy [.env.example](.env.example) as a reference and set the variables in PowerShell or your process manager:

```powershell
$env:DEX_MODEL_BASE_URL = "http://127.0.0.1:1234/v1"
$env:DEX_MODEL_API_KEY = "lm_studio"
$env:DEX_CODING_MODEL = "google/gemma-4-e2b"
$env:DEX_TASK_MODEL = "google/gemma-4-e2b"
$env:DEX_REVIEW_MODEL = "google/gemma-3-4b"
```

The supported settings are:

- `DEX_MODEL_BASE_URL`
- `DEX_MODEL_API_KEY`
- `DEX_CODING_MODEL`
- `DEX_TASK_MODEL`
- `DEX_REVIEW_MODEL`
- `DEX_MODEL_TIMEOUT`
- `DEX_MODEL_MAX_RETRIES`

The defaults preserve the existing LM Studio setup. At startup, the application checks the configured endpoint's `/models` route before showing the task interface. If the check fails, it prints the configuration or connection problem and exits without accepting work.

## Future extension / wrapper vision

This project is intentionally structured as a foundation for a future installed extension or desktop wrapper that can work fully offline or in a self-hosted environment without depending on public internet services or recurring paid frontier-model usage while still aiming to preserve high-quality output.

The long-term idea is:

- a user downloads the extension or wrapper package
- the user connects it to a locally hosted model service running in Docker or another private environment
- the app asks for the provider configuration, such as:
  - base_url
  - api_key
  - model name
  - provider type
  - optional timeout and retry settings
- the system saves this configuration locally and uses it for future runs
- the app can work with local, private, or enterprise-hosted models instead of requiring internet access for every request

This is the core product vision: give teams the ability to run their own model stack locally, keep costs under control, and maintain strong-quality results without paying continuously for expensive premium tokens when a private or local model can do the job well.

Example configuration shape for a local or self-hosted model:

```json
{
  "provider": "openai-compatible",
  "base_url": "http://host.docker.internal:1234/v1",
  "api_key": "lm_studio",
  "model": "google/gemma-3-4b",
  "temperature": 0.2,
  "max_tokens": 2048
}
```

For an offline model hosted in Docker, the same idea applies: the user fills in the base URL, model name, and API key or empty/non-required key field, and the app connects to the local service automatically.

This is the direction we want to move toward: a local-first, self-hosted AI workflow where the user can plug in their own private model endpoint and start working without depending on public cloud APIs.

## Development status and intended direction

At the present stage of development, the project is still a local prototype and not yet packaged as a user-facing extension or installer. The core agent loop works, but it still assumes a running local endpoint and direct config values in code.

The intended future product direction is to make this a practical self-hosted AI workflow for teams that want better local-model performance, lower costs, and strong quality comparable to frontier-level results without continuous frontier-model spending.

The future product direction is:

1. package the app as an extension or wrapper interface
2. allow model config input through a settings panel or config file
3. support offline and local Docker-hosted LLM endpoints
4. validate credentials and connection health before a task starts
5. let users keep provider settings saved locally for repeated work
6. make the product usable without exposing a dependency on internet-only services

This means the current project is the engine and orchestration layer, while the extension/wrapper layer is the next stage of productization.

## Requirements

The project depends on:

- Python 3.10+
- LangChain and LangGraph packages
- OpenAI-compatible SDK support
- LM Studio or another compatible local model server
- terminal UI support via `questionary` and banner output via `pyfiglet`

The pinned dependency list is in [requirement.txt](requirement.txt).

## Setup and run

### 1. Create a virtual environment

```bash
python -m venv .venv
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```bash
pip install -r requirement.txt
```

### 3. Start the local model server

Make sure your local model endpoint is running and reachable. For example, with LM Studio, start the local server and confirm the endpoint is available at:

```text
http://127.0.0.1:1234/v1
```

### 4. Run the app

```bash
python main.py
```

The app will:

- validate the model configuration and endpoint health
- initialize secret-safe structured logging for task and review lifecycle events
- show the banner and project setup prompts
- ask for ecosystem / framework / language
- prompt for a task
- run the supervisor workflow

### 5. Exit the loop

Type one of the following at the task prompt:

```text
exit
quit
stop
```

Operational logs include a short task ID, agent, round, verdict, and status. Prompt text, session context, and API keys are excluded from these lifecycle logs.

## Current status

This project is in an active prototype stage.

The current code verifies that the modules compile successfully and the orchestration loop is operational, but the solution still depends on the quality and availability of the local model backend. In other words, the project is working structurally, but the reliability of the completed task output depends on the model behavior and the tools it can call.

The automated test suite and dependency check pass in the current virtual environment. Live-model acceptance requires the configured OpenAI-compatible server to be running at the configured `DEX_MODEL_BASE_URL`; when it is unavailable, startup health checks stop the application before accepting tasks. A live non-mutating supervisor smoke test has passed against LM Studio.

### Live acceptance record

On 2026-09-19, the `/models` health check passed and a non-mutating task completed through `task_agent`. The first smoke test exposed a stale `coding_tools` reference in [task_agent.py](task_agent.py) after the task agent had been restricted to `task_tools`. The reference was corrected, and the same request then completed successfully. Post-fix validation passed 28 tests, compilation, and dependency checks.

## Notes and limitations

- This is not a completed production-ready product.
- The project relies on a local OpenAI-compatible server.
- Tool execution is intentionally restricted for safety, but it still depends on correct model behavior.
- Review output must remain in the expected structured format for the supervisor to parse it correctly.
- The workflow is designed for local experimentation and iterative development.

## Recommended next steps

Future work expected in the roadmap includes:

- environment-based model configuration
- stronger validation and health checks
- additional unit tests
- improved review-output robustness
- optional API layer and broader deployment readiness

See [PROJECT_PLAN.md](PROJECT_PLAN.md) for the project roadmap and milestone details.

## Verification note

The project was checked before this README was finalized. The following validation passed:

```bash
cd "c:\Users\shashank tandan\Desktop\project_AI"
.\.venv\Scripts\python.exe -m py_compile main.py app_ui.py supervisor.py coding_agent.py task_agent.py review_agent.py tool.py prompt.py review_prompt.py super_prompt.py agent_utils.py sample.py
```

This command produced no errors, confirming the current Python modules compile successfully.
