# Relay (Vercel)

A mailbox and a phone screen (SRS "Remote Access"). The Mac pushes a small status snapshot out; the phone reads it. No port on the Mac is opened. **Read-only: it accepts no commands.**

What leaves the Mac: project ID and name, task ID, stage, list, progress, short title, one-line approval summary, update time. Titles of private-repository issues and PRs are included.

## Deploy

1. On the Mac: `cd ../server && .venv/bin/python relay.py init --url https://<project>.vercel.app`
2. In this folder: `npx vercel link`
3. In the Vercel dashboard, add an Upstash Redis store to the project (it sets the URL and token variables).
4. `npx vercel env add RELAY_MAC_TOKEN production < ~/.ai-tasks/relay-token`
5. `npx vercel deploy --prod`
6. On the Mac: `.venv/bin/python relay.py push` (keep it running), then `.venv/bin/python relay.py pair --name phone`
7. Open the URL on the phone and enter the code.

Before relying on it (NFR-10, NFR-11): protect the Vercel account with a passkey and two-step verification, and connect the project to a protected branch (Root Directory `relay`) instead of deploying from a local folder.

## Local test

```
npm test
RELAY_MAC_TOKEN=$(cat ~/.ai-tasks/relay-token) npm run dev     # in-memory store on http://127.0.0.1:8780
```

## Not built

Signed start and approval commands (FR-52 to FR-54) and push notifications (FR-58).
