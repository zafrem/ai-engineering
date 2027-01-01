# Status server (SRS stage 0)

Read-only view of every registered project: In progress, To do, Pending approval. It reads GitHub and never writes to it.

## Setup

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Use

```
.venv/bin/python serve.py project my-app --repo owner/my-app --priority 5   # add or update
.venv/bin/python serve.py serve                                             # http://127.0.0.1:8770
.venv/bin/python serve.py pair --name phone                                 # one-time code
.venv/bin/python serve.py revoke <device_id>
.venv/bin/python -m unittest                                                # tests
```

The list is `~/.ai-tasks/projects.yaml` (format: `projects.example.yaml`). A launcher can call `serve.py project` to fill it; that command does not keep comments.

Set `TASKS_GITHUB_TOKEN` to a fine-grained read-only token. Without it the `gh` login is used, which usually has write access too.

## How items are listed

| Source | List |
| --- | --- |
| Open PR, ready, CI passed or no CI, no changes requested | Pending approval |
| Any other open PR | In progress |
| Open issue, and the project's `next` note | To do |

Only active projects count toward the totals. At most 50 issues and 50 PRs per repository are read.

## Not done yet

- This server is local only (`127.0.0.1`, plain HTTP). For access from outside, `relay.py` pushes status to the relay in `../relay`, and the dashboard files orders left there into the Backlog.
- Commands and approvals (stage 1).
- Media episodes: they are still served by `workers/media/produce_daemon.py`.
- Pairing codes are issued on the command line, not from a web screen (FR-34).

## Dashboard (projects, agy and claude)

```
.venv/bin/python agents.py                 # opens in your browser; the menu bar app does this for you
```

- **Projects:** counts of tasks that need you, run, wait or are done; add projects, change their status, see the three lists (dashboard tasks and GitHub items) and the date of the last GitHub activity.
- **Tasks:** see below.
- **Devices:** devices paired with the relay, the most recently seen first. Switch calendar and to-do, mail and completing to-dos on per device, or remove one.
- **Agents:** start `agy` or `claude` in a folder inside `~/github` (change with `--root`) and chat. Sessions running in your terminals are listed, view only. Only pick folders you trust.
- **Plan** asks the agent not to change your project. **Edit files** lets it change files. Permission requests cannot be approved here; rules you already allowed in each CLI still apply.
- Listens on `127.0.0.1` only and needs a secret link, new at each start. Reads orders from the relay when one is set up; agent sessions are not reachable from it. Chat history is kept in memory only.

## Menu bar app

```
./build_app.sh        # makes "dist/AI Tasks.app" (needs Python 3.10+, e.g. Homebrew's)
```

Move the app to `/Applications` and open it: the dashboard opens in your browser. Later, click the board-and-check icon in the menu bar and choose **Open AI Tasks**, or open the app again. The device status server, relay sender, pairing and the list of paired devices are under **Phone and devices**. **Start at login** starts it quietly (writes `~/Library/LaunchAgents/com.ai-tasks.menubar.plist`); if you move the app later, switch it on again. To change the icons, edit `make_icons.py` and run it with `.venv-app/bin/python`. The media worker is not included.

- Settings are in `~/.ai-tasks/app.json`, logs in `~/.ai-tasks/logs/`. The GitHub token goes in the Keychain and is not passed to agents. The relay token stays in `~/.ai-tasks/relay-token`.
- Each user needs their own project list, GitHub access, relay, and `claude` or `agy` sign-in.
- The build is not signed with an Apple Developer ID or notarized. On another Mac, the user has to allow it under System Settings → Privacy & Security. It runs on the same processor type it was built on (Apple silicon here).

## Verification

An agent in **Edit files** mode is told to follow the `work-evidence` skill (`.claude/skills/work-evidence/SKILL.md`): it writes `.evidence/evidence.json` with its claims, how to check them and what it did not check. **Verify** on a project card then:

1. Runs the project's test command itself (`serve.py project <id> --test "…"`; the web page cannot set it). This runs the changed code on your Mac without a sandbox.
2. Gives a separate verifier your goal, the diff, the changed files, the evidence and the test output. It starts in an empty folder and never sees the writer's conversation. `claude` runs with no memory, project instructions or tools.
3. Says who acts next: **Passed**, **Redo** (tests failed) or **Needs you** (cannot be checked, or tests and verifier disagree).

The changes are sent to the verifier model's service; secret-like files are left out. Results are kept in `~/.ai-tasks/reviews/`.

## Tasks and coding rules

**Tasks → New task** gives a task its own timeline. The server moves it (`tasks.py`); agents cannot.
It waits for you to approve the start and to review, when the agent has a question, and when a check cannot decide.
A failed check goes back to the writer, at most 3 attempts. Review approval is tied to the exact changes.
One task at a time per folder. A cancelled task leaves its changed files as they are.
Tasks are saved in `~/.ai-tasks/tasks/`.

Rules start from `rules.default.yaml`. Add or replace them by `id` in `~/.ai-tasks/rules.yaml` or
`~/.ai-tasks/rules/<project id>.yaml`:

```yaml
rules:
  - {id: lint, check: command, run: ruff check ., on_fail: redo}
  - {id: smoke, check: command, run: ./smoke.sh, stage: qa_verify, on_fail: human}
  - {id: naming, guide: Use snake_case for functions.}
  - {id: new-function-needs-test, disabled: true}
```
