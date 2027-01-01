# Calendar and to-do on your devices

A small Google Apps Script in **your own account** sends event and task titles to your relay every 10 minutes.
Devices never sign in to Google. No Mac needs to be on. Mail is not included.

**What is stored on the relay:** event titles and times (today and the next 7 days) and open task titles and due dates, at most 30 of each, for up to 24 hours. The relay deletes an event once it has ended. No descriptions, guests or places. Events marked private show as "Busy". A work account may not allow sending data outside; use a personal one.

## Set up

1. On the Mac: `cd server && .venv/bin/python relay.py feed-key`, then `pbcopy < ~/.ai-tasks/feed-token`.
2. Vercel: add the environment variable `RELAY_FEED_TOKEN` with that value (Production), then **Redeploy**.
3. [script.google.com](https://script.google.com) → **New project**.
   - **Project Settings** → turn on "Show appsscript.json manifest file in editor".
   - Replace `Code.gs` and `appsscript.json` with the two files in this folder. Set your `timeZone`.
   - **Project Settings → Script properties:** `RELAY_URL` = your relay address, `FEED_TOKEN` = the value from step 1.
4. In the editor choose the function `install` and press **Run**. Google asks you to allow read access to calendar and tasks, and to call your relay. The script is yours, so Google shows an "unverified app" notice.
5. In the dashboard, open **Devices** and tick **Calendar & to-do** for each device that may see them (off by default). Or: `relay.py feed <device_id> on`.

## Stop

Delete the trigger (**Triggers** in the script editor) or the whole script. The relay forgets the data within 24 hours. To cut the script off at once, change `RELAY_FEED_TOKEN` and redeploy.

## Change how much is sent

`DAYS` and `MAX` at the top of `Code.gs`.
