# How DEX-AGENT works

This guide is for first-time readers. It explains who does what, which information goes where, and which file holds the code.

**In one sentence:** you type a request in the terminal, a team of AI agents does the work in a private copy of your project, other agents check it, and nothing reaches your project until you say yes.

## 1. Words used here

| Word | Meaning |
|---|---|
| Model | The AI that writes text. It runs on your computer (Ollama, LM Studio) or at an online service. |
| Model server | The program or service that runs the model. DEX-AGENT talks to it. |
| API call | One message from DEX-AGENT to a server, and its answer. |
| Agent | A model with a job description and a few tools, such as "read a file". |
| Tool | An action that DEX-AGENT carries out for the agent. The model only asks for it. |
| Token | A small piece of text, about four letters in English. Services count and charge by tokens. |

## 2. The whole picture

```mermaid
flowchart TD
    You([You type a request]) --> Main[Terminal app<br>main.py]
    Main --> Router{Question or work?<br>supervisor.py}
    Router -- question --> Assistant[Assistant<br>can only read]
    Assistant --> Answer([Answer])
    Router -- work --> Copy[Private copy of the project<br>without secret files<br>team.py]
    Copy --> Plan[Supervisor splits the work]
    Plan --> Workers[Workers write code<br>each in its own files]
    Workers --> Check[DEX-AGENT checks the files itself<br>no AI]
    Check --> Review[Evaluators, testers<br>and group supervisors vote]
    Review -- problems found --> Workers
    Review -- approved --> Preview{You see every change}
    Preview -- yes --> Project[(Your project)]
    Preview -- no --> Discard([Your project stays as it was])
```

## 3. One request, step by step

Example: you type `Create a login page`, with a team of 2 workers, 1 evaluator and 1 tester.

1. **Question or work?** Clear requests are sorted by simple rules, without AI. Only an unclear one costs a short API call. If there is still doubt it counts as work, because you see every change anyway.
2. **Private copy.** The project is copied to your temporary folder. Secret files, links and installed packages are left out. A file that another program has locked is skipped, and you are told.
3. **Plan.** The supervisor reads the project and gives each worker a task and its files. With several supervisors, the main one splits the work into areas, and each group supervisor splits its area between its own workers. With one worker there is no plan.
4. **Work.** Each worker reads and writes files with tools. Workers that depend on others wait for them. A shared board shows what the others have finished. Workers that need the same file take turns: the next one must read it first and keep what is there. A worker that finds a file in use finishes its other work, and gets another turn when the file is free.
5. **Check without AI.** DEX-AGENT compares the files with their earlier state. A worker that claims a file it did not write is sent back.
6. **Review.** Evaluators and testers each judge alone and do not see each other's votes. Group supervisors check their own area.
   - One "request changes" sends the work back. One worker then fixes all problems. There are at most 3 rounds.
   - A mere doubt does not stop the work when more than half approve, but you see the doubt.
7. **Your decision.** You see every file with its added and removed lines. If the reviewers never approved, you get a clear warning, "Discard" is the first choice, and you can still accept the work.
8. **Apply.** The files are copied into your project, all or none. If you changed one of them in the meantime, nothing is overwritten and you are told where the team's version is.
9. **Remember.** A short record of the task is saved for the next agents.

**When a model fails halfway,** the finished part is kept. You choose: try again, let auto mode pick another model, or choose one yourself. `/continue` goes on later. This works until you close the app or start other work.

## 4. Every API call: where, when and what

DEX-AGENT has no server of its own. It sends nothing to its authors and collects no usage data. These are all the connections it makes:

| # | When | Goes to | What is sent | File |
|---|---|---|---|---|
| 1 | You set up a model | Ports 1234, 11434, 8080, 1337 and 8000 **on your own computer** | "Which models do you have?" No project data | `model_setup.py`, `health.py` |
| 2 | Start of the app, `/model`, first use of auto mode | `GET <server>/models` | Your API key, if the server needs one | `health.py` |
| 3 | You choose a model, or auto mode tries a new one | `POST <server>/chat/completions` | "What time is it?", to see whether the model can use tools | `llm.py` |
| 4 | An unclear request | same address | Your request, project rules and a memory briefing | `supervisor.py` |
| 5 | You ask a question | same address | Question, project notes, briefing, files the assistant reads | `task_agent.py` |
| 6 | Planning, with 2 or more workers | same address | Request, notes, briefing, files the supervisor reads | `team.py` |
| 7 | Each step of a worker | same address | Its task, the others' tasks, briefing, skills, files it read, results of its tools | `coding_agent.py` |
| 8 | Each step of an evaluator, tester or group supervisor | same address | Request, workers' summary, the changed lines, briefing, files it reads | `review_agent.py`, `team.py` |
| 9 | An agent wants to search the web **and you say yes** | `html.duckduckgo.com` | Only the search words shown to you | `tool.py` |

