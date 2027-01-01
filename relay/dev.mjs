// Local stand-in for Vercel, with an in-memory store. For testing only.
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { makeRelay } from './lib/relay.js';
import { memoryStore } from './lib/store.js';

const relay = makeRelay(memoryStore());
const routes = {
  'GET /api/status': relay.getStatus, 'PUT /api/status': relay.putStatus,
  'PUT /api/feed': relay.putFeed, 'POST /api/feed': relay.putFeed, 'PATCH /api/devices': relay.devices,
  'GET /api/orders': relay.orders, 'POST /api/orders': relay.orders, 'DELETE /api/orders': relay.orders,
  'POST /api/pair': relay.pair, 'POST /api/pair-request': relay.pairRequest,
  'POST /api/pair-approve': relay.pairApprove, 'POST /api/pair-poll': relay.pairPoll, 'POST /api/register': relay.register,
  'GET /api/done': relay.done, 'POST /api/done': relay.done, 'DELETE /api/done': relay.done,
  'GET /api/devices': relay.devices, 'DELETE /api/devices': relay.devices,
};
const files = { '/': ['index.html', 'text/html'], '/app.js': ['app.js', 'text/javascript'], '/style.css': ['style.css', 'text/css'] };
const port = Number(process.env.PORT || 8780);

createServer(async (req, res) => {
  const url = new URL(req.url, `http://127.0.0.1:${port}`);
  const file = req.method === 'GET' && files[url.pathname];
  if (file) {
    res.writeHead(200, { 'Content-Type': file[1] });
    return res.end(await readFile(new URL(`public/${file[0]}`, import.meta.url)));
  }
  const handler = routes[`${req.method} ${url.pathname}`];
  if (!handler) return res.writeHead(404).end();
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const out = await handler(new Request(url, {
    method: req.method, headers: req.headers, body: chunks.length ? Buffer.concat(chunks) : undefined,
  }));
  res.writeHead(out.status, Object.fromEntries(out.headers));
  res.end(await out.text());
}).listen(port, '127.0.0.1', () => console.log(`http://127.0.0.1:${port}`));
