import test from 'node:test';
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';

// Desktop connect page (#desktop): remembered trust, automatic resume, opt-out. Browser fakes only; no network.
const el = (extra = {}) => ({value: '', disabled: false, textContent: '', options: [], checked: false, ...extra});
let nodes, sockets, timers, stored, listeners, tabsReady, lockFree, created, kept, generation = 0;
const CHAT_TAB = {id: 1, url: 'https://de.aipass.net/chat', status: 'complete', discarded: false};
const MAC = (role, a, b) => createHmac('sha256', 'secret-key').update(`${role}|${a}|${b}`).digest('hex');
const SAVED = {sid: 'a'.repeat(32), secret: 'secret-key'};
const tick = () => new Promise(resolve => setImmediate(resolve));
const settle = async () => { for (let i = 0; i < 12; i++) await tick(); };

globalThis.window = {addEventListener() {}};
globalThis.Option = class { constructor(text, value) { this.value = value; } };
globalThis.crypto.randomUUID = () => 'nonce-123';
globalThis.setTimeout = (fn, ms) => { if (ms === 500) queueMicrotask(fn); return timers.push({fn, ms}); };  // 500: the bounded wait for a chat tab
globalThis.clearTimeout = () => {};
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.sent = []; sockets.push(this); }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() {}
};
globalThis.document = {querySelector: s => nodes[s]};
Object.defineProperty(globalThis.navigator, 'locks', {configurable: true, value: {
  request: (name, options, callback) => callback(lockFree ? {name} : null)}});
globalThis.chrome = {
  tabs: {
    query: async () => [...(tabsReady ? [CHAT_TAB] : []), ...created],
    get: async id => created.find(t => t.id === id) ?? Promise.reject(new Error('No tab')),
    create: async ({url, active}) => { const t = {id: 50 + created.length, url, active, status: 'loading', discarded: false}; created.push(t); return {...t}; },
    update: async (id, props) => { kept.push({id, ...props}); },
  },
  storage: {local: {
    get: async key => ({[key]: stored[key]}),
    set: async values => Object.assign(stored, structuredClone(values)),
    remove: async key => { delete stored[key]; },
  }},
  runtime: {onMessage: {addListener: fn => listeners.push(fn)}},
  scripting: {executeScript: async ({args: [job]}) =>
    [{result: job.op === 'info' ? {models: ['mock', 'other'], credits: null} : job.op === 'ping' ? {pong: true} : {}}]},
};

async function boot({trust = SAVED, ready = true, free = true} = {}) {
  nodes = {
    form: el(), '#status': el(), '#connect': el(), '#stop': el({disabled: true}), '#code': el(), '#credit': el(), '#last': el(),
    '#refresh': el(), '#model': el({options: [], replaceChildren(...o) { this.options = o; }}),
    '#remember': el(), '#forget': el(), '#desktop': el({hidden: true}),
  };
  sockets = []; timers = []; listeners = []; created = []; kept = []; stored = trust ? {desktopTrust: {...trust}} : {};
  tabsReady = ready; lockFree = free;
  globalThis.location = {hash: '#desktop'};
  await import(`../extension/connect.mjs?${++generation}`);
  await settle();
}

async function resumeLive() {
  const ws = sockets.at(-1);
  ws.onopen();
  const challenge = 'chal-456';
  await ws.onmessage({data: JSON.stringify({challenge, proof: MAC('bridge', 'nonce-123', challenge)})});
  await settle();
  await ws.onmessage({data: JSON.stringify({pinned: null})});
  await settle();
  return ws;
}

test('without remembered trust nothing connects by itself and the remember controls appear', async () => {
  await boot({trust: null});
  assert.equal(sockets.length, 0);
  assert.equal(nodes['#desktop'].hidden, false);
  assert.match(nodes['#status'].textContent, /Pair code/);
});

