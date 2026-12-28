const STALE_SECONDS = 180;   // FR-55
const $ = (id) => document.getElementById(id);
const el = (tag, content, cls) => {
  const e = document.createElement(tag);
  if (content) e.textContent = content;
  if (cls) e.className = cls;
  return e;
};
const LABELS = [['pending_approval', 'Pending approval'], ['in_progress', 'In progress'], ['todo', 'To do']];
let last;

function render(snapshot) {
  const nodes = [];
  for (const p of snapshot.projects) {
    nodes.push(el('h3', p.name));
    nodes.push(el('small', LABELS.map(([k, l]) => `${l} ${p.tasks.filter((t) => t.list === k).length}`).join(' · ')));
    for (const [key, label] of LABELS) {
      const tasks = p.tasks.filter((t) => t.list === key);
      if (!tasks.length) continue;
      nodes.push(el('h4', label));
      for (const t of tasks) {
        const card = el('div', '', 'card');
        card.append(el('span', t.short), el('br'), el('small', [t.stage.replace('_', ' '), t.progress].filter(Boolean).join(' · ')));
        nodes.push(card);
      }
    }
  }
  if (!snapshot.projects.length) nodes.push(el('p', 'No active projects.'));
  $('app').replaceChildren(...nodes);
}

async function load() {
  const token = localStorage.getItem('token');
  $('reg').hidden = !!token;
  if (!token) return;
  try {
    const r = await fetch('/api/status', { headers: { Authorization: `Bearer ${token}` } });
    if (r.status === 401) {
      localStorage.removeItem('token');
      $('app').replaceChildren();
      $('reg').hidden = false;
      $('note').textContent = 'Not paired';
      return;
    }
    if (!r.ok) throw new Error();
    const { snapshot, server_time: now } = await r.json();
    if (!snapshot) { $('note').textContent = 'No status received from the Mac yet.'; return; }
    render(snapshot);
    last = snapshot.updated_at;
    const old = now - last > STALE_SECONDS;
    $('note').textContent = last
      ? `${old ? 'Out of date. ' : ''}Data from ${new Date(last * 1000).toLocaleString()}`
      : 'Out of date. The Mac could not read GitHub.';
    $('note').className = old ? 'card warn' : '';
  } catch {
    $('note').textContent = 'Cannot reach the relay.' + (last ? ` Showing data from ${new Date(last * 1000).toLocaleString()}` : '');
    $('note').className = 'card warn';
  }
}

$('reg').onsubmit = async (event) => {
  event.preventDefault();
  const r = await fetch('/api/register', { method: 'POST', body: JSON.stringify({ code: $('code').value }) });
  const body = await r.json().catch(() => ({ error: 'Cannot reach the relay.' }));
  if (body.token) {
    localStorage.setItem('token', body.token);
    $('note').textContent = '';
    load();
  } else $('note').textContent = body.error;
};

load();
setInterval(load, 30_000);
