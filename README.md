# DEX-AGENT

**Your own private team of coding agents. You choose the team, it runs on your model, and nothing in your project changes until you say yes.**

DEX-AGENT is a coding agent for the terminal. It is made for people who run open-source models on their own graphics card and do not want to pay for an API. If you have an API key, you can use that too.

![DEX-AGENT in the terminal: a team of agents works on a request while the live panel shows progress and votes](docs/live-panel.png)

*The live panel during a demonstration. An imitation model answers here, so no tokens are counted.*

> **Status: prototype.** The app's own steps are covered by automatic tests. It has been tried with an online model, but not yet with a local one. Use it on projects that are saved in git.

**New here?** [ARCHITECTURE.md](ARCHITECTURE.md) explains in simple words how a request travels through the agents, where every API call goes, and what is saved.

## What it does

- **Works with your model:** LM Studio, Ollama, llama.cpp, Jan, vLLM, or any OpenAI-compatible server.
- **A team in plain words:** "5 workers, 2 supervisors, 2 evaluators, 1 tester". No config files.
- **Checked work:** other agents review every change. One objection sends the work back.
- **You decide:** you see every added and removed line before your project changes.
- **Privacy built in:** secret files are closed to agents, and recognised keys are hidden before text is sent to a model.
- **Live panel:** see what every agent is doing, and how the votes stand, while they work.
- **Memory and skills:** agents remember earlier work, and you can teach them how you like things done.
- **Fits your computer:** it reads your graphics card and tells you which model and team size make sense.

## Install

You need Python 3.10 or newer, and a model server or an API key.

```powershell
git clone https://github.com/shashank-tandan21/DEX-AGENT.git
cd DEX-AGENT
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirement.txt
pip install --no-deps -e .
```

The last line adds the `dex` command. On Linux and macOS, use `source .venv/bin/activate` instead of the `Activate.ps1` line. The app has been tested on Windows only.

## Start

1. Start your model server, for example LM Studio's local server or Ollama.
2. Open a terminal in the project you want to work on and type `dex`, or name the folder:

```powershell
dex "C:\path\to\your\project"
```

The first time, the app looks for model servers on your computer, lets you pick a model, and checks that it can use tools. Then it asks about your project and your team. After that, type what you want:

```text
Create a function that checks email addresses, with tests
Fix the crash when the list is empty
How does the login work?
```

Agents work only in that folder. The app refuses a whole drive, your home folder, and any folder that contains DEX-AGENT itself. Type `exit` to leave.

### Commands

Type `/` for the menu.

| Command | What it does |
|---|---|
| `/skills` | Teach your agents how you like things done |
| `/team` | Choose how many agents work for you |
| `/memory` | See, search or delete what the agents remember |
| `/settings` | Everything below in one menu |
| `/model`, `/auto` | Choose a model, or let the app pick one |
| `/project`, `/about`, `/stack` | Change the folder, or describe the project |
| `/privacy`, `/status`, `/help` | Where your code goes, what is in use, examples |
| `/continue` | Go on after a model failed halfway |

## Which model fits my graphics card?

Setup reads the name and memory size of your graphics card and tells you which models fit. `/status` shows the card again. Nothing about your hardware is sent anywhere.

| Graphics memory | Models that fit | Good for |
|---|---|---|
| 4 GB | up to about 5B | Questions, very small changes |
| 8 GB | up to about 11B | One small function or fix at a time |
| 16 GB | up to about 25B | Real work on small and medium tasks |
| 24 GB | up to about 38B | Real work, also with a team |

These are estimates for models compressed to about 4 bits. **Small models cannot build whole projects well, and a bigger team does not change that.** The app warns you when a model is too big for the card, when a team would not help, and when a task looks too big. It never stops you. The checks go by the number in the model's name, so a model without one gets fewer warnings.

Local servers often start models with a small context window. Coding needs more: 16,000 tokens or higher is a good start if your card has room.

### Using an API key

Choose "Use an API key" for OpenRouter, Google Gemini, Groq, OpenAI, Mistral or DeepSeek, or type any OpenAI-compatible address. These services receive your requests and the project files the agents read.

A key is saved only if you agree, as plain text in `~/.dex-agent/config.json`. Otherwise you are asked for it at each start.

### Auto mode

With **Auto**, the app picks the model and moves to another one when a model is busy, over its limit or cannot use tools. It stays on the server you chose, prefers free and low-cost models, and never moves from a local server to an online one.

## Design your own team

Press Enter at the first question for one coder and one reviewer, or describe a team in plain words. `/team` changes it later:

```text
/team 5 workers, 2 supervisors, 2 evaluators, 1 tester
```

1. The app makes a temporary copy of the project, without secret files, links and installed packages.
2. The supervisor splits the request between the workers. You can also do that: `@worker1 create a.py @worker2 create b.py`.
3. A file belongs to one worker at a time. Workers that need the same file take turns, and the next one must read it first, so nobody's part gets lost.
4. Every evaluator looks for something different, and testers run checks. One objection sends the work back.
5. When you accept the preview, the files are copied into the project, all or none. If you changed one of them meanwhile, nothing is overwritten.