test('remembered trust reconnects on its own to the desktop port and the bridge proves itself first', async () => {
  await boot();
  assert.equal(sockets.length, 1);
  assert.equal(sockets[0].url, 'ws://127.0.0.1:47837/extension');
  sockets[0].onopen();
  assert.deepEqual(sockets[0].sent, [{resume: SAVED.sid, nonce: 'nonce-123'}]);
  await sockets[0].onmessage({data: JSON.stringify({challenge: 'chal-456', proof: MAC('bridge', 'nonce-123', 'chal-456')})});
  assert.deepEqual(sockets[0].sent[1], {proof: MAC('ext', 'chal-456', 'nonce-123')});
  await sockets[0].onmessage({data: JSON.stringify({pinned: null})});
  await settle();
  assert.deepEqual(Object.keys(sockets[0].sent[2].state), ['models', 'selected']);
  assert.equal(nodes['#stop'].disabled, false);
  assert.ok(!JSON.stringify(sockets[0].sent).includes(SAVED.secret), 'the secret never goes over the wire');
});

test('a bridge that cannot prove the secret gets nothing and the trust is kept', async () => {
  await boot();
  const ws = sockets[0];
  ws.onopen();
  await ws.onmessage({data: JSON.stringify({challenge: 'chal-456', proof: '0'.repeat(64)})});
  await ws.onmessage({data: JSON.stringify({pinned: null})});
  await settle();
  assert.deepEqual(ws.sent, [{resume: SAVED.sid, nonce: 'nonce-123'}]);
  assert.equal(nodes['#stop'].disabled, true);
  assert.deepEqual(stored.desktopTrust, SAVED);
});

test('a bridge that no longer knows the trust clears it; a plain drop only retries', async () => {
  await boot();
  sockets[0].onopen();
  sockets[0].onclose({code: 1006});
  assert.deepEqual(stored.desktopTrust, SAVED);
  assert.ok(timers.length, 'transient drop reconnects with backoff');
  await boot();
  sockets[0].onopen();
  sockets[0].onclose({code: 1008});
  await settle();
  assert.equal(stored.desktopTrust, undefined);
  assert.equal(nodes['#connect'].disabled, false);
});

test('first pairing saves trust only when remember is ticked, and an unticked one revokes it', async () => {
  await boot({trust: null});
  nodes['#code'].value = 'pair-code';
  nodes['#remember'].checked = true;
  await nodes.form.onsubmit({preventDefault() {}});
  let ws = sockets.at(-1);
  ws.onopen();
  assert.deepEqual(ws.sent[0], {pair: 'pair-code', remember: true});
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'b'.repeat(32), secret: 'secret-key'})});
  assert.deepEqual(stored.desktopTrust, {sid: 'b'.repeat(32), secret: 'secret-key'});
  assert.ok(!JSON.stringify(stored).includes('pair-code'), 'the pair code is never stored');

  nodes['#stop'].onclick();
  assert.deepEqual(stored.desktopTrust.sid, 'b'.repeat(32), 'stopping does not forget');
  nodes['#connect'].disabled = false;
  nodes['#code'].value = 'pair-code-2';
  nodes['#remember'].checked = false;
  await nodes.form.onsubmit({preventDefault() {}});
  ws = sockets.at(-1);
  ws.onopen();
  assert.deepEqual(ws.sent[0], {pair: 'pair-code-2', remember: false});
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'c'.repeat(32), secret: 'other-secret'})});
  assert.equal(stored.desktopTrust, undefined);
});

test('forget tells the bridge when connected and always clears the browser side', async () => {
  await boot();
  const ws = await resumeLive();
  await nodes['#forget'].onclick();
  assert.deepEqual(ws.sent.at(-1), {forget: true});
  assert.equal(stored.desktopTrust, undefined);
  await boot();
  await nodes['#forget'].onclick();
  assert.equal(stored.desktopTrust, undefined);
  assert.ok(!sockets[0].sent.some(m => m.forget));
});

test('waits for the AiPASS tab with backoff, and a launcher ping wakes an idle page but not a live one', async () => {
  await boot({ready: false});
  assert.equal(sockets.length, 0);
  assert.equal(timers.at(-1).ms, 1000);
  tabsReady = true;
  timers.at(-1).fn();
  await settle();
  assert.equal(sockets.length, 1);

  await boot({ready: false});
  tabsReady = true;
  let answered;
  listeners[0]({desktop: 'start'}, {}, value => { answered = value; });
  await settle();
  assert.deepEqual(answered, {pinned: null});
  assert.equal(sockets.length, 1);
  await resumeLive();
  listeners[0]({desktop: 'start'}, {}, () => {});
  await settle();
  assert.equal(sockets.length, 1, 'a live connection is never restarted');
  assert.equal(listeners[0]({other: 1}, {}, () => assert.fail()), undefined);
});

