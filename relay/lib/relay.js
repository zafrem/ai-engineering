// The relay is a mailbox (SRS "Remote Access"). It stores a status snapshot and device token hashes.
// It runs no task. Devices may leave orders, which the
// Mac only files in its Backlog: nothing is started from here. A device the owner allows may also ask
// for a to-do to be completed; the owner's Google script does that.
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

const MAX_BODY = 200_000;
const SNAPSHOT_TTL = 7 * 24 * 3600;
const CODE_TTL = 600;
const MAX_FAILS = 5;
const ORDER_TTL = 7 * 24 * 3600;
const MAX_ORDERS = 50;
const MAX_ORDER_TEXT = 2000;
const REQUEST_TTL = 600;
const REQUEST_CODE_LEN = 6;
const REQUESTS_PER_IP = 5;          // per 10 minutes
const REQUESTS_TOTAL = 30;          // per 10 minutes, all addresses together
const CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const FEED_TTL = 24 * 3600;           // personal data is not kept longer than this
const MAX_FEED = 30;
const MAX_MAIL = 15;
const MAX_SENTENCES = 30;
const SENTENCE_SECONDS = 600;         // the one shown changes this often
const hours = (h) => Array.isArray(h) && h.length === 2 && h.every(Number.isInteger) && h[0] >= 0 && h[0] < h[1] && h[1] <= 24;
const DONE_TTL = 24 * 3600;            // a request the script never collects is forgotten
const FEED_LISTS = ['events', 'todos', 'mail'];
const LISTS = ['in_progress', 'todo', 'pending_approval'];

const sha = (s) => createHash('sha256').update(s).digest('hex');
const reply = (status, body) =>
  Response.json(body, { status, headers: { 'Cache-Control': 'no-store' } });
const text = (v, n) => (typeof v === 'string' ? v.slice(0, n) : '');
const list = (v, n) => (Array.isArray(v) ? v.slice(0, n) : []);
const bearer = (request) => (request.headers.get('authorization') || '').replace(/^Bearer /, '');

// FR-50: rebuild the snapshot from the allowed fields only, so nothing else can be stored.
export function sanitize(s) {
  return {
    updated_at: Number.isInteger(s?.updated_at) ? s.updated_at : 0,
    projects: list(s?.projects, 100).map((p) => ({
      id: text(p?.id, 40),
      name: text(p?.name, 60),
      local: p?.local === true,       // has a folder on the Mac, so it can take orders
      tasks: list(p?.tasks, 200).filter((t) => LISTS.includes(t?.list)).map((t) => ({
        id: text(t.id, 80), stage: text(t.stage, 20), list: t.list,
        progress: text(t.progress, 40), short: text(t.short, 40),
      })),
    })),
    approvals: list(s?.approvals, 50).map((a) => ({ task: text(a?.task, 80), summary: text(a?.summary, 100) })),
  };
}

// Calendar, to-do and mail summary: titles, senders and times only. Anything else in the request is dropped.
export function sanitizeFeed(f) {
  return {
    updated_at: Number.isInteger(f?.updated_at) ? f.updated_at : 0,
    // The owner's UTC offset in minutes, so a device can tell "today" and "tomorrow" without knowing the time zone.
    ...(Number.isInteger(f?.tz) && Math.abs(f.tz) <= 14 * 60 ? { tz: f.tz } : {}),
    sentences: list(f?.sentences, MAX_SENTENCES).map((s) => ({ text: text(s?.text, 150), q: s?.q === true })).filter((s) => s.text),
    ...(hours(f?.sentence_hours) ? { sentence_hours: f.sentence_hours } : {}),   // shown between these local hours
    events: list(f?.events, MAX_FEED).map((e) => ({
      title: text(e?.title, 80), start: text(e?.start, 30), end: text(e?.end, 30), all_day: e?.all_day === true,
      until: Number.isInteger(e?.until) ? e.until : 0,      // when it ends, seconds
    })),
    todos: list(f?.todos, MAX_FEED).map((t) => ({
      id: text(t?.id, 200), title: text(t?.title, 80), due: text(t?.due, 10), until: Number.isInteger(t?.until) ? t.until : 0,
    })),
    mail: list(f?.mail, MAX_MAIL).map((m) => ({
      from: text(m?.from, 40), title: text(m?.title, 80),
      at: Number.isInteger(m?.at) ? m.at : 0, until: Number.isInteger(m?.until) ? m.until : 0,
    })),
  };
}

