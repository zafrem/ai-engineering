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
  assert.deepEqual(Object.keys(s.projects[0]), ['id', 'name', 'local', 'tasks']);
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

test('a paired device leaves an order and the Mac takes it', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const { token } = await paired(relay);
  const order = { project: 'app', text: 'Fix login\nmore' };
  assert.equal((await relay.orders(req('POST', null, order))).status, 401);
  assert.equal((await relay.orders(req('POST', MAC, order))).status, 401);
  assert.equal((await relay.orders(req('POST', token, { project: 'app', text: ' ' }))).status, 400);
  assert.equal((await relay.orders(req('POST', token, { project: 'app', text: 'x'.repeat(2001) }))).status, 400);
  const { id } = await (await relay.orders(req('POST', token, order))).json();
  const { orders } = await (await relay.orders(req('GET', MAC))).json();
  assert.equal(orders.length, 1);
  assert.equal(orders[0].text, order.text);
  assert.equal(orders[0].device, 'phone');
  assert.equal((await relay.orders(req('DELETE', MAC, undefined, `/api/orders?id=${id}`))).status, 200);
  assert.equal((await (await relay.orders(req('GET', token))).json()).orders.length, 0);
});

test('orders are limited, expire, and leave with their device', async (t) => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const { token, device_id } = await paired(relay);
  const add = () => relay.orders(req('POST', token, { project: 'app', text: 'x' }));
  const count = async () => (await (await relay.orders(req('GET', MAC))).json()).orders.length;
  for (let i = 0; i < 50; i++) await add();
  assert.equal((await add()).status, 429);
  t.mock.timers.enable({ apis: ['Date'], now: Date.now() + 8 * 24 * 3600 * 1000 });
  assert.equal(await count(), 0);
  await add();
  await relay.devices(req('DELETE', MAC, undefined, `/api/devices?id=${device_id}`));
  assert.equal(await count(), 0);
});

test('a device without a keyboard asks, the owner approves the code, the device collects the token once', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const asked = await relay.pairRequest(req('POST', null, { name: 'ESP32 <desk>' }));
  assert.equal(asked.status, 201);
  const { code, secret } = await asked.json();
  assert.match(code, /^[A-HJ-NP-Z2-9]{6}$/);
  const poll = () => relay.pairPoll(req('POST', null, { secret }));
  assert.equal((await poll()).status, 202);                                   // waiting for the owner
  assert.equal((await relay.pairApprove(req('POST', null, { code }))).status, 401);
  assert.equal((await relay.pairApprove(req('POST', 'x'.repeat(40), { code }))).status, 401);
  assert.equal((await relay.pairApprove(req('POST', MAC, { code: 'AAAAAA' }))).status, 404);
  assert.equal((await relay.pairApprove(req('POST', MAC, { code: code.toLowerCase() }))).status, 201);
  assert.equal((await relay.pairApprove(req('POST', MAC, { code }))).status, 404);   // one use
  const done = await (await poll()).json();
  assert.equal(done.status, 'approved');
  assert.equal((await poll()).status, 410);                                   // the token is handed over once
  assert.equal((await relay.getStatus(req('GET', done.token))).status, 200);
  const list = await (await relay.devices(req('GET', MAC))).json();
  assert.equal(list.devices[0].name, 'ESP32 desk');                           // odd characters are dropped
  assert.equal((await relay.pairPoll(req('POST', null, { secret: 'guess' }))).status, 410);
  assert.equal((await relay.pairPoll(req('POST', null, {}))).status, 400);
});

test('requests expire and are limited', async (t) => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const ask = () => relay.pairRequest(req('POST', null, {}));
  const { code, secret } = await (await ask()).json();
  t.mock.timers.enable({ apis: ['Date'], now: Date.now() + 11 * 60 * 1000 });
  assert.equal((await relay.pairApprove(req('POST', MAC, { code }))).status, 404);
  assert.equal((await relay.pairPoll(req('POST', null, { secret }))).status, 410);
  t.mock.timers.reset();
  const limited = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const one = () => limited.pairRequest(req('POST', null, {}));
  for (let i = 0; i < 5; i++) assert.equal((await one()).status, 201);
  assert.equal((await one()).status, 429);
});

test('the device list says when each device last called', async () => {
  const relay = makeRelay(memoryStore(), { RELAY_MAC_TOKEN: MAC });
  const { token } = await paired(relay);
  const list = async () => (await (await relay.devices(req('GET', MAC))).json()).devices;
  assert.equal((await list())[0].last_seen, 0);
  await relay.getStatus(req('GET', token));
  assert.ok(Math.abs((await list())[0].last_seen - Date.now() / 1000) < 5);
});
