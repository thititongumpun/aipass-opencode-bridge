import test from 'node:test';
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';

// Minimal browser fakes: just enough of the DOM, chrome.* and WebSocket for connect.mjs.
const el = (extra = {}) => ({value: '', disabled: false, textContent: '', options: [], ...extra});
const nodes = {
  form: el(), '#status': el(), '#connect': el(), '#stop': el({disabled: true}), '#code': el(), '#credit': el(), '#last': el(),
  '#refresh': el(), '#model': el({options: [], replaceChildren(...o) { this.options = o; }}),
};
const sockets = [], timers = [], cleared = [], scripted = [], connectListeners = [];
let chatDone;
globalThis.document = {querySelector: s => nodes[s]};
globalThis.window = {addEventListener() {}};
globalThis.Option = class { constructor(text, value) { this.value = value; } };
globalThis.crypto.randomUUID = () => 'nonce-123';
globalThis.setTimeout = (fn, ms) => (timers.push({fn, ms}), timers.length);
globalThis.clearTimeout = id => cleared.push(id);
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.sent = []; sockets.push(this); }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() {}
};
globalThis.chrome = {
  runtime: {id: 'ext-id', onConnect: {addListener: fn => connectListeners.push(fn)}},
  tabs: {query: async () => [{id: 1}], get: async id => ({id, url: 'https://de.aipass.net/chat', status: 'complete'})},
  storage: {local: {get: async () => ({}), set: async () => {}}},
  scripting: {executeScript: async ({args: [job]}) => {
    if (job.op === 'ping') return [{result: {pong: true}}];
    scripted.push(job);
    if (job.op === 'info') return [{result: {models: ['mock', 'other'], credits: null}}];
    if (job.op === 'credit') return [{result: {credits: {available: 5, limit: 10, decimals: 0}}}];
    if (job.op === 'chat') return [{result: await new Promise(resolve => { chatDone = resolve; })}];
    return [{result: {}}];
  }},
};
const tick = () => new Promise(resolve => setImmediate(resolve));
const mac = (role, a, b) => createHmac('sha256', 'secret-key').update(`${role}|${a}|${b}`).digest('hex');
await import('../extension/connect.mjs');
await tick();

async function pair() {
  nodes['#code'].value = 'pair-code';
  await nodes.form.onsubmit({preventDefault() {}});
  const ws = sockets.at(-1);
  ws.onopen();
  assert.deepEqual(ws.sent[0], {pair: 'pair-code'});
  assert.equal(nodes['#code'].value, '');
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'sid1', secret: 'secret-key'})});
  assert.equal(nodes['#stop'].disabled, false);
  return ws;
}

async function reconnect(ws) {
  const before = sockets.length;
  ws.onclose({code: 1006});
  const {fn, ms} = timers.at(-1);
  fn();
  assert.equal(sockets.length, before + 1);
  const next = sockets.at(-1);
  next.onopen();
  return {next, ms};
}

test('transient drop reconnects with a mutual proof, cancels the in-flight job and never resends it', async () => {
  const ws = await pair();
  assert.deepEqual(Object.keys(ws.sent[1].state), ['models', 'selected']);
  ws.onmessage({data: JSON.stringify({id: 'j1', model: 'mock', prompt: 'hi'})});
  await tick();
  const {next, ms} = await reconnect(ws);
  assert.equal(ms, 1000);
  assert.ok(scripted.some(j => j.op === 'cancel' && j.id === 'j1'));
  assert.deepEqual(next.sent, [{resume: 'sid1', nonce: 'nonce-123'}]);
  assert.ok(!JSON.stringify(next.sent).includes('pair-code'));
  chatDone({text: 'late'});  // the old job finishing after the drop must not be sent anywhere
  await tick();
  assert.ok(![...ws.sent, ...next.sent].some(m => m.id === 'j1'));
  // proof pinned to the same vector as test_bridge.py
  assert.equal(mac('bridge', 'nonce-123', 'chal-456'), '417c892594da818ecefd5ff21ab63cc63114d8fce7b301beed60a2dedc052862');
  await next.onmessage({data: JSON.stringify({challenge: 'chal-456', proof: mac('bridge', 'nonce-123', 'chal-456')})});
  assert.deepEqual(next.sent[1], {proof: mac('ext', 'chal-456', 'nonce-123')});
  await next.onmessage({data: JSON.stringify({pinned: null})});
  assert.equal(next.sent[2].state.selected, 'mock');
  assert.match(nodes['#status'].textContent, /เชื่อมต่อแล้ว/);
  nodes['#stop'].onclick();
});

test('an unverified or wrong bridge gets no jobs and ends the session', async () => {
  for (const reply of [{pinned: null}, {challenge: 'c', proof: 'f'.repeat(64)}]) {
    const {next} = await reconnect(await pair());
    await next.onmessage({data: JSON.stringify(reply)});
    assert.equal(nodes['#stop'].disabled, true);
    assert.equal(next.sent.length, 1);  // only the non-secret resume hello
    const count = sockets.length;
    next.onclose({code: 1006});  // ignored: socket was dropped, no further retry
    assert.equal(sockets.length, count);
  }
});

