import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { makeRelay } from '../lib/relay.js';
import { memoryStore } from '../lib/store.js';

const MAC = 'm'.repeat(40);
const FEED = 'f'.repeat(40);
const sha = (s) => createHash('sha256').update(s).digest('hex');
const req = (method, token, body, path = '/api/x') =>
  new Request(`http://relay.test${path}`, {
    method, headers: token ? { authorization: `Bearer ${token}` } : {}, body: body && JSON.stringify(body),
  });

async function setup() {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC, RELAY_FEED_TOKEN: FEED });
  await relay.pair(req('POST', MAC, { name: 'phone', code_hash: sha('ABCD2345') }));
  const device = await (await relay.register(req('POST', null, { code: 'ABCD2345' }))).json();
  const status = async () => (await relay.getStatus(req('GET', device.token))).json();
  const allow = (feed) => relay.devices(req('PATCH', MAC, { feed }, `/api/devices?id=${device.device_id}`));
  return { relay, device, status, allow };
}

test('the feed is shown only to devices the Mac switched on', async () => {
  const { relay, device, status, allow } = await setup();
  const feed = { updated_at: 9, events: [{ title: 'Standup', start: '2099-01-04', notes: 'secret' }], todos: [] };
  assert.equal((await relay.putFeed(req('PUT', FEED, feed))).status, 200);
  assert.equal('feed' in (await status()), false);
  assert.equal((await relay.devices(req('PATCH', device.token, { feed: true }))).status, 401);
  assert.equal((await relay.devices(req('PATCH', FEED, { feed: true }))).status, 401);
  await allow(true);
  const seen = (await status()).feed;
  assert.equal(seen.events[0].title, 'Standup');
  assert.equal('notes' in seen.events[0], false);
  await allow(false);
  assert.equal('feed' in (await status()), false);
});

test('each secret does only its own job', async () => {
  const { relay } = await setup();
  assert.equal((await relay.putFeed(req('PUT', MAC, {}))).status, 401);
  assert.equal((await relay.putStatus(req('PUT', FEED, {}))).status, 401);
  assert.equal((await relay.devices(req('GET', FEED))).status, 401);
  const unset = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  assert.equal((await unset.putFeed(req('PUT', '', {}))).status, 401);
});

test('ended events are deleted from the relay', async (t) => {
  const { relay, status, allow } = await setup();
  await allow(true);
  const now = Date.now();
  const at = (ms) => new Date(now + ms).toISOString();
  const event = (title, ms) => ({ title, start: at(ms - 3600_000), end: at(ms) });
  await relay.putFeed(req('PUT', FEED, { events: [event('over', -1000), event('soon', 60_000), event('later', 7200_000)], todos: [] }));
  const titles = async () => (await status()).feed.events.map((e) => e.title);
  assert.deepEqual(await titles(), ['soon', 'later']);
  t.mock.timers.enable({ apis: ['Date'], now: now + 120_000 });
  assert.deepEqual(await titles(), ['later']);
  t.mock.timers.setTime(now);                                  // removed from storage, not only hidden
  assert.deepEqual(await titles(), ['later']);
});

test('overdue to-dos and mail from before today are deleted', async () => {
  const { relay, device, status } = await setup();
  await relay.devices(req('PATCH', MAC, { feed: true, mail: true }, `/api/devices?id=${device.device_id}`));
  const now = Math.floor(Date.now() / 1000);
  await relay.putFeed(req('PUT', FEED, {
    todos: [{ title: 'overdue', due: '2000-01-01' }, { title: 'today', due: '2099-01-01', until: now + 3600 }, { title: 'no date', due: '' }],
    mail: [{ title: 'yesterday', at: now - 86400, until: now - 1 }, { title: 'today', at: now, until: now + 3600 }],
  }));
  const { feed } = await status();
  assert.deepEqual(feed.todos.map((t) => t.title), ['today', 'no date']);
  assert.deepEqual(feed.mail.map((m) => m.title), ['today']);
});