// What is past is deleted: ended events, to-dos due before today and mail from before today.
// `until` is when an item is past, in seconds. A date alone has no time zone, so without `until`
// wait until the day has ended everywhere (UTC-12). An unreadable date keeps the item.
const ANYWHERE = 36 * 3600;
const past = {
  events: (e, now) => (e.until || Date.parse(e.end) / 1000 + (e.all_day ? 12 * 3600 : 0)) <= now,
  todos: (t, now) => (t.until || Date.parse(t.due) / 1000 + ANYWHERE) <= now,
  mail: (m, now) => (m.until || m.at + ANYWHERE) <= now,
};
const dropPast = (feed, now = Date.now() / 1000) => ({
  ...feed, ...Object.fromEntries(FEED_LISTS.map((k) => [k, (feed[k] || []).filter((item) => !past[k](item, now))])),
});
const size = (feed) => FEED_LISTS.reduce((n, k) => n + (feed[k]?.length || 0), 0);

// Every device shows the same sentence at the same time, and none outside the showing hours.
// The slot is counted over showing time only, as in the Google script.
function sentenceOf(feed, now = Date.now() / 1000) {
  const n = feed?.sentences?.length;
  if (!n) return null;
  let slot = Math.floor(now / SENTENCE_SECONDS);
  if (feed.sentence_hours && feed.tz !== undefined) {
    const [from, until] = feed.sentence_hours;
    const local = now + feed.tz * 60;
    const minute = Math.floor((local % 86400) / 60);
    if (minute < from * 60 || minute >= until * 60) return null;
    slot = Math.floor(local / 86400) * (until - from) * 6 + Math.floor((minute - from * 60) / 10);
  }
  const s = feed.sentences[slot % n];
  return { text: s.text, question: s.q };
}

async function readJson(request) {
  const raw = await request.text();
  if (raw.length > MAX_BODY) return null;
  try {
    const v = JSON.parse(raw);
    return v && typeof v === 'object' ? v : null;
  } catch {
    return null;
  }
}

