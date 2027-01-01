// Sends your calendar, to-do and unread mail titles to your own relay. What is past is not sent. Runs in your Google account (Apps Script).
// Script properties: RELAY_URL (https://<your address>) and FEED_TOKEN.
const DAYS = 1;          // today and this many days after it: 1 = today and tomorrow
const MAX = 30;
const MAX_MAIL = 15;     // unread mail received today
const SKIP_CALENDARS = null;   // e.g. /old|archive/i to leave some of your own calendars out. Default: every calendar you own that is ticked
const SECRET = /인증|verification|verify|one.?time|\bOTP\b|\bcode\b|password|비밀번호/i;

const seconds = (date) => Math.floor(date.getTime() / 1000);
const dayAfter = (date) => seconds(new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1));

// Sender, subject and time only: the gmail.metadata permission cannot read a message body.
// Codes and passwords often sit in the subject, so such subjects are hidden.
function mail_(today) {
  if (typeof Gmail === 'undefined') return [];               // Gmail is not enabled in appsscript.json
  const out = [];
  const ids = Gmail.Users.Messages.list('me', { labelIds: ['INBOX', 'UNREAD'], maxResults: MAX_MAIL }).messages || [];
  for (const { id } of ids) {
    const m = Gmail.Users.Messages.get('me', id, { format: 'metadata', metadataHeaders: ['From', 'Subject'] });
    const at = Number(m.internalDate);
    if (at < today.getTime()) continue;
    const header = (name) => (m.payload.headers.find((h) => h.name.toLowerCase() === name) || {}).value || '';
    const subject = header('subject') || '(no subject)';
    out.push({
      from: header('from').replace(/\s*<.*>$/, '').replace(/^"|"$/g, ''),
      title: SECRET.test(subject) ? '(hidden: looks like a code or password mail)' : subject,
      at: Math.floor(at / 1000), until: dayAfter(today),
    });
  }
  return out;
}

// Events of every calendar you own that is ticked in Google Calendar (not only the first one), soonest first.
// Calendars shared with you, and holiday or birthday calendars, are not yours (accessRole is not 'owner') and are left out.
// One calendar that cannot be read is skipped, the others are still sent. Declined events are left out.
function events_(now, to) {
  const calendars = (Calendar.CalendarList.list({ minAccessRole: 'owner', maxResults: 100 }).items || [])
    .filter((c) => c.selected === true && c.accessRole === 'owner' && !(SKIP_CALENDARS && SKIP_CALENDARS.test(c.summaryOverride || c.summary || '')));
  const start = (e) => new Date(e.start.dateTime || `${e.start.date}T00:00:00`).getTime();
  const all = [];
  for (const calendar of calendars) {
    let items = [];
    try {
      items = Calendar.Events.list(calendar.id, {
        timeMin: now.toISOString(), timeMax: to.toISOString(), singleEvents: true, orderBy: 'startTime', maxResults: MAX,
      }).items || [];
    } catch (error) {
      console.warn('A calendar could not be read and was skipped: ' + error.message);
      continue;
    }
    for (const e of items) {
      const me = (e.attendees || []).find((a) => a.self);
      if (e.status === 'cancelled' || (me && me.responseStatus === 'declined')) continue;
      all.push(e);
    }
  }
  return all.sort((a, b) => start(a) - start(b)).slice(0, MAX).map((e) => ({
    title: e.visibility === 'private' || e.visibility === 'confidential' ? 'Busy' : e.summary || '(no title)',
    start: e.start.dateTime || e.start.date,
    end: e.end.dateTime || e.end.date,
    all_day: !e.start.dateTime,
    until: Math.floor(new Date(e.end.dateTime || `${e.end.date}T00:00:00`).getTime() / 1000),
  }));
}

// The trailing underscore keeps this out of the editor's Run list: it only reads, it sends nothing.
function collect_() {
  const now = new Date();
  const from = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const to = new Date(from.getTime() + (DAYS + 1) * 24 * 3600 * 1000);
  const events = events_(now, to);

  const todos = [];
  for (const list of Tasks.Tasklists.list({ maxResults: 20 }).items || []) {
    for (const t of Tasks.Tasks.list(list.id, { showCompleted: false, maxResults: 100 }).items || []) {
      const due = t.due ? t.due.slice(0, 10) : '';
      const [y, m, d] = due.split('-').map(Number);
      const until = due ? dayAfter(new Date(y, m - 1, d)) : 0;
      if (t.title && (!due || until > seconds(now))) todos.push({ title: t.title, due, until });   // not overdue
    }
  }
  todos.sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));       // dated ones first
  return { updated_at: Math.floor(now.getTime() / 1000), tz: -now.getTimezoneOffset(), events, todos: todos.slice(0, MAX), mail: mail_(from) };
}

// Says what is wrong with the two settings without writing a value into the log.
function settings_(all) {
  const url = (all.RELAY_URL || '').trim().replace(/\/+$/, '');
  const token = (all.FEED_TOKEN || '').trim();
  const problems = [];
  if (!all.RELAY_URL) problems.push('RELAY_URL is missing');
  else if (!/^https:\/\//.test(url)) problems.push('RELAY_URL does not start with https://');
  if (!all.FEED_TOKEN) problems.push('FEED_TOKEN is missing');
  else if (token.length < 32) problems.push(`FEED_TOKEN is only ${token.length} characters, the key has 43`);
  if (!problems.length) return { url, token };
  const names = Object.keys(all).map((n) => (n.length < 24 ? JSON.stringify(n) : `(a name of ${n.length} characters)`));
  throw new Error(`${problems.join('; ')}. Script properties found: ${names.join(', ') || 'none'}`);
}

function send() {
  const { url, token } = settings_(PropertiesService.getScriptProperties().getProperties());
  const feed = collect_();
  const response = UrlFetchApp.fetch(url + '/api/feed', {
    method: 'put', contentType: 'application/json', payload: JSON.stringify(feed),
    headers: { Authorization: 'Bearer ' + token }, followRedirects: false, muteHttpExceptions: true,
  });
  const code = response.getResponseCode();
  if (code !== 200) throw new Error('The relay answered ' + code);
  console.log(`Sent ${feed.events.length} events and ${feed.todos.length} to-dos and ${feed.mail.length} mails to ${url}`);
}

// Run once: sends now and then every 10 minutes. Running it again does not add a second timer.
function install() {
  send();
  for (const trigger of ScriptApp.getProjectTriggers()) {
    if (trigger.getHandlerFunction() === 'send') ScriptApp.deleteTrigger(trigger);
  }
  ScriptApp.newTrigger('send').timeBased().everyMinutes(10).create();
}