test('the Google script sends what the relay expects', async () => {
  const { relay, device, status, allow } = await setup();
  await allow(true);
  let sent;
  const context = {
    console: { log: () => {}, warn: () => {} },
    Calendar: {
      CalendarList: { list: () => ({ items: [
        { id: 'mine', summary: 'Mine', selected: true, accessRole: 'owner' },
        { id: 'shared', summary: 'Shared with me', selected: true, accessRole: 'writer' },
      ] }) },
      Events: { list: (id) => ({ items: id === 'shared' ? [{ summary: 'Not mine', start: { dateTime: '2099-01-04T09:00:00+09:00' }, end: { dateTime: '2099-01-04T09:30:00+09:00' } }] : [
        { summary: 'Standup', start: { dateTime: '2099-01-04T10:00:00+09:00' }, end: { dateTime: '2099-01-04T10:15:00+09:00' } },
        { summary: 'Doctor', visibility: 'private', start: { date: '2099-01-05' }, end: { date: '2099-01-06' } },
      ] }) },
    },
    Gmail: { Users: { Messages: {
      list: () => ({ messages: [{ id: 'new' }, { id: 'code' }, { id: 'old' }] }),
      get: (me, id) => ({
        internalDate: String(id === 'old' ? Date.now() - 48 * 3600_000 : Date.now()),
        payload: { headers: [
          { name: 'From', value: '"Kim" <kim@example.com>' },
          { name: 'Subject', value: id === 'code' ? 'Your verification code is 123456' : 'Lunch?' },
        ] },
      }),
    } } },
    Tasks: {
      Tasklists: { list: () => ({ items: [{ id: 'l1' }] }) },
      Tasks: { list: () => ({ items: [{ title: 'Someday' }, { title: 'Pay tax', due: '2099-01-10T00:00:00.000Z' }, { title: 'Overdue', due: '2000-01-01T00:00:00.000Z' }] }) },
    },
    PropertiesService: { getScriptProperties: () => ({ getProperties: () => ({ RELAY_URL: 'https://r.example/', FEED_TOKEN: FEED }), getProperty: () => null }) },
    UrlFetchApp: { fetch: (url, options) => { sent = { url, options }; return { getResponseCode: () => 200 }; } },
  };
  vm.runInNewContext(`${readFileSync(new URL('../../integrations/google/Code.gs', import.meta.url), 'utf8')}\nsend();`, context);
  assert.equal(sent.url, 'https://r.example/api/feed');
  assert.equal(sent.options.followRedirects, false);
  const put = await relay.putFeed(new Request('http://relay.test/api/feed', {
    method: 'PUT', headers: sent.options.headers, body: sent.options.payload,
  }));
  assert.equal(put.status, 200);
  const { feed } = await status();
  assert.deepEqual(feed.events.map((e) => [e.title, e.all_day]), [['Standup', false], ['Busy', true]]);
  assert.deepEqual(feed.todos.map((t) => [t.title, t.due]), [['Pay tax', '2099-01-10'], ['Someday', '']]);
  assert.equal(sent.options.payload.includes('Not mine'), false);   // a calendar shared with the owner is not read
  assert.equal(typeof feed.tz, 'number');                       // the owner's UTC offset travels along
  assert.equal('mail' in feed, false);                          // calendar was allowed, mail was not
  await relay.devices(req('PATCH', MAC, { mail: true }, `/api/devices?id=${device.device_id}`));
  const { mail } = (await status()).feed;
  assert.deepEqual(mail.map((m) => [m.from, m.title]), [['Kim', 'Lunch?'], ['Kim', '(hidden: looks like a code or password mail)']]);
  assert.equal(sent.options.payload.includes('123456'), false);
  assert.equal(sent.options.payload.includes('kim@example.com'), false);
});

