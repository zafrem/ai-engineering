# Relay (Vercel)

Lets **external devices** (a phone, a tablet, another computer, or your own small display) see the status of the tasks on your Mac, and leave orders for it, from any network.

The relay is a mailbox and a screen (SRS "Remote Access"). The Mac pushes a small status snapshot out; devices read it and leave orders, which the Mac fetches. No port on the Mac is opened. **An order is only filed in the Backlog. Nothing starts until you press Begin on the Mac.**

```
Mac (relay.py push)  ── status ──>  Vercel + Upstash Redis  <── status, orders ──  phone or other device
Mac (dashboard)      <── orders ──
```

What leaves the Mac: project ID and name; for GitHub items and unfinished dashboard tasks the task ID, stage, list, progress, short title, one-line approval summary, update time, and whether a project has a folder (yes or no). **Titles of private-repository issues and PRs are included.** Local folder paths are not sent.

## What you need

- A Vercel account with this repository on GitHub (your own fork or copy). Protect the account with a passkey or two-step verification (NFR-10).
- The Mac side set up (`./setup.sh` in the top folder) and a GitHub login (`gh auth login`, or `TASKS_GITHUB_TOKEN` with a read-only token).

## Setup

### 1. Mac: create the secret token

The address is not known yet, so use any placeholder. The token is kept when you run `init` again.

```
cd server
.venv/bin/python relay.py init --url https://placeholder.vercel.app
pbcopy < ~/.ai-tasks/relay-token        # copies the token for the next step
```

### 2. Vercel: import the project

**Add New → Project**, import the repository, and set:

| Setting | Value |
|---|---|
| Project Name | a name of its own, for example `my-tasks-relay` |
| Root Directory | `relay` |
| Framework Preset | Other |
| Environment Variable | `RELAY_MAC_TOKEN` = the copied token (Production) |

Then **Deploy**. Do not reuse the project of another app: the relay would replace it.

### 3. Vercel: add the store

In the project, **Storage → Upstash → Redis** (free plan), and **Connect** it to this project. It adds `KV_REST_API_URL` and `KV_REST_API_TOKEN` (or the `UPSTASH_REDIS_REST_*` pair). Leave the custom prefix empty or `KV`: with another prefix the names do not match.

**Redeploy** afterwards. Environment variables apply only to new deployments.

### 4. Mac: set the real address and check

Copy the address from **Settings → Domains**. Make sure it is your project's address: `push` and `devices` send your token there. Vercel may add letters to a name that is taken.

```
.venv/bin/python relay.py init --url https://<your address>
.venv/bin/python relay.py devices       # no output and no error: token and store work
.venv/bin/python relay.py push --once   # "pushed"
```

### 5. Keep sending

Either of these. The Mac must be on and online.

- **Menu bar app:** **Phone and devices → Send status to relay**. Turn on **Start at login** to keep it after a restart. If no address is saved yet, use **Set relay address…** first.
- **Terminal:** `.venv/bin/python relay.py push` (every 30 seconds; `--interval 10`–`300`).

## Connect an external device

**Device without a keyboard (ESP32):** it asks the relay for a 6-character code (`POST /api/pair-request`), shows it on its screen and polls `POST /api/pair-poll`. On the Mac, check that the code is the one on the device, then approve it:

```
.venv/bin/python relay.py pair-approve ABC234
```

The device collects its token once (a second poll answers 410). A request lives 10 minutes; at most 5 requests per address and 30 in total per 10 minutes. Only the Mac can approve, and the approval needs the Mac token.

Make a one-time code on the Mac (8 characters, valid for 10 minutes), or use **Pairing code for phone (relay)** in the menu bar app:

```
.venv/bin/python relay.py pair --name phone
```

**Phone, tablet or another computer:** open your address in a browser and enter the code. The page reloads the status every 30 seconds and says "Out of date" when the data is older than 3 minutes.

**Your own device (script, microcontroller with HTTPS):** exchange the code for a device token once, then read the status with it.

```
curl -X POST https://<your address>/api/register -d '{"code":"ABCD2345"}'
# {"device_id":"dev-1a2b3c4d","token":"..."}     keep the token secret

curl https://<your address>/api/status -H "Authorization: Bearer <token>"
```