test('only one desktop tab auto-connects', async () => {
  await boot({free: false});
  assert.equal(sockets.length, 0);
  assert.match(nodes['#status'].textContent, /เปิดอยู่แล้ว/);
});

test('no AiPASS chat: one inactive chat is made, kept awake and reused by every retry; not without remembered trust', async () => {
  await boot({ready: false});
  assert.deepEqual(created.map(t => [t.url, t.active]), [['https://de.aipass.net/chat', false]]);
  assert.deepEqual(kept, [{id: 50, autoDiscardable: false}]);
  for (let i = 0; i < 3; i++) { timers.findLast(t => t.ms === 1000 || t.ms === 2000 || t.ms === 4000).fn(); await settle(); }
  assert.equal(created.length, 1, 'retries wait for the one chat; no pile of tabs');
  created[0].url = 'https://de.aipass.net/login';  // signed out: the redirect is the user\'s to finish
  timers.findLast(t => t.ms >= 1000).fn();
  await settle();
  assert.equal(created.length, 1, 'a login redirect is not a reason for another tab');
  await boot({ready: false, trust: null});
  assert.equal(created.length, 0, 'nothing is opened before the user agreed (remembered pairing or Connect)');
});

test('the user\'s own login or loading tab, and a discarded chat of ours, never cause a second tab', async () => {
  await boot({ready: false});
  created[0].discarded = true;
  created[0].reloaded = false;
  globalThis.chrome.tabs.reload = async id => { created.find(t => t.id === id).reloaded = true; created[0].discarded = false; };
  timers.findLast(t => t.ms >= 1000).fn();
  await settle();
  assert.equal(created.length, 1);
  assert.equal(created[0].reloaded, true, 'our own discarded tab is woken, not replaced');
  delete globalThis.chrome.tabs.reload;
});

test('stop is respected by the shortcut, but the icon starts again', async () => {
  await boot({ready: true});
  const ws = await resumeLive();
  nodes['#stop'].onclick();
  const before = sockets.length;
  listeners[0]({desktop: 'start'}, {}, () => {});
  await settle();
  assert.equal(sockets.length, before, 'a shortcut ping after stop does not reconnect');
  listeners[0]({desktop: 'start', explicit: true}, {}, () => {});
  await settle();
  assert.equal(sockets.length, before + 1, 'an explicit icon click does');
  assert.ok(ws);
});

test('peek reports the chat tab a live session works through, and nothing otherwise; it never connects', async () => {
  await boot({ready: false, trust: null});
  let answer;
  listeners[0]({desktop: 'peek'}, {}, value => { answer = value; });
  assert.deepEqual(answer, {pinned: null});
  await boot();
  await resumeLive();
  listeners[0]({desktop: 'peek'}, {}, value => { answer = value; });
  assert.deepEqual(answer, {pinned: 1});
});

test('the terminal mode stays one clear link to the plain connect page', async () => {
  const {readFileSync} = await import('node:fs');
  const html = readFileSync(new URL('../extension/connect.html', import.meta.url), 'utf8');
  assert.match(html, /<div id="desktop" hidden>[\s\S]*<a id="terminal" href="connect\.html" target="_blank" rel="noopener">[\s\S]*<\/div>/);
});

test('manifest declares PNG icons that exist on disk', async () => {
  const {existsSync, readFileSync} = await import('node:fs');
  const manifest = JSON.parse(readFileSync(new URL('../extension/manifest.json', import.meta.url), 'utf8'));
  for (const sz of ['16', '32', '48', '128']) {
    assert.ok(manifest.icons?.[sz], `missing manifest.icons[${sz}]`);
    assert.ok(manifest.action?.default_icon?.[sz], `missing action.default_icon[${sz}]`);
    assert.ok(existsSync(new URL(`../extension/${manifest.icons[sz]}`, import.meta.url)), `missing icon file ${manifest.icons[sz]}`);
  }
});