test('the Google script says which setting is wrong without showing a value', () => {
  const check = (all) => {
    const context = { console, all };
    try {
      vm.runInNewContext(`${readFileSync(new URL('../../integrations/google/Code.gs', import.meta.url), 'utf8')}\nsettings_(all);`, context);
    } catch (e) { return e.message; }
    return '';
  };
  assert.match(check({}), /RELAY_URL is missing; FEED_TOKEN is missing.*none/);
  const swapped = check({ [FEED]: 'https://r.example', 'RELAY_URL ': 'x' });
  assert.match(swapped, /a name of 40 characters.*"RELAY_URL "/);
  assert.equal(swapped.includes(FEED), false);
  assert.match(check({ RELAY_URL: 'r.example', FEED_TOKEN: 'short' }), /https.*only 5 characters/);
  assert.equal(check({ RELAY_URL: 'https://r.example', FEED_TOKEN: FEED }), '');
});

test('the time zone offset is kept so a device can tell today from tomorrow', async () => {
  const { relay, status, allow } = await setup();
  await allow(true);
  await relay.putFeed(req('PUT', FEED, { updated_at: 1, tz: 540, events: [], todos: [] }));
  assert.equal((await status()).feed.tz, 540);
  await relay.putFeed(req('PUT', FEED, { updated_at: 2, tz: 99999, events: [], todos: [] }));     // nonsense is dropped
  assert.equal('tz' in (await status()).feed, false);
  await relay.putFeed(req('PUT', FEED, { updated_at: 3, tz: 'x', events: [], todos: [] }));
  assert.equal('tz' in (await status()).feed, false);
});

function script(kept, rows, counter = { reads: 0 }) {
  const context = {
    console, store: { getProperty: (k) => kept[k] ?? null, setProperty: (k, v) => { kept[k] = v; } },
    Sheets: { Spreadsheets: { Values: { get: () => { counter.reads += 1; return { values: rows }; } } } },
  };
  vm.createContext(context);
  vm.runInContext(readFileSync(new URL('../../integrations/google/Code.gs', import.meta.url), 'utf8'), context);
  return (when) => JSON.parse(vm.runInContext(`JSON.stringify(sentences_(store, new Date(${when.getTime()})))`, context));
}

test('a set of 30 lasts 300 showing minutes and nothing repeats until a category is used up', () => {
  const rows = [...Array(150)].map((_, i) => [i < 50 ? 'question' : 'daily', `sentence ${i}`]);
  for (let i = 0; i < 40; i++) rows.push(['work', `work ${i}`]);               // far fewer than daily
  const counter = { reads: 0 };
  const pick = script({ SHEET_ID: 'sheet' }, rows, counter);
  const day = (d, h, m = 0) => new Date(2099, 0, d, h, m);
  const first = pick(day(5, 8));
  assert.equal(first.length, 30);
  assert.deepEqual(first.flatMap((s, i) => (s.q ? [i] : [])), [2, 5, 8, 11, 14, 17, 20, 23, 26, 29]);
  assert.equal(first.filter((s) => s.text.startsWith('work')).length, 10);     // a third, as questions and daily
  const seen = first.map((s) => s.text);
  let sets = 1;
  for (let d = 5; d < 8; d++) {
    for (let minutes = 8 * 60; minutes < 24 * 60; minutes += 10) {
      const list = pick(day(d, 0, minutes));
      if (list[0].text !== seen[seen.length - 30]) { seen.push(...list.map((s) => s.text)); sets += 1; }
    }
  }
  assert.equal(counter.reads, sets);
  assert.ok(sets >= 7 && sets <= 9, `${sets} sets in three days of 13 showing hours`);   // 2.6 a day
  const count = (start) => seen.filter((t) => t.startsWith(start));
  assert.equal(new Set(count('work').slice(0, 40)).size, 40);                  // every one before any repeat
  assert.equal(new Set(seen.filter((t) => Number(t.split(' ')[1]) < 50 && t.startsWith('sentence')).slice(0, 50)).size, 50);
});