`<server>` is the one address you chose. DEX-AGENT never moves to another server by itself, and never from your computer to an online service.

Two things can still use the internet: tests that you allow (`pytest` runs your project's code), and your own model server, if you set it up that way.

**One conversation is several calls.** A model cannot open files. It asks, DEX-AGENT does it, and the model gets the result in the next call:

```mermaid
sequenceDiagram
    participant W as Worker (agent.py)
    participant P as Secret filter (privacy.py)
    participant M as Model server
    participant T as Tools (tool.py)
    W->>P: task + briefing
    P->>M: call 1, known secrets replaced
    M-->>W: "please read app.py"
    W->>T: is this file allowed?
    T-->>W: text of app.py
    W->>P: everything so far + the file
    P->>M: call 2, known secrets replaced
    M-->>W: "replace this line"
    W->>T: is this file yours? then change it
    T-->>W: done
    W->>P: everything so far
    P->>M: call 3
    M-->>W: STATUS: done, FILES: app.py
```

Every model call goes through one function, `_ask` in `llm.py`. That is why the secret filter cannot be skipped by a new agent.

**How many calls does a task need?** A small change with one coder and one reviewer takes about 4 to 8. Every extra evaluator or tester adds 1 to a few per round, and every worker about 3 or more. The live panel shows the tokens while the team works.

**Waiting and errors.** Each call has a time limit (`DEX_MODEL_TIMEOUT`). In auto mode, a busy online model rests for 1 minute and one over its limit for 5 minutes, while another model of the same server takes over. At most 3 agents ask an online service at once; set `DEX_PARALLEL` if your key allows more. A local model answers one agent at a time.

## 5. The agents and their limits

The limits are in the code. An agent cannot talk its way past them.

| Agent | Can do | Cannot do |
|---|---|---|
| Router | Answer WORK or ANSWER | Use any tool |
| Supervisor | Read, plan, check its group's work | Change files |
| Worker / coder | Read; write, edit, move, copy and delete in the private copy; ask for a web search or tests | Touch a file while another worker is using it, leave the project, open secret files, run programs |
| Evaluator / reviewer | Read | Change files, run anything |
| Tester | Read, run approved checks | Change files with its tools |
| Assistant | Read, answer | Change files |

- **Staying on the task:** when a worker was given certain files and wants to change another existing file, you are asked first. If its task names that file, it may change it without asking.
- **Unrelated changes:** evaluators are told to reject changes that the request did not need, and the preview shows all of them to you.
- **Commands:** only a fixed list is allowed, such as a syntax check, `ls` and `cat`. Tests need your yes every time. A check never runs a program or script that lies in the project under the same name.
- **Text in files is data.** Agents are told not to follow instructions found in files. A model can still be fooled, which is why the limits above do not depend on the model.
- **No endless work:** one agent run stops after 50 steps, one task after 3 review rounds.

## 6. Privacy

| Your data | Where it stays |
|---|---|
| Code, with a local model | On your computer |
| Code, with an online service | That service receives the files the agents read. `/privacy` names it |
| Secret files (`.env`, private keys, `.git`, cloud logins) | Never read, copied or sent by the agents |
| Keys and passwords inside code | Replaced with names like `HIDDEN_SECRET_1` before sending, and put back when the file is written |
| API key | In memory. Saved only if you agree, as plain text in your user folder |
| Project memory | On your computer. Shared only after `/memory share` |

**What is not protected:** a secret in an unusual format can be missed. Names, emails and other personal data are not hidden. Tests that you allow can do anything your user account can. For the strongest privacy, use a local model.

## 7. Memory

Agents forget everything when they finish, so DEX-AGENT writes the notes for them (`memory.py`). Before each run, every agent gets:

1. **Project rules**, always. Sentences such as "Decision: prices are whole cents" in your requests are saved as rules, and you are told. `/memory rule <text>` adds one yourself.
2. **The team board**: what the others finished in this task.
3. **Recent and related work**: the latest 3 tasks and up to 4 older ones that fit.

It can look up more with the tool `recall_memory`. `/memory help` shows how to search, delete, share or switch it off. A record holds your request, a summary, file names and the review, but not your code.

### Skills

Memory is what happened; a skill is how you want things done (`skills.py`). It is a text file that you write or add with `/skills`.

- **Chosen by you:** `/code-style Add a login page` puts the full text of `code-style` in front of every agent's task: planner, workers and reviewers.
- **Chosen by an agent:** otherwise each agent sees one line per skill and can read the full text with the tool `read_skill`.

A skill cannot unlock a tool, a secret file or another folder, because those limits are in the code. With an online model, that service receives the skill texts that are used and the one-line list.

## 8. What is saved on your computer

| Place | Content |
|---|---|
| `~/.dex-agent/config.json` | Server, model, project notes, team, and the key if you agreed |
| `~/.dex-agent/memory/` | One file of records per project |
| `~/.dex-agent/skills/` | Your skills, one folder each |
| `<project>/.dex-memory/` | Shared records, only after `/memory share` |
| Temporary folder, `dex-team-*` | The private copy. Deleted after the task; leftovers of a crash after a day |
| Temporary folder, `dex-kept-*` and undone work | Finished or undone work that did not reach your project. You can delete it |

`~` is your user folder, for example `C:\Users\you`.

## 9. The live panel

While the team works, the top right corner shows real progress, updated twice a second:

```text
╭─ LIVE ─────────────────────────────────────╮
│ Supervisors █████░░░░░░░░░  33%  2 working │
│ Workers     ██████████████ 100%  4/4 done  │
│ Evaluators  ██████████████ 100%  2/2 done  │
│ Testers     ██████████████ 100%  1/1 done  │
│ Approved    ████████░░░░░░  60%  3/5 votes │
│ Time 0:10   Tokens 21,480                  │
╰────────────────────────────────────────────╯
```

The first rows show how many members of each group have finished their current step. **Approved** is the share of reviewers who accept the work. It is their opinion, not a measured quality score. Tokens appear when the server reports them. The panel needs a window of at least 80 columns and 20 lines; otherwise you see plain messages.

## 10. Size and memory use

Measured on Windows 11 with Python 3.11:

| | |
|---|---|
| RAM after the start | 90 to 105 MB, depending on package versions |
| RAM while a team of 9 works, 3 at a time | about 25 MB more |
| Installed packages | about 120 MB, plus Python itself |
| DEX-AGENT's own code | under 0.3 MB, tests included |

A local model needs its own memory in addition, often several GB. That is the model server's use, not DEX-AGENT's.

## 11. Which file does what

| File | Job |
|---|---|
| `main.py` | The chat, the commands, and questions to you |
| `app_ui.py`, `dashboard.py`, `preview.py` | Colours and banner, live panel, preview of changes |
| `model_setup.py`, `health.py`, `config.py` | Finding a server, choosing a model, saving settings |
| `supervisor.py` | The rounds of work, check and review |
| `team.py` | Private copy, plan, workers, votes, pause and continue |
| `agent.py` | The loop "ask model, use tool, ask again" that every agent shares |
| `coding_agent.py`, `review_agent.py`, `task_agent.py`, `prompt.py`, `review_prompt.py` | Job descriptions of the agents |
| `llm.py` | Every model call, and auto mode |
| `hardware.py` | Reads the graphics card on this computer and gives advice; sends nothing |
| `privacy.py` | Hides secrets before a call and puts them back in files |
| `tool.py`, `files.py` | Which tool may do what, and the file actions |
| `memory.py` | Records, rules, briefing and team board |
| `skills.py` | Your skills |
| `undo.py` | Puts files back when work is not accepted |

To add a tool, add it in `tool.py` and to the list of the roles that may use it. To add a role, add one line to `ROLES` in `agent.py`.
