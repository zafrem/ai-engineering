# Calendar, to-do and mail on your devices

A small Google Apps Script in **your own account** sends event, task and unread mail titles to your relay every 10 minutes.
Devices never sign in to Google. No Mac needs to be on.
The script changes one thing only: it marks a task completed when you press **Done** on a device you allowed.

**What is stored on the relay**, for up to 24 hours:

| Item | Sent | Deleted when |
|---|---|---|
| Events of every calendar you own that is ticked in Google Calendar (today and tomorrow, at most 30 in all, soonest first) | title, start, end | it has ended |
| Open tasks (at most 30) | title, due date | its due date is before today. Tasks without a date stay |
| Unread inbox mail received today (at most 15) | sender's name, subject, time | the day is over |

No mail bodies or addresses, no event descriptions, guests or places. Events marked private show as "Busy". A subject that looks like a code or password mail is hidden, but this check is not complete: **subjects can hold private information**. Google's permission used for mail (`gmail.metadata`) cannot read message bodies. To leave mail out, remove the `Gmail` service and the `gmail.metadata` scope from `appsscript.json`. A work account may not allow sending data outside; use a personal one.

## Set up

1. On the Mac: `cd server && .venv/bin/python relay.py feed-key`, then `pbcopy < ~/.ai-tasks/feed-token`.
2. Vercel: add the environment variable `RELAY_FEED_TOKEN` with that value (Production), then **Redeploy**.
3. [script.google.com](https://script.google.com) → **New project**.
   - **Project Settings** → turn on "Show appsscript.json manifest file in editor".
   - Replace `Code.gs` and `appsscript.json` with the two files in this folder. Set your `timeZone`.
   - **Project Settings** (gear icon) → **Script Properties** at the bottom → add the two below → **Save script properties**. The names are typed as they are; your address and key go in **Value**, never in the code.

     | Property | Value |
     |---|---|
     | `RELAY_URL` | `https://<your address>` |
     | `FEED_TOKEN` | the key from step 1 (43 characters) |
4. In the editor choose the function `install` and press **Run**. Google asks you to allow read access to calendar and mail headers, **write access to tasks** (used only to mark one completed; the permission itself would also allow editing and deleting), and to call your relay. The script is yours, so Google shows an "unverified app" notice (**Advanced → Go to … (unsafe)**); tick all the permissions. A log line `Sent N events and M to-dos and K mails to …` means it worked. Do not "Deploy" the script: the timer is all it needs.
5. In the dashboard, open **Devices** and tick **Calendar & to-do** and **Mail** for each device that may see them (both off by default). Or: `relay.py feed <device_id> on`, `relay.py mail <device_id> on`.
6. To complete tasks from a device, also tick **Complete to-dos** (off by default; it needs **Calendar & to-do** too). Or: `relay.py done <device_id> on`.

## Completing a to-do

Press **Done** twice on the device. The task shows "completing…" until the script's next run, at most 10 minutes later, then leaves the list. A wrong one can be un-ticked in Google Tasks. A request the script never collects is dropped after 24 hours.

A device of your own, such as an ESP32, reads `feed.todos[].id` from `GET /api/status` and sends `POST /api/done` with `{"id": "..."}` and its device token. `feed.can_complete` says whether it may.

## English sentences (optional)

1. Put a Google Sheet in your Drive with the header row `category`, `sentence`. Use `question` as the category for a question you should answer; any other category is a plain sentence. (A `.xlsx` or CSV file has to be imported or saved as a Google Sheet.)
2. Add the script property `SHEET_ID`: the part of the sheet's address between `/d/` and `/edit`.
3. Run `install` again and allow reading spreadsheets.

One sentence is shown at a time, changing every 10 minutes **from 8:00 to 21:00**, and none at night (`SENTENCE_HOURS` in `Code.gs`). The script takes 30 rows at a time in a random order, every third one a question, and takes the next 30 after 300 minutes of showing time. The other categories get equal shares, and no sentence comes again until its category has been gone through. It is shown on **every paired device**. After editing the sheet, run `newSentences` to see it at once.

## If it does not work

| You see | Fix |
|---|---|
| `RELAY_URL is missing` or `FEED_TOKEN is missing` | Add the property and press **Save script properties**. The message lists the names it found |
| `The relay answered 401` | `FEED_TOKEN` differs from `RELAY_FEED_TOKEN` in Vercel, or you did not redeploy |
| `The relay answered 404` | `RELAY_URL` is not your relay |
| "Google account access is required" | Run again and allow every permission |
| The script succeeds, the device shows nothing | Tick **Calendar & to-do** or **Mail** for that device, then reload the page |

The `%` that a terminal shows after the key is not part of it; `pbcopy` leaves it out.

## Stop

Delete the trigger (**Triggers** in the script editor) or the whole script. The relay forgets the data within 24 hours. To cut the script off at once, change `RELAY_FEED_TOKEN` and redeploy.

## Which calendars

Only calendars **you own** and have ticked in the left list of Google Calendar are read. Calendars that someone shared with you, and the holiday and birthday calendars, are left out, and so are events you declined. To hide one of your own calendars from devices, untick it there, or set `SKIP_CALENDARS` at the top of `Code.gs` (for example `/archive/i`, matched against the calendar's name). A calendar that cannot be read is skipped; the log says so.

## Change how much is sent

`DAYS` (1 = today and tomorrow), `MAX` and `MAX_MAIL` at the top of `Code.gs`.
