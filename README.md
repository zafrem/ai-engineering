# ai-engineering

A personal work manager for one person on a Mac: see your projects, give work to AI agents (code and short
videos), and have a separate verifier check it.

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

## What you need

| For | Needed |
| --- | --- |
| Everything | macOS, Python 3.9 or later, git |
| Agents | `claude` or `agy`, signed in with your own account |
| GitHub status | `gh auth login`, or a read-only token in `TASKS_GITHUB_TOKEN` |
| Menu bar app | Python 3.10 or later for the build |
| Video | Google Chrome, ffmpeg, Gemini and Flow access (account in English, or Korean with `"ui_language": "ko"`) |
| Phone access (optional) | your own Vercel account, see `relay/README.md` |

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

## Layout

| Path | Contents |
| --- | --- |
| `server/` | Dashboard, verification, menu bar app, device status server |
| `workers/media/` | Video production worker |
| `workers/blog/`, `templates/blog-project/` | Blog posts: format, checks, WordPress draft upload |
| `templates/video-project/` | Folder layout and file formats for a video project |
| `relay/` | Optional Vercel relay: status on a phone, and orders into the Backlog |
| `integrations/google/` | Optional script: calendar and to-do titles on your devices |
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