You can have up to 100 workers, 20 supervisors, 20 evaluators and 20 testers. With more than one supervisor, each leads its own group and checks that group's work. With a local model the members take turns; with an online service three work at once (`DEX_PARALLEL` changes that).

If the reviewers do not approve, you see why, and can still accept the work. If a model fails halfway, the finished part is kept until you close the app or start other work.

Projects over 500 MB are too large to copy. There, one coder works in the project directly, and changes you decline are undone.

## Privacy and guardrails

`/privacy` shows where your code goes. With a local model it stays on your computer or network.

- **Secret files** such as `.env`, private keys and `.git` cannot be read, changed or copied by an agent.
- **Keys and passwords inside code** are replaced with names such as `HIDDEN_SECRET_1` before text is sent to a model, and put back when a file is written.
- **Programs:** agents can run only a short list of checks, and a check never runs a program or script that lies in the project under the same name.
- **Tests and web searches** need your permission every time. `pytest` is blocked while the project contains secret files.
- **Staying on the task:** a worker that wants to change an existing file its task does not name needs your permission.
- **Text in files is data.** Agents are told not to follow instructions they find in files.
- **No tracking:** LangSmith uploads are switched off.

**What is not protected:**

- Secrets are found by pattern, so unusual ones can be missed. Names, emails and other personal data are not hidden.
- Tests that you allow can do anything your user account can. Changes made by them are not undone, so commit your project first.
- For the strongest privacy, use a local model.

## Teach your agents with skills

A skill is a short text that tells your agents how you like things done: a code style, a checklist, the steps for a release.

```text
/skills new                       write a skill
/skills add C:\path\to\skill      add a text file, or a folder with a SKILL.md
/code-style Add a login page      make every agent follow the skill code-style
```

Agents see the name and description of every skill and read the full text when it fits their work. A weak model may forget to; starting the request with `/<skill>` always works.

Skills are saved in `~/.dex-agent/skills`. You see the whole text and must agree before one is saved. A skill gives instructions, never new rights. Of a folder, only `SKILL.md` is used, not its scripts. Read skills from other people before you add them.

## Agents remember earlier work

After every request the app saves a short record on your computer: who asked, what was done, which files changed, and what the reviewers said. Every agent gets a short briefing from it before it starts.

- Decisions in your requests ("always use tabs") become project rules that every agent gets. `/memory rule <text>` adds one.
- `/memory find <words>` searches, `/memory forget <id>` and `/memory clear` delete, and `/memory off` stops saving.
- Nothing is shared by default. `/memory share <name>` also writes your new records to `.dex-memory` in the project, so a team can share them through git. Look through that folder first.

Records are plain text. They hold your requests and the agents' reports, not your code. Recognised keys are removed before saving; unusual ones can be missed. With an online model, the parts that agents read are sent to that service.

## Settings through environment variables

These override the saved choice. [.env.example](.env.example) lists them; the app does not load `.env` files itself.

| Variable | Meaning |
|---|---|
| `DEX_MODEL_BASE_URL`, `DEX_MODEL_API_KEY` | The server and its key |
| `DEX_CODING_MODEL`, `DEX_TASK_MODEL`, `DEX_REVIEW_MODEL` | The model for each kind of work |
| `DEX_MODEL_TIMEOUT`, `DEX_MODEL_MAX_RETRIES` | Seconds to wait for an answer, and how often to try again |
| `DEX_PROJECT_ROOT` | The folder the agents work in |
| `DEX_PARALLEL` | How many agents may ask an online service at once, 3 by default |

## Known limits

- How good the result is depends on your model. The app can keep a weak model from doing damage, but it cannot make it clever.
- One worker with about 30 files or more can run out of steps. Use more workers or smaller requests.
- Ctrl+C waits until the model has answered.
- A renamed project folder loses its memory.
- DuckDuckGo often refuses automatic searches, so web search may not work.

## Plans

- Test with real local models on cards from 8 to 24 GB
- Test on Linux and macOS
- An app window or editor extension around the same engine

[PROJECT_PLAN.md](PROJECT_PLAN.md) holds the original roadmap.

## Test files

The files whose names start with `test_` are there for testing only. They check that DEX-AGENT still works after a change, for example that keys are hidden, that agents cannot open secret files, and that a team does not overwrite its own work. The app runs without them.

Run all tests with:

```powershell
python -m unittest
```

`OK` at the end means that everything passed. The tests use an imitation model server on your computer, so they need no key, no internet and no tokens. They check the app's own steps, not how good a real model's code is.

## For developers

[ARCHITECTURE.md](ARCHITECTURE.md) lists what each file does and how to add a tool or a role. Please run the tests before you share a change.

## Licence

[MIT](LICENSE). You may use, change and share DEX-AGENT, as long as you keep the licence text.