test('rejection, manual stop and the retry budget end reconnecting', async () => {
  let {next} = await reconnect(await pair());
  next.onclose({code: 1008});  // bridge restarted or window expired: re-pair, no loop
  assert.equal(nodes['#stop'].disabled, true);
  assert.match(nodes['#status'].textContent, /รหัส/);

  const ws = await pair();
  ws.onclose({code: 1006});
  const pending = timers.length;
  nodes['#stop'].onclick();
  assert.ok(cleared.includes(pending));
  assert.equal(nodes['#stop'].disabled, true);

  let current = await pair();
  const delays = [];
  for (let i = 0; i < 6; i++) {
    current.onclose({code: 1006});
    delays.push(timers.at(-1).ms);
    timers.at(-1).fn();
    current = sockets.at(-1);
    current.onopen();
  }
  assert.deepEqual(delays, [1000, 2000, 4000, 8000, 16000, 30000]);
  const count = sockets.length;
  current.onclose({code: 1006});
  assert.equal(sockets.length, count);  // budget spent: stops and asks to re-pair
  assert.equal(nodes['#stop'].disabled, true);
});

const port = (tab = 1, id = 'ext-id', name = 'opencode-delta') => {
  const listeners = [];
  const p = {name, sender: {id, tab: {id: tab}}, onMessage: {addListener: fn => listeners.push(fn)}, say: m => listeners.forEach(fn => fn(m))};
  connectListeners.forEach(fn => fn(p));
  return p;
};

test('the state message announces what this extension can do', async () => {
  const ws = await pair();
  assert.deepEqual(ws.sent[1].caps, ['stream', 'credit']);
  assert.deepEqual(Object.keys(ws.sent[1].state), ['models', 'selected']);
  nodes['#stop'].onclick();
});

test('text pieces are forwarded to the bridge only for the running job and only from the paired AiPASS tab', async () => {
  const ws = await pair();
  port().say({id: 'j7', n: 0, text: 'too early'});  // no job yet
  ws.onmessage({data: JSON.stringify({id: 'j7', model: 'mock', prompt: 'hi', stream: true})});
  await tick();
  assert.equal(scripted.findLast(j => j.op === 'chat').stream, true);  // the flag reaches the page
  const sentBefore = ws.sent.length;
  port().say({id: 'j7', n: 0, text: 'สวัสดี'});
  port().say({id: 'other', n: 1, text: 'wrong job'});
  port(2).say({id: 'j7', n: 1, text: 'wrong tab'});
  port(1, 'someone-else').say({id: 'j7', n: 1, text: 'wrong extension'});
  port(1, 'ext-id', 'other-port').say({id: 'j7', n: 1, text: 'wrong port'});
  port().say({id: 'j7', n: 1, text: 5});
  port().say({id: 'j7', n: 'x', text: 'x'});
  port().say({id: 'j7', n: 1, text: ' ครับ'});
  assert.deepEqual(ws.sent.slice(sentBefore), [{id: 'j7', delta: 'สวัสดี', n: 0}, {id: 'j7', delta: ' ครับ', n: 1}]);
  assert.match(nodes['#status'].textContent, /ส่งข้อความทีละส่วน/);
  chatDone({text: 'สวัสดี ครับ'});
  await tick();
  assert.deepEqual(ws.sent.at(-1), {id: 'j7', text: 'สวัสดี ครับ'});  // the final reply still carries the whole text
  port().say({id: 'j7', n: 2, text: 'late'});  // job over: nothing more goes out
  assert.deepEqual(ws.sent.at(-1), {id: 'j7', text: 'สวัสดี ครับ'});
  nodes['#stop'].onclick();
});

test('a dropped connection stops forwarding at once and the old job is cancelled', async () => {
  const ws = await pair();
  ws.onmessage({data: JSON.stringify({id: 'j8', model: 'mock', prompt: 'hi', stream: true})});
  await tick();
  ws.onclose({code: 1006});
  const sentBefore = ws.sent.length;
  port().say({id: 'j8', n: 0, text: 'after the drop'});
  assert.equal(ws.sent.length, sentBefore);
  assert.ok(scripted.some(j => j.op === 'cancel' && j.id === 'j8'));
  chatDone({text: 'x'});
  nodes['#stop'].onclick();
});

test('a credit request from OpenCode is a read in the AiPASS tab: answered, shown, and never a chat job', async () => {
  const ws = await pair();
  await ws.onmessage({data: JSON.stringify({id: 'c1', op: 'credit'})});
  assert.deepEqual(ws.sent.at(-1), {id: 'c1', credits: {available: 5, limit: 10, decimals: 0}});
  assert.match(nodes['#credit'].textContent, /5 \/ 10/);
  ws.onmessage({data: JSON.stringify({id: 'j9', model: 'mock', prompt: 'hi'})});  // a chat job is not blocked by it
  await tick();
  await ws.onmessage({data: JSON.stringify({id: 'c2', op: 'credit'})});  // ... nor does a running chat block the read
  assert.deepEqual(ws.sent.at(-1), {id: 'c2', credits: {available: 5, limit: 10, decimals: 0}});
  chatDone({text: 'ok.'});
  await tick();
  assert.equal(scripted.filter(j => j.op === 'chat').at(-1).id, 'j9');
  nodes['#stop'].onclick();
});
