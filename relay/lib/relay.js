// The relay is a mailbox (SRS "Remote Access"). It stores a status snapshot and device token hashes.
// It runs no task. Devices may leave orders, which the
// Mac only files in its Backlog: nothing is started from here.
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

const MAX_BODY = 200_000;
const SNAPSHOT_TTL = 7 * 24 * 3600;
const CODE_TTL = 600;
const MAX_FAILS = 5;
const ORDER_TTL = 7 * 24 * 3600;
const MAX_ORDERS = 50;
const MAX_ORDER_TEXT = 2000;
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
  const deviceOf = async (request) => {
    const t = bearer(request);
    return t ? store('HGET', 'devices', sha(t)) : null;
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

  return {
    async putStatus(request) {
      if (!isMac(request)) return reply(401, { error: 'unauthorized' });
      const body = await readJson(request);
      if (!body) return reply(400, { error: 'invalid_request' });
      await store('SET', 'status', JSON.stringify(sanitize(body)), 'EX', SNAPSHOT_TTL);
      return reply(200, { ok: true });
    },

    async getStatus(request) {
      if (!(await deviceOf(request))) return reply(401, { error: 'unauthorized' });
      const raw = await store('GET', 'status');
      return reply(200, { snapshot: raw ? JSON.parse(raw) : null, server_time: Math.floor(Date.now() / 1000) });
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
      if (request.method === 'DELETE') {
        const id = new URL(request.url).searchParams.get('id');
        const found = all.find((d) => d.id === id);
        if (!found) return reply(404, { error: 'no_such_device' });
        await store('HDEL', 'devices', found.hash);
        for (const order of await pending()) {                    // a removed device's orders go too
          if (order.device_id === id) await store('HDEL', 'orders', order.id);
        }
        return reply(200, { revoked: id });
      }
      return reply(200, { devices: all.map(({ id, name }) => ({ id, name })) });
    },
  };
}