export function makeRelay(store, env = process.env) {
  const isMac = (request) => {
    const secret = env.RELAY_MAC_TOKEN || '';
    if (secret.length < 32) return false;          // refuse to run with a weak or missing secret
    return timingSafeEqual(Buffer.from(sha(bearer(request))), Buffer.from(sha(secret)));
  };
  // The feed script has its own secret: it may replace the feed and do nothing else.
  const isFeed = (request) => {
    const secret = env.RELAY_FEED_TOKEN || '';
    if (secret.length < 32) return false;
    return timingSafeEqual(Buffer.from(sha(bearer(request))), Buffer.from(sha(secret)));
  };
  const deviceOf = async (request) => {
    const t = bearer(request);
    if (!t) return null;
    const device = await store('HGET', 'devices', sha(t));
    if (device) await store('HSET', 'seen', sha(t), String(Math.floor(Date.now() / 1000)));
    return device;
  };
  // Pending orders, oldest first. Old ones are removed here: hash fields cannot expire by themselves.
  const pending = async () => {
    const flat = await store('HGETALL', 'orders');
    const limit = Math.floor(Date.now() / 1000) - ORDER_TTL;
    const orders = [];
    for (let i = 0; i < flat.length; i += 2) {
      const order = JSON.parse(flat[i + 1]);
      if (order.created < limit) await store('HDEL', 'orders', order.id);
      else orders.push(order);
    }
    return orders.sort((a, b) => a.created - b.created);
  };

  // To-dos that devices asked to complete and the script has not done yet: {id: {at, device_id}}.
  const wanted = async () => {
    const flat = await store('HGETALL', 'done');
    const limit = Math.floor(Date.now() / 1000) - DONE_TTL;
    const all = {};
    for (let i = 0; i < flat.length; i += 2) {
      const entry = JSON.parse(flat[i + 1]);
      if (entry.at < limit) await store('HDEL', 'done', flat[i]);
      else all[flat[i]] = entry;
    }
    return all;
  };

  return {
    // A device asks (POST), the Google script collects (GET) and reports each one finished (DELETE).
    async done(request) {
      if (request.method === 'GET' || request.method === 'DELETE') {
        if (!isFeed(request)) return reply(401, { error: 'unauthorized' });
        if (request.method === 'GET') return reply(200, { ids: Object.keys(await wanted()) });
        const id = new URL(request.url).searchParams.get('id') || '';
        await store('HDEL', 'done', id);
        return reply(200, { removed: id });
      }
      const device = await deviceOf(request);
      if (!device) return reply(401, { error: 'unauthorized' });
      const allowed = JSON.parse(device);
      if (allowed.feed !== true || allowed.done !== true) return reply(403, { error: 'not_allowed' });
      const body = await readJson(request);
      const id = typeof body?.id === 'string' ? body.id : '';
      const stored = await store('GET', 'feed');
      const known = id && stored && (JSON.parse(stored).todos || []).some((t) => t.id === id);   // only a listed to-do
      if (!known) return reply(404, { error: 'no_such_todo' });
      await store('HSET', 'done', id, JSON.stringify({ at: Math.floor(Date.now() / 1000), device_id: allowed.id }));
      return reply(202, { status: 'waiting' });
    },

    async putStatus(request) {
      if (!isMac(request)) return reply(401, { error: 'unauthorized' });
      const body = await readJson(request);
      if (!body) return reply(400, { error: 'invalid_request' });
      await store('SET', 'status', JSON.stringify(sanitize(body)), 'EX', SNAPSHOT_TTL);
      return reply(200, { ok: true });
    },

    async getStatus(request) {
      const device = await deviceOf(request);
      if (!device) return reply(401, { error: 'unauthorized' });
      const raw = await store('GET', 'status');
      const body = { snapshot: raw ? JSON.parse(raw) : null, server_time: Math.floor(Date.now() / 1000) };
      const stored = await store('GET', 'feed');
      const sentence = sentenceOf(stored ? JSON.parse(stored) : null);     // not personal: every paired device
      if (sentence) body.sentence = sentence;
      const allowed = JSON.parse(device);                       // the rest only as the owner switched on
      if (allowed.feed === true || allowed.mail === true) {
        body.feed = null;
        if (stored) {
          const before = JSON.parse(stored);
          const feed = dropPast(before);
          if (size(feed) < size(before)) await store('SET', 'feed', JSON.stringify(feed), 'KEEPTTL');   // delete them here too
          body.feed = { updated_at: feed.updated_at };
          if (allowed.feed === true) {
            const waiting = await wanted();
            const todos = feed.todos.map((t) => (waiting[t.id] ? { ...t, done: true } : t));     // asked, not yet done
            Object.assign(body.feed, { events: feed.events, todos, can_complete: allowed.done === true, ...(feed.tz === undefined ? {} : { tz: feed.tz }) });
          }
          if (allowed.mail === true) body.feed.mail = feed.mail;
        }
      }
      return reply(200, body);
    },

    async putFeed(request) {
      if (!isFeed(request)) return reply(401, { error: 'unauthorized' });
      const body = await readJson(request);
      if (!body) return reply(400, { error: 'invalid_request' });
      await store('SET', 'feed', JSON.stringify(dropPast(sanitizeFeed(body))), 'EX', FEED_TTL);
      return reply(200, { ok: true });
    },

    async pair(request) {
      if (!isMac(request)) return reply(401, { error: 'unauthorized' });
      const body = await readJson(request);
      const name = text(body?.name, 40);
      if (!name || !/^[0-9a-f]{64}$/.test(body?.code_hash)) return reply(400, { error: 'invalid_request' });
      await store('SET', `pair:${body.code_hash}`, name, 'EX', CODE_TTL);
      return reply(201, { expires_in: CODE_TTL });
    },

    async register(request) {
      const ip = (request.headers.get('x-forwarded-for') || 'unknown').split(',')[0].trim();
      const key = `fail:${sha(ip)}`;
      if (Number(await store('GET', key)) >= MAX_FAILS) return reply(429, { error: 'too_many_attempts' });
      const body = await readJson(request);
      const code = text(body?.code, 20).trim().toUpperCase();
      const name = code ? await store('GETDEL', `pair:${sha(code)}`) : null;
      if (!name) {
        if ((await store('INCR', key)) === 1) await store('EXPIRE', key, CODE_TTL);
        return reply(400, { error: 'invalid_or_expired_code' });
      }
      const token = randomBytes(32).toString('base64url');
      const id = `dev-${randomBytes(4).toString('hex')}`;
      await store('HSET', 'devices', sha(token), JSON.stringify({ id, name }));
      return reply(201, { device_id: id, token });
    },

    // A device with no keyboard asks for a code, shows it, and the owner approves that code on the Mac.
    // Nothing here can read or change the board: a request only ever ends in a device token for the owner's Mac to hand out.
    async pairRequest(request) {
      const ip = (request.headers.get('x-forwarded-for') || 'unknown').split(',')[0].trim();
      const counts = [[`preq-ip:${sha(ip)}`, REQUESTS_PER_IP], ['preq-all', REQUESTS_TOTAL]];
      for (const [key, max] of counts) {
        if ((await store('INCR', key)) === 1) await store('EXPIRE', key, REQUEST_TTL);
        if (Number(await store('GET', key)) > max) return reply(429, { error: 'too_many_requests' });
      }
      const body = await readJson(request);
      const name = text(body?.name, 40).replace(/[^\w .-]/g, '') || 'device';
      const secret = randomBytes(24).toString('base64url');           // only the asking device knows it
      for (let tries = 0; tries < 5; tries++) {
        let code = '';
        for (const b of randomBytes(REQUEST_CODE_LEN)) code += CODE_ALPHABET[b % CODE_ALPHABET.length];
        const key = `preq:${sha(code)}`;
        if (await store('GET', key)) continue;                       // the same code is already waiting
        await store('SET', key, JSON.stringify({ name, secret_hash: sha(secret) }), 'EX', REQUEST_TTL);
        await store('SET', `preq-wait:${sha(secret)}`, '1', 'EX', REQUEST_TTL);
        return reply(201, { code, secret, expires_in: REQUEST_TTL });
      }
      return reply(503, { error: 'try_again' });
    },

    async pairApprove(request) {
      if (!isMac(request)) return reply(401, { error: 'unauthorized' });
      const body = await readJson(request);
      const code = text(body?.code, 20).trim().toUpperCase();
      const raw = code ? await store('GETDEL', `preq:${sha(code)}`) : null;
      if (!raw) return reply(404, { error: 'no_such_request' });
      const { name, secret_hash } = JSON.parse(raw);
      const token = randomBytes(32).toString('base64url');
      const id = `dev-${randomBytes(4).toString('hex')}`;
      await store('HSET', 'devices', sha(token), JSON.stringify({ id, name }));
      // Held only until the device collects it (once), or 10 minutes.
      await store('SET', `pgrant:${secret_hash}`, JSON.stringify({ device_id: id, token }), 'EX', REQUEST_TTL);
      return reply(201, { device_id: id, name });
    },

    async pairPoll(request) {
      const body = await readJson(request);
      const secret = text(body?.secret, 80);
      if (!secret) return reply(400, { error: 'invalid_request' });
      const grant = await store('GETDEL', `pgrant:${sha(secret)}`);
      if (grant) {
        await store('GETDEL', `preq-wait:${sha(secret)}`);
        return reply(200, { status: 'approved', ...JSON.parse(grant) });
      }
      if (await store('GET', `preq-wait:${sha(secret)}`)) return reply(202, { status: 'pending' });
      return reply(410, { error: 'expired_or_unknown' });       // never asked, timed out, or already collected
    },

    async orders(request) {
      const device = await deviceOf(request);
      if (!device && !isMac(request)) return reply(401, { error: 'unauthorized' });

      if (request.method === 'GET') return reply(200, { orders: await pending() });

      if (request.method === 'DELETE') {
        const id = new URL(request.url).searchParams.get('id') || '';
        if (!(await store('HDEL', 'orders', id))) return reply(404, { error: 'no_such_order' });
        return reply(200, { removed: id });
      }

      if (!device) return reply(401, { error: 'unauthorized' });    // only a paired device adds orders
      const body = await readJson(request);
      const project = typeof body?.project === 'string' ? body.project.trim() : '';
      const note = typeof body?.text === 'string' ? body.text.trim() : '';
      if (!project || project.length > 40 || !note || note.length > MAX_ORDER_TEXT) {
        return reply(400, { error: 'invalid_request' });
      }
      if ((await pending()).length >= MAX_ORDERS) return reply(429, { error: 'too_many_orders' });
      const { id: deviceId, name } = JSON.parse(device);
      const id = `ord-${randomBytes(6).toString('hex')}`;
      const created = Math.floor(Date.now() / 1000);
      await store('HSET', 'orders', id, JSON.stringify({ id, project, text: note, device: name, device_id: deviceId, created }));
      return reply(201, { id });
    },

    async devices(request) {
      if (!isMac(request)) return reply(401, { error: 'unauthorized' });
      const flat = await store('HGETALL', 'devices');
      const all = [];
      for (let i = 0; i < flat.length; i += 2) all.push({ hash: flat[i], ...JSON.parse(flat[i + 1]) });
      if (request.method === 'PATCH') {                         // what one device may see
        const id = new URL(request.url).searchParams.get('id');
        const found = all.find((d) => d.id === id);
        if (!found) return reply(404, { error: 'no_such_device' });
        const body = await readJson(request);
        const { hash, ...device } = found;
        for (const key of ['feed', 'mail', 'done']) {                   // only what is named changes
          if (typeof body?.[key] === 'boolean') device[key] = body[key];
        }
        await store('HSET', 'devices', hash, JSON.stringify(device));
        return reply(200, { id, feed: device.feed === true, mail: device.mail === true, done: device.done === true });
      }
      if (request.method === 'DELETE') {
        const id = new URL(request.url).searchParams.get('id');
        const found = all.find((d) => d.id === id);
        if (!found) return reply(404, { error: 'no_such_device' });
        await store('HDEL', 'devices', found.hash);
        await store('HDEL', 'seen', found.hash);
        for (const order of await pending()) {                    // a removed device's orders go too
          if (order.device_id === id) await store('HDEL', 'orders', order.id);
        }
        for (const [todo, entry] of Object.entries(await wanted())) {
          if (entry.device_id === id) await store('HDEL', 'done', todo);
        }
        return reply(200, { revoked: id });
      }
      const seen = await store('HGETALL', 'seen');
      const at = {};
      for (let i = 0; i < seen.length; i += 2) at[seen[i]] = Number(seen[i + 1]);
      return reply(200, { devices: all.map(({ id, name, hash, feed, mail, done }) => ({ id, name, feed: feed === true, mail: mail === true, done: done === true, last_seen: at[hash] || 0 })) });
    },
  };
}
