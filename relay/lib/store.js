// Upstash Redis over its REST API (no dependencies). memoryStore() is for tests and local runs.
export function upstashStore(env = process.env) {
  const url = env.KV_REST_API_URL || env.UPSTASH_REDIS_REST_URL;
  const token = env.KV_REST_API_TOKEN || env.UPSTASH_REDIS_REST_TOKEN;
  return async (...command) => {
    if (!url || !token) throw new Error('store is not configured');
    const r = await fetch(url, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(command),
    });
    const body = await r.json();
    if (!r.ok || body.error) throw new Error('store request failed');
    return body.result;
  };
}

export function memoryStore(now = () => Date.now()) {
  const data = new Map();
  const get = (key) => {
    const e = data.get(key);
    if (e && e.until && e.until <= now()) data.delete(key);
    return data.get(key);
  };
  const hash = (key) => {
    if (!get(key)) data.set(key, { value: new Map() });
    return data.get(key).value;
  };
  return async (op, key, ...a) => {
    switch (op) {
      case 'GET': return get(key)?.value ?? null;
      case 'GETDEL': { const v = get(key)?.value ?? null; data.delete(key); return v; }
      case 'SET': {
        const until = a[1] === 'EX' ? now() + a[2] * 1000 : a[1] === 'KEEPTTL' ? get(key)?.until ?? 0 : 0;
        data.set(key, { value: a[0], until });
        return 'OK';
      }
      case 'INCR': { const e = get(key) ?? { value: 0 }; e.value += 1; data.set(key, e); return e.value; }
      case 'EXPIRE': { const e = get(key); if (e) e.until = now() + a[0] * 1000; return e ? 1 : 0; }
      case 'HSET': hash(key).set(a[0], a[1]); return 1;
      case 'HGET': return hash(key).get(a[0]) ?? null;
      case 'HDEL': return hash(key).delete(a[0]) ? 1 : 0;
      case 'HGETALL': return [...hash(key)].flat();
      default: throw new Error(`unsupported ${op}`);
    }
  };
}
