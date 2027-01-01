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

function renderSentence(sentence) {
  if (!sentence) return $('sentence').replaceChildren();
  const card = el('div', '', 'card');
  if (sentence.question) card.append(el('small', 'Your turn: answer in English'), el('br'));
  card.append(el('strong', sentence.text));
  $('sentence').replaceChildren(card);
}

let confirming;                       // the to-do whose Done was pressed once

// Pressed twice, so a stray touch completes nothing.
function doneButton(todo) {
  if (todo.done) return el('small', ' · completing…');
  const button = el('button', confirming === todo.id ? 'Really done?' : 'Done');
  button.type = 'button';
  button.onclick = async () => {
    if (confirming !== todo.id) { confirming = todo.id; button.textContent = 'Really done?'; return; }
    confirming = null;
    button.disabled = true;
    const r = await fetch('/api/done', { method: 'POST', headers: auth(), body: JSON.stringify({ id: todo.id }) }).catch(() => null);
    if (r?.status === 202) load();
    else { button.disabled = false; button.textContent = 'Not sent. Try again'; }
  };
  return button;
}

// Calendar, to-do and mail, each present only when the Mac switched it on for this device.
function renderFeed(feed) {
  const nodes = [];
  if (feed) {
    const when = (e) => (e.all_day
      ? new Date(`${e.start}T00:00`).toLocaleDateString([], { month: 'short', day: 'numeric', weekday: 'short' })
      : new Date(e.start).toLocaleString([], { month: 'short', day: 'numeric', weekday: 'short', hour: '2-digit', minute: '2-digit' }));
    const section = (title, rows) => {
      nodes.push(el('h3', title));
      if (!rows.length) nodes.push(el('small', 'Nothing'));
      for (const [main, sub, extra] of rows) {
        const card = el('div', '', 'card');
        card.append(el('span', main), el('br'), el('small', sub));
        if (extra) card.append(' ', extra);
        nodes.push(card);
      }
    };
    if (feed.events) section('Calendar', feed.events.map((e) => [e.title, when(e)]));
    if (feed.todos) section('To-do', feed.todos.map((t) => [t.title, t.due ? `due ${t.due}` : 'no date', feed.can_complete && t.id ? doneButton(t) : null]));
    if (feed.mail) {
      section('Unread mail today', feed.mail.map((m) => [m.title,
        `${m.from} · ${new Date(m.at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`]));
    }
    nodes.push(el('small', `Google data from ${new Date(feed.updated_at * 1000).toLocaleString()}`));
  }
  $('feed').replaceChildren(...nodes);
}

// The order form is not rebuilt on refresh, so what you are typing stays.
const auth = () => ({ Authorization: `Bearer ${localStorage.getItem('token')}` });

function renderProjects(projects) {
  const local = projects.filter((p) => p.local);
  const select = $('project');
  const chosen = select.value;
  select.replaceChildren(...local.map((p) => {
    const option = el('option', p.name);
    option.value = p.id;
    return option;
  }));
  if (local.some((p) => p.id === chosen)) select.value = chosen;
  $('order').hidden = !local.length;
}

async function loadOrders() {
  const r = await fetch('/api/orders', { headers: auth() });
  if (!r.ok) return;
  const { orders } = await r.json();
  $('orders').replaceChildren(...orders.map((o) => {
    const card = el('div', '', 'card');
    const remove = el('button', 'Remove');
    remove.type = 'button';
    remove.onclick = async () => {
      await fetch(`/api/orders?id=${encodeURIComponent(o.id)}`, { method: 'DELETE', headers: auth() });
      loadOrders();
    };
    card.append(el('span', o.text.split('\n')[0]), el('br'), el('small', `${o.project} · waiting for your Mac `), remove);
    return card;
  }));
}

$('order').onsubmit = async (event) => {
  event.preventDefault();
  const r = await fetch('/api/orders', {
    method: 'POST', headers: auth(), body: JSON.stringify({ project: $('project').value, text: $('text').value }),
  }).catch(() => null);
  if (r?.status === 201) {
    $('text').value = '';
    $('order-note').textContent = 'Sent. It stays here until your Mac takes it into the Backlog.';
    loadOrders();
  } else $('order-note').textContent = 'Not sent. Try again.';
};

async function load() {
  const token = localStorage.getItem('token');
  $('reg').hidden = !!token;
  if (!token) return;
  try {
    const r = await fetch('/api/status', { headers: { Authorization: `Bearer ${token}` } });
    if (r.status === 401) {
      localStorage.removeItem('token');
      $('app').replaceChildren();
      renderFeed(null);
      renderSentence(null);
      $('order').hidden = true;
      $('reg').hidden = false;
      $('note').textContent = 'Not paired';
      return;
    }
    if (!r.ok) throw new Error();
    const { snapshot, server_time: now, feed, sentence } = await r.json();
    renderSentence(sentence);
    renderFeed(feed);
    if (!snapshot) { $('note').textContent = 'No status received from the Mac yet.'; return; }
    render(snapshot);
    renderProjects(snapshot.projects);
    await loadOrders();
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