test('one sentence every 10 minutes between 8:00 and 21:00, none at night, without calendar permission', async (t) => {
  const { relay, status } = await setup();
  const list = [...Array(30)].map((_, i) => ({ text: `s${i}`, q: i === 1 }));
  const local = (h, m) => Date.UTC(2099, 0, 5, h - 9, m);
  t.mock.timers.enable({ apis: ['Date'], now: local(8, 0) });            // the feed expires after a day
  await relay.putFeed(req('PUT', FEED, { tz: 540, sentence_hours: [8, 21], sentences: list }));
  const at = async (h, m) => { t.mock.timers.setTime(local(h, m)); return (await status()).sentence; };
  const first = await at(8, 0);
  assert.equal((await status()).sentence.text, first.text);
  assert.equal('feed' in (await status()), false);
  assert.notEqual((await at(8, 10)).text, first.text);
  assert.ok(await at(20, 59));
  for (const [h, m] of [[21, 0], [23, 30], [7, 59]]) assert.equal(await at(h, m), undefined, `${h}:${m}`);
});

test('an allowed device completes a listed to-do through the Google script', async () => {
  const { relay, device, status } = await setup();
  const allow = (what) => relay.devices(req('PATCH', MAC, what, `/api/devices?id=${device.device_id}`));
  const ask = (id, token = device.token) => relay.done(req('POST', token, { id }));
  const open = new Map([['t1', 'Pay tax'], ['t2', 'Call']]);
  const patched = [];
  const context = {
    console: { log: () => {}, warn: () => {} },
    Calendar: { CalendarList: { list: () => ({ items: [] }) } },
    Tasks: {
      Tasklists: { list: () => ({ items: [{ id: 'l1' }] }) },
      Tasks: {
        list: () => ({ items: [...open].map(([id, title]) => ({ id, title })) }),
        patch: (change, list, task) => { patched.push([change.status, list, task]); open.delete(task); },
      },
    },
    PropertiesService: { getScriptProperties: () => ({ getProperties: () => ({ RELAY_URL: 'https://r.example', FEED_TOKEN: FEED }), getProperty: () => null }) },
    requests: [],
    UrlFetchApp: {},
  };
  // UrlFetchApp is synchronous in Apps Script: replay the script's calls against the relay between two runs.
  let waiting = [];
  context.UrlFetchApp.fetch = (url, options) => {
    context.requests.push({ url, options });
    return { getResponseCode: () => 200, getContentText: () => JSON.stringify({ ids: waiting }) };
  };
  vm.createContext(context);
  vm.runInContext(readFileSync(new URL('../../integrations/google/Code.gs', import.meta.url), 'utf8'), context);
  const run = async () => {
    waiting = (await (await relay.done(req('GET', FEED))).json()).ids;
    context.requests.length = 0;
    vm.runInContext('send()', context);
    for (const { url, options } of context.requests) {
      const request = new Request(url, { method: options.method.toUpperCase(), headers: options.headers, body: options.payload });
      const handler = url.includes('/api/done') ? relay.done : relay.putFeed;
      assert.equal((await handler(request)).status, 200);
    }
  };
  await run();

  await allow({ feed: true });
  assert.equal((await status()).feed.can_complete, false);
  assert.equal((await ask('l1:t1')).status, 403);
  await allow({ done: true });
  assert.equal((await status()).feed.can_complete, true);
  assert.equal((await ask('l1:nothing')).status, 404);                 // only what is listed
  assert.equal((await ask('l1:t1', FEED)).status, 401);
  assert.equal((await relay.done(req('GET', device.token))).status, 401);
  assert.equal((await ask('l1:t1')).status, 202);
  assert.deepEqual((await status()).feed.todos.map((t) => [t.title, t.done === true]), [['Pay tax', true], ['Call', false]]);

  await run();
  assert.deepEqual(patched, [['completed', 'l1', 't1']]);
  assert.deepEqual((await status()).feed.todos.map((t) => t.title), ['Call']);
  assert.deepEqual((await (await relay.done(req('GET', FEED))).json()).ids, []);

  await ask('l1:t2');
  await relay.devices(req('DELETE', MAC, null, `/api/devices?id=${device.device_id}`));
  assert.deepEqual((await (await relay.done(req('GET', FEED))).json()).ids, []);   // a removed device's request goes too
});

test('the Google script avoids syntax the Apps Script editor rejects', () => {
  const code = readFileSync(new URL('../../integrations/google/Code.gs', import.meta.url), 'utf8');
  assert.doesNotMatch(code, /\|\|=|&&=|\?\?=|\d_\d/);
});