```json
{
  "server_time": 1800000000,
  "snapshot": {
    "updated_at": 1799999970,
    "projects": [{ "id": "app", "name": "App", "tasks": [
      { "id": "app:pr-3", "stage": "ready", "list": "pending_approval", "progress": "", "short": "Fix login" }
    ] }],
    "approvals": [{ "task": "app:pr-3", "summary": "..." }]
  }
}
```

`list` is `in_progress`, `todo` or `pending_approval`. `snapshot` is `null` until the Mac has sent one, and it expires after 7 days without a push.

## Leave an order

On the phone page, choose a project, write what should be done (up to 2,000 characters; the first line becomes the title) and press **Add to Backlog**.

- The **dashboard** on the Mac (`agents.py`, or the menu bar app) checks every 30 seconds and files each order as a task in the Backlog. Then the order is deleted from the relay. `push` alone does not take orders.
- The history of the task says which device added it. Read it before you press **Begin**: anyone holding a paired device can write one.
- Only projects with a local folder are offered. An order waits on the relay for up to 7 days, and you can remove it there until the Mac takes it. At most 50 can wait.
- After the Mac took it, the task shows under its project with its stage and what it waits for (needs `push` running). Finished and cancelled tasks are not listed. Only the title is sent, not the description or the results.

From your own device:

```
curl -X POST https://<your address>/api/orders -H "Authorization: Bearer <token>" -d '{"project":"app","text":"Fix the login page"}'
```

## Calendar and to-do

Optional: a script in your Google account can put your events and tasks on devices you choose. See [`../integrations/google/README.md`](../integrations/google/README.md).

## Manage devices

**Remove a device** (for example a lost phone), which also removes its waiting orders. The dashboard's **Devices** page lists them with the time each last connected and has a **Remove** button. In the menu bar app: **Phone and devices → Paired devices (relay)**. In a terminal:

```
.venv/bin/python relay.py devices            # ids and names
.venv/bin/python relay.py revoke <device_id>
```

## Updating

With the GitHub import, each push to `main` deploys again. To avoid deploying unreviewed changes, protect that branch (NFR-11).

## Change the token

Do this if the token was exposed or sent to a wrong address.

```
rm ~/.ai-tasks/relay-token
.venv/bin/python relay.py init --url https://<your address>
pbcopy < ~/.ai-tasks/relay-token
```

Replace `RELAY_MAC_TOKEN` in Vercel, then **Redeploy**. Paired devices keep working; remove them with `revoke` if needed.

## Troubleshooting

| You see | Cause and fix |
|---|---|
| `401` from `devices` or `push` | `RELAY_MAC_TOKEN` differs from `~/.ai-tasks/relay-token`, is not set for Production, or you did not redeploy |
| `500` | The store is not connected, the variable names differ (custom prefix), or you did not redeploy. See the project **Logs** |
| A different web page at the address | The address belongs to another project. Stop sending and change the token |
| `invalid_or_expired_code` | The code was used or is older than 10 minutes. Make a new one |
| `too_many_attempts` | 5 wrong codes from one network. Wait 10 minutes |
| "No status received from the Mac yet" | `push` has not run successfully |
| An order stays "waiting for your Mac" | The dashboard is not running, or the project folder is outside the dashboard's agent folder |
| No order form on the phone | No project has a local folder, or `push` still runs an older version |
| "Out of date" | `push` stopped, the Mac is asleep, or GitHub could not be read |

## Deploy with the CLI instead

Without the GitHub import, run in this folder: `npx vercel link`, add the store as in step 3, `npx vercel env add RELAY_MAC_TOKEN production < ~/.ai-tasks/relay-token`, then `npx vercel deploy --prod`. Do not use this together with Root Directory `relay`.

## Local test

```
npm test
RELAY_MAC_TOKEN=$(cat ~/.ai-tasks/relay-token) npm run dev     # in-memory store on http://127.0.0.1:8780
```

## Not built

Starting or approving work from a device: signed start and approval commands (FR-52 to FR-54) and push notifications (FR-58).
