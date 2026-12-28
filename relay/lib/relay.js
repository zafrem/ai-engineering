// The relay is a mailbox (SRS "Remote Access"). It stores a status snapshot and device token hashes.
// It runs no task and accepts no commands.
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

const MAX_BODY = 200_000;
const SNAPSHOT_TTL = 7 * 24 * 3600;
const CODE_TTL = 600;
const MAX_FAILS = 5;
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
        return reply(200, { revoked: id });
      }
      return reply(200, { devices: all.map(({ id, name }) => ({ id, name })) });
    },
  };
}
