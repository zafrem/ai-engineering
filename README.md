# ai-engineering

A personal work manager for one person on a Mac: see your projects, give work to AI agents (code, short
videos and blog posts), and have a separate verifier check it. From your phone or a small device you can see
where the work stands and leave new orders.

## Quick start

```
git clone https://github.com/<owner>/ai-engineering.git && cd ai-engineering
./setup.sh                 # add --media for video production, --app for the menu bar app
cd server && .venv/bin/python agents.py
```

In the dashboard: **Add project** (with its local folder), then **Tasks → New task**.

A task goes down a timeline: Backlog → Curating → Planning → Executing → AI Verify → Review → QA Verify →
Deploying → Done. You approve the start and review the result; the server moves everything else.
Nothing is committed or deployed.

The dashboard:

| View | Shows |
| --- | --- |
| Projects | How many tasks need you, are running, wait in the Backlog or are done; each project with its open items and last activity on GitHub |
| Tasks | Tasks grouped by what they wait for, each with a progress bar over the stages |
| Devices | Devices paired with your relay, when each last connected, what each may see, and **Remove** |
| New agent | A `claude` or `agy` chat in one of your folders |

## What you need

| For | Needed |
| --- | --- |
| Everything | macOS, Python 3.9 or later, git |
| Agents | `claude` or `agy`, signed in with your own account |
| GitHub status | `gh auth login`, or a read-only token in `TASKS_GITHUB_TOKEN` |
| Menu bar app | Python 3.10 or later for the build |
| Video | Google Chrome, ffmpeg, Gemini and Flow access (account in English, or Korean with `"ui_language": "ko"`) |
| Phone and device access (optional) | your own Vercel account, see `relay/README.md` |
| Calendar and to-do (optional) | the relay and a Google account |

## Your settings

Everything personal stays outside the repository, in `~/.ai-tasks/`.

| Setting | How to set it |
| --- | --- |
| Projects, folders, test commands | dashboard, or `server/serve.py project <id> …` (format: `server/projects.example.yaml`) |
| Folder where agents may work (default `~/github`) | menu **Settings → Set agent folder…**, or `agents.py --root` |
| Coding rules | `~/.ai-tasks/rules.yaml`, `~/.ai-tasks/rules/<project id>.yaml` (defaults: `server/rules.default.yaml`) |
| Video folder | menu **Settings → Set video folder…**, or `server/media_setup.py use <folder>` |
| Blog folder | menu **Settings → Set blog folder…**, or `server/blog_setup.py use <folder>` |
| Blog site, user, categories, checks | `<blog folder>/blog.json` (password only in the `WP_APP_PASSWORD` environment variable) |
| Channel name, languages, website language, characters | `<video folder>/media.json` |

## From outside (optional)

Deploy `relay/` to your own Vercel account ([`relay/README.md`](relay/README.md)). The Mac only calls out; no
port is opened.

| You can, from a paired device | You cannot |
| --- | --- |
| See projects and the stage of each task | Start, approve or cancel a task |
| See an English sentence or question, from your own sheet |  |
| Leave an order, which is filed in the Backlog | Run anything on the Mac |
| See your calendar, to-do and unread mail titles, if you switch them on for that device | Read mail bodies, or send anything |
| Mark a to-do completed, if you allow that for the device | Add, edit or delete to-dos or events |

- Pair a phone with a one-time code, or a device without a keyboard by approving the code it shows.
- Calendar, to-do and mail titles come from a small script in your own Google account ([`integrations/google/README.md`](integrations/google/README.md)).
- Titles of tasks, private-repository issues, events and mail are stored on the relay. Pair only devices you trust, and remove the ones you no longer use.

## Layout

| Path | Contents |
| --- | --- |
| `server/` | Dashboard, verification, menu bar app, device status server |
| `workers/media/` | Video production worker |
| `workers/blog/`, `templates/blog-project/` | Blog posts: format, checks, WordPress draft upload |
| `templates/video-project/` | Folder layout and file formats for a video project |
| `relay/` | Optional Vercel relay: status, orders and calendar on your devices |
| `integrations/google/` | Optional script: calendar, to-do and mail titles on your devices |
| `.claude/skills/work-evidence/` | The evidence rules agents follow before saying work is done |
| `docs/SRS.md` | Requirements, including what is not built yet |

## Blog posts

```
python3 server/blog_setup.py use ~/my-blog     # an empty folder gets the template
python3 workers/blog/blog.py check hello-world
python3 workers/blog/blog.py draft hello-world en --yes
```

The folder's `README.md` describes the post format. Posts are only ever uploaded as drafts.

## License

Apache License 2.0, see `LICENSE`.

## Limits

- Agents and test commands run on your Mac without a sandbox. Use folders and code you trust.
- Video production drives the Gemini and Flow websites. Check their terms; interface changes can break it.
- Deploying is a placeholder: no deployment target yet.
- The "new function needs a test" rule checks Python only, and only that a test file names the function.
- Not built yet: approvals from a phone, tasks from GitHub issues, MCP access for agents you start yourself.
