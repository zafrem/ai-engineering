// Sends your calendar, to-do and unread mail titles to your own relay. What is past is not sent. Runs in your Google account (Apps Script).
// The only thing it changes: a to-do is marked completed when you press Done on a device you allowed.
// Script properties: RELAY_URL (https://<your address>), FEED_TOKEN and, for sentences, SHEET_ID.
const DAYS = 1;          // today and this many days after it: 1 = today and tomorrow
const MAX = 30;
const MAX_MAIL = 15;     // unread mail received today
const SKIP_CALENDARS = null;   // e.g. /old|archive/i to leave some of your own calendars out. Default: every calendar you own that is ticked
const SENTENCES = 30;          // how many are sent at a time
const SENTENCE_HOURS = [8, 21];  // shown from 8:00 until 21:00, one every 10 minutes
const QUESTION_EVERY = 3;      // every third one is a question to answer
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

// Which 10-minute slot of showing time this is, counted across days. Nights are not counted,
// so a set of SENTENCES lasts SENTENCES * 10 minutes of showing time. The relay counts the same way.
function slot_(now) {
  const [from, until] = SENTENCE_HOURS;
  const day = Math.floor((seconds(now) - now.getTimezoneOffset() * 60) / 86400);
  const minute = now.getHours() * 60 + now.getMinutes() - from * 60;
  return day * (until - from) * 6 + Math.floor(Math.min(Math.max(minute, 0), (until - from) * 60) / 10);
}

// A fixed but random-looking order that changes with every round.
function hash_(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

// The next sentences, the same share of each category. No sentence comes again until its category
// has been gone through. `cursor` remembers {category: [round, position]}.
function next_(rows, counts, cursor) {
  const groups = {};
  for (const r of rows) {
    const name = (r[0] || '').trim().toLowerCase();
    if (!groups[name]) groups[name] = [];
    groups[name].push(r[1].trim());
  }
  const pick = (names, count) => {
    const left = Object.fromEntries(names.map((n) => [n, groups[n].length]));     // no repeat inside a set
    const out = [];
    while (out.length < count && names.some((n) => left[n])) {
      for (const name of names) {
        if (!left[name] || out.length >= count) continue;
        let [round, position] = cursor[name] || [0, 0];
        if (position >= groups[name].length) { round += 1; position = 0; }
        const order = [...groups[name]].sort((a, b) => hash_(round + a) - hash_(round + b));
        out.push({ text: order[position].slice(0, 150), q: name === 'question' });
        cursor[name] = [round, position + 1];
        left[name] -= 1;
      }
    }
    return out;
  };
  const questions = groups.question ? pick(['question'], counts.questions) : [];
  const others = pick(Object.keys(groups).filter((n) => n !== 'question').sort(), counts.all - questions.length);
  const list = [];
  while (others.length || questions.length) {
    const ask = questions.length && (list.length % QUESTION_EVERY === QUESTION_EVERY - 1 || !others.length);
    list.push((ask ? questions : others).shift());
  }
  return list;
}

// A set from your spreadsheet (column A: category, column B: sentence), replaced after it has been shown.
// Rows with the category "question" are mixed in as every QUESTION_EVERY-th item.
function sentences_(store, now) {
  const id = (store.getProperty('SHEET_ID') || '').trim();
  if (!id || typeof Sheets === 'undefined') return [];
  const period = Math.floor(slot_(now) / SENTENCES);
  const kept = JSON.parse(store.getProperty('PICKED') || 'null');
  if (kept && kept.id === id && kept.period === period) return kept.list;
  try {
    const rows = (Sheets.Spreadsheets.Values.get(id, 'A2:B').values || []).filter((r) => (r[1] || '').trim());
    const cursor = JSON.parse(store.getProperty('CURSOR') || '{}');
    const list = next_(rows, { all: SENTENCES, questions: Math.floor(SENTENCES / QUESTION_EVERY) }, cursor);
    store.setProperty('PICKED', JSON.stringify({ id, period, list }));
    store.setProperty('CURSOR', JSON.stringify(cursor));
    return list;
  } catch (error) {                          // the calendar must still be sent
    console.warn('The sentence sheet could not be read: ' + error.message);
    return kept ? kept.list : [];
  }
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
      if (t.title && (!due || until > seconds(now))) todos.push({ id: `${list.id}:${t.id}`, title: t.title, due, until });   // not overdue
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

// Completes the to-dos that devices asked for. A failure is retried next time and never stops the sending.
function complete_(url, token) {
  const options = { headers: { Authorization: 'Bearer ' + token }, followRedirects: false, muteHttpExceptions: true };
  try {
    const response = UrlFetchApp.fetch(url + '/api/done', { ...options, method: 'get' });
    if (response.getResponseCode() !== 200) return;
    for (const id of JSON.parse(response.getContentText()).ids || []) {
      const [list, task] = id.split(':');
      try {
        Tasks.Tasks.patch({ status: 'completed' }, list, task);
        UrlFetchApp.fetch(url + '/api/done?id=' + encodeURIComponent(id), { ...options, method: 'delete' });
      } catch (error) {
        console.warn('A to-do could not be completed: ' + error.message);
      }
    }
  } catch (error) {
    console.warn('Completed to-dos could not be read: ' + error.message);
  }
}

function send() {
  const { url, token } = settings_(PropertiesService.getScriptProperties().getProperties());
  complete_(url, token);                     // first, so the list sent below is already current
  const feed = collect_();
  Object.assign(feed, { sentences: sentences_(PropertiesService.getScriptProperties(), new Date()), sentence_hours: SENTENCE_HOURS });
  const response = UrlFetchApp.fetch(url + '/api/feed', {
    method: 'put', contentType: 'application/json', payload: JSON.stringify(feed),
    headers: { Authorization: 'Bearer ' + token }, followRedirects: false, muteHttpExceptions: true,
  });
  const code = response.getResponseCode();
  if (code !== 200) throw new Error('The relay answered ' + code);
  console.log(`Sent ${feed.events.length} events and ${feed.todos.length} to-dos and ${feed.mail.length} mails and ${feed.sentences.length} sentences to ${url}`);
}

// After editing the sheet: pick a new set now instead of waiting.
function newSentences() {
  PropertiesService.getScriptProperties().deleteProperty('PICKED');
  send();
}

// Run once: sends now and then every 10 minutes. Running it again does not add a second timer.
function install() {
  send();
  for (const trigger of ScriptApp.getProjectTriggers()) {
    if (trigger.getHandlerFunction() === 'send') ScriptApp.deleteTrigger(trigger);
  }
  ScriptApp.newTrigger('send').timeBased().everyMinutes(10).create();
}
