// Sends your calendar and to-do titles to your own relay. Runs in your Google account (Apps Script).
// Script properties: RELAY_URL (https://<your address>) and FEED_TOKEN.
const DAYS = 7;          // today and the next days
const MAX = 30;

// The trailing underscore keeps this out of the editor's Run list: it only reads, it sends nothing.
function collect_() {
  const now = new Date();
  const from = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const to = new Date(from.getTime() + (DAYS + 1) * 24 * 3600 * 1000);
  const found = Calendar.Events.list('primary', {
    timeMin: now.toISOString(), timeMax: to.toISOString(), singleEvents: true, orderBy: 'startTime', maxResults: MAX,
  }).items || [];
  const events = found.filter((e) => e.status !== 'cancelled').map((e) => ({
    title: e.visibility === 'private' || e.visibility === 'confidential' ? 'Busy' : e.summary || '(no title)',
    start: e.start.dateTime || e.start.date,
    end: e.end.dateTime || e.end.date,
    all_day: !e.start.dateTime,
    until: Math.floor(new Date(e.end.dateTime || `${e.end.date}T00:00:00`).getTime() / 1000),
  }));

  const todos = [];
  for (const list of Tasks.Tasklists.list({ maxResults: 20 }).items || []) {
    for (const t of Tasks.Tasks.list(list.id, { showCompleted: false, maxResults: 100 }).items || []) {
      if (t.title) todos.push({ title: t.title, due: t.due ? t.due.slice(0, 10) : '' });
    }
  }
  todos.sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));       // dated ones first
  return { updated_at: Math.floor(now.getTime() / 1000), events, todos: todos.slice(0, MAX) };
}

function send() {
  const properties = PropertiesService.getScriptProperties();
  const url = (properties.getProperty('RELAY_URL') || '').replace(/\/+$/, '');
  const token = properties.getProperty('FEED_TOKEN');
  if (!/^https:\/\//.test(url) || !token) throw new Error('Set RELAY_URL (https) and FEED_TOKEN in Script properties.');
  const feed = collect_();
  const response = UrlFetchApp.fetch(url + '/api/feed', {
    method: 'put', contentType: 'application/json', payload: JSON.stringify(feed),
    headers: { Authorization: 'Bearer ' + token }, followRedirects: false, muteHttpExceptions: true,
  });
  const code = response.getResponseCode();
  if (code !== 200) throw new Error('The relay answered ' + code);
  console.log(`Sent ${feed.events.length} events and ${feed.todos.length} to-dos to ${url}`);
}

// Run once: sends now and then every 10 minutes. Running it again does not add a second timer.
function install() {
  send();
  for (const trigger of ScriptApp.getProjectTriggers()) {
    if (trigger.getHandlerFunction() === 'send') ScriptApp.deleteTrigger(trigger);
  }
  ScriptApp.newTrigger('send').timeBased().everyMinutes(10).create();
}
