import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { makeRelay, sanitize } from '../lib/relay.js';
import { memoryStore } from '../lib/store.js';

const MAC = 'm'.repeat(40);
const sha = (s) => createHash('sha256').update(s).digest('hex');
const req = (method, token, body, path = '/api/x') =>
  new Request(`http://relay.test${path}`, {
    method, headers: token ? { authorization: `Bearer ${token}` } : {},
    body: body && JSON.stringify(body),
  });

async function paired(relay, code = 'ABCD2345') {
  await relay.pair(req('POST', MAC, { name: 'phone', code_hash: sha(code) }));
  return (await relay.register(req('POST', null, { code }))).json();
}

test('only allowed fields are stored', () => {
  const s = sanitize({ updated_at: 5, secret: 1, projects: [{ id: 'a', name: 'A', path: '/Users/x',
    tasks: [{ id: 't', list: 'todo', url: 'https://x', short: 'y' }] }] });
  assert.deepEqual(Object.keys(s.projects[0]), ['id', 'name', 'tasks']);
  assert.deepEqual(Object.keys(s.projects[0].tasks[0]), ['id', 'stage', 'list', 'progress', 'short']);
  assert.equal(s.secret, undefined);
});

test('pair, read, revoke', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const { token, device_id } = await paired(relay);
  assert.equal((await relay.register(req('POST', null, { code: 'ABCD2345' }))).status, 400);
  assert.equal((await relay.putStatus(req('PUT', MAC, { updated_at: 7, projects: [] }))).status, 200);
  assert.equal((await (await relay.getStatus(req('GET', token))).json()).snapshot.updated_at, 7);
  await relay.devices(req('DELETE', MAC, undefined, `/api/devices?id=${device_id}`));
  assert.equal((await relay.getStatus(req('GET', token))).status, 401);
});

test('credentials are separate', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const { token } = await paired(relay);
  assert.equal((await relay.putStatus(req('PUT', token, {}))).status, 401);
  assert.equal((await relay.getStatus(req('GET', MAC))).status, 401);
  assert.equal((await relay.devices(req('GET', token))).status, 401);
});

test('a missing or short secret rejects everything', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: 'short' });
  assert.equal((await relay.putStatus(req('PUT', 'short', {}))).status, 401);
});

test('code guessing is limited', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  for (let i = 0; i < 5; i++) await relay.register(req('POST', null, { code: 'WRONG' }));
  assert.equal((await relay.register(req('POST', null, { code: 'WRONG' }))).status, 429);
});
