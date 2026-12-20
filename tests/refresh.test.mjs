import test from 'node:test';
import assert from 'node:assert/strict';

// Connect page against stuck AiPASS tabs, a slow quota and a silent bridge. Fake clock: nothing waits for real.
const el = (extra = {}) => ({value: '', disabled: false, textContent: '', options: [], checked: false, ...extra});
let nodes, sockets, timers, stored, tabList, behave, calls, pings = [], updates = [], jobs = [], created, generation = 0;
const tick = () => new Promise(resolve => setImmediate(resolve));
const settle = async () => { for (let i = 0; i < 12; i++) await tick(); };
const fire = ms => timers.findLast(t => t.live && t.ms === ms).fn();  // the pending timer with this delay
const hang = () => new Promise(() => {});
const MODELS = {result: {models: ['mock', 'other']}};

globalThis.window = {addEventListener() {}};
globalThis.Option = class { constructor(text, value) { this.value = value; } };
globalThis.crypto.randomUUID = () => 'nonce-123';
globalThis.setTimeout = (fn, ms) => (timers.push({fn, ms, live: true}), timers.length);
globalThis.clearTimeout = id => { if (timers[id - 1]) timers[id - 1].live = false; };
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.sent = []; sockets.push(this); }
  send(data) { this.sent.push(JSON.parse(data)); }
  close() {}
};
globalThis.document = {querySelector: s => nodes[s]};
globalThis.chrome = {
  tabs: {
    query: async q => tabList.filter(t => (!q.url || t.url.startsWith('https://de.aipass.net/')) && (q.active === undefined || t.active === q.active)).map(t => ({...t})),
    get: async id => { const t = tabList.find(x => x.id === id); if (!t) throw new Error('No tab with id: ' + id); return {...t}; },
    update: async (id, props) => { updates.push({id, ...props}); for (const t of tabList) if ('active' in props) t.active = t.id === id; },
    create: async ({url, active}) => { const t = {id: 100 + created.length, url, status: 'loading', discarded: false, active}; created.push(t); tabList.push(t); return {...t}; },
  },
  storage: {local: {get: async key => ({[key]: stored[key]}), set: async v => Object.assign(stored, v), remove: async () => {}}},
  runtime: {onMessage: {addListener() {}}},
  scripting: {executeScript: async ({target: {tabId}, args: [job]}) => {
    (job.op === 'ping' ? pings : calls).push({tabId, op: job.op});
    jobs.push({tabId, ...job});
    const answer = behave[tabId]?.[job.op] ?? (job.op === 'ping' ? () => [{result: {pong: true}}] : job.op === 'info' ? () => [MODELS] : () => [{result: {}}]);
    return answer();
  }},
};

async function boot({desktop = false, tabs, behaviour = {}, saved = {}} = {}) {
  nodes = {
    form: el(), '#status': el(), '#connect': el(), '#stop': el({disabled: true}), '#code': el({value: 'pair-code'}), '#credit': el(), '#last': el(),
    '#refresh': el(), '#model': el({options: [], replaceChildren(...o) { this.options = o; }}),
    '#remember': el(), '#forget': el(), '#desktop': el({hidden: true}),
  };
  sockets = []; timers = []; stored = saved; calls = []; pings = []; updates = []; jobs = []; created = []; tabList = tabs; behave = {};
  globalThis.location = {hash: desktop ? '#desktop' : ''};
  await import(`../extension/connect.mjs?${++generation}`);
  await settle();  // the page's own first refresh, against well-behaved tabs
  behave = behaviour; calls = []; timers = []; sockets = [];
  nodes['#credit'].textContent = nodes['#status'].textContent = '';
}
const submit = async () => { await nodes.form.onsubmit({preventDefault() {}}); };
const connecting = () => nodes.form.onsubmit({preventDefault() {}});

const MARKER = 'https://de.aipass.net/chat#opencode-aipass';
const tab = (id, extra = {}) => ({id, url: 'https://de.aipass.net/chat', status: 'complete', discarded: false, active: false, ...extra});

test('a frozen launcher tab times out and the next suitable tab is used; the model list loads', async () => {
  await boot({desktop: true, tabs: [tab(1, {active: true}), tab(2, {url: MARKER}), tab(3, {url: 'https://de.aipass.net/settings'})],
    behaviour: {2: {info: hang}}});
  const pending = nodes['#refresh'].onclick();
  await settle();
  assert.deepEqual(calls, [{tabId: 2, op: 'info'}], 'the launcher tab is tried first');
  fire(10000);
  await pending;
  assert.deepEqual(calls.filter(c => c.op === 'info').map(c => c.tabId), [2, 1], 'then the visible chat');
  assert.deepEqual(nodes['#model'].options.map(o => o.value), ['mock', 'other']);
  assert.equal(nodes['#refresh'].disabled, false);
});

test('outside desktop mode the visible chat tab beats an inactive one and the launcher marker is not special', async () => {
  await boot({tabs: [tab(1), tab(2, {url: MARKER}), tab(3, {active: true})]});
  await nodes['#refresh'].onclick();
  assert.deepEqual(calls.filter(c => c.op === 'info').map(c => c.tabId), [3]);
});

test('every tab frozen: bounded, buttons released, specific Thai reason, pair code kept, no socket', async () => {
  const frozen = {info: hang};
  await boot({tabs: [tab(1), tab(2), tab(3), tab(4)], behaviour: {1: frozen, 2: frozen, 3: frozen, 4: frozen}});
  const pending = connecting();
  await settle();
  assert.match(nodes['#status'].textContent, /^ขั้นที่ 1\/3/);
  assert.equal(nodes['#connect'].disabled, true);
  for (let i = 0; i < 3; i++) { fire(10000); await settle(); }
  await pending;
  assert.equal(calls.filter(c => c.op === 'info').length, 3, 'at most three tabs are tried');
  assert.match(nodes['#status'].textContent, /ไม่ตอบสนอง/);
  assert.equal(nodes['#connect'].disabled, false);
  assert.equal(nodes['#refresh'].disabled, false);
  assert.equal(nodes['#code'].value, 'pair-code');
  assert.equal(sockets.length, 0);
});

test('specific reasons: no tab, signed out (one tab asked), no permission, discarded tabs', async () => {
  const reason = async (options, pattern) => {
    await boot(options);
    await submit();
    assert.match(nodes['#status'].textContent, pattern);
    assert.equal(nodes['#connect'].disabled, false);
    assert.equal(sockets.length, 0);
  };
  await reason({tabs: []}, /ไม่พบแท็บ AiPASS/);
  await reason({tabs: [tab(1, {discarded: true})]}, /ยังโหลดไม่เสร็จหรือถูกพัก/);
  await reason({tabs: [tab(1), tab(2)], behaviour: {1: {info: async () => [{result: {error: 'signed-out'}}]}}}, /ยังไม่ได้เข้าสู่ระบบ/);
  assert.equal(calls.length, 1, 'same profile, same account: a signed-out answer ends the search');
  await reason({tabs: [tab(1)], behaviour: {1: {info: async () => { throw new Error('Cannot access contents of the page.'); }}}}, /สิทธิ์/);
  await reason({tabs: [tab(1)], behaviour: {1: {info: async () => [{result: {error: 'limit'}}]}}}, /429/);
});

test('a slow quota does not delay pairing; its late answer is bounded and a stale one changes nothing', async () => {
  let answerQuota;
  await boot({tabs: [tab(1)], behaviour: {1: {credit: () => new Promise(resolve => { answerQuota = resolve; })}}});
  await submit();
  assert.equal(sockets.length, 1, 'the socket opens while the quota is still pending');
  assert.match(nodes['#credit'].textContent, /กำลังอ่าน/);
  fire(6000);
  await settle();
  assert.match(nodes['#credit'].textContent, /หมดเวลา/);
  assert.equal(nodes['#connect'].disabled, true);
  answerQuota([{result: {credits: {available: 1, limit: 2, decimals: 0}}}]);  // too late: must not rewrite the line
  await settle();
  assert.match(nodes['#credit'].textContent, /หมดเวลา/);
});

test('a refresh that is reset away leaves the page untouched', async () => {
  let release;
  await boot({tabs: [tab(1)], behaviour: {1: {info: () => new Promise(resolve => { release = resolve; })}}});
  const before = nodes['#model'].options;
  const pending = connecting();
  await settle();
  nodes['#stop'].onclick();  // reset while the models are still being read
  release([MODELS]);
  await pending;
  assert.equal(nodes['#model'].options, before, 'stale models are dropped');
  assert.equal(sockets.length, 0, 'and the connection is never started');
  assert.equal(nodes['#connect'].disabled, false);
});

test('a socket that never opens, or never finishes the handshake, is reported and released', async () => {
  await boot({tabs: [tab(1)]});
  await submit();
  assert.match(nodes['#status'].textContent, /^ขั้นที่ 2\/3/);
  fire(8000);
  assert.match(nodes['#status'].textContent, /ไม่ได้ภายใน 8 วินาที/);
  assert.equal(nodes['#connect'].disabled, false);

  nodes['#code'].value = 'pair-code';
  await submit();
  const ws = sockets.at(-1);
  ws.onopen();
  assert.match(nodes['#status'].textContent, /^ขั้นที่ 3\/3/);
  assert.deepEqual(ws.sent, [{pair: 'pair-code'}], 'the explicit pair code is still what goes out');
  fire(10000);
  assert.match(nodes['#status'].textContent, /ไม่ตอบกลับภายใน 10 วินาที/);
  assert.equal(nodes['#connect'].disabled, false);
  assert.equal(nodes['#stop'].disabled, true);
});

test('a resume that stalls is retried like a drop, never as a new pairing', async () => {
  await boot({tabs: [tab(1)]});
  await submit();
  const ws = sockets.at(-1);
  ws.onopen();
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'sid1', secret: 'secret-key'})});
  await settle();
  assert.equal(nodes['#stop'].disabled, false);
  ws.onclose({code: 1006});
  fire(1000);
  const next = sockets.at(-1);
  assert.notEqual(next, ws);
  next.onopen();
  assert.deepEqual(next.sent, [{resume: 'sid1', nonce: 'nonce-123'}]);
  fire(10000);
  assert.match(nodes['#status'].textContent, /ไม่ตอบกลับ.*กำลังเชื่อมต่อใหม่อัตโนมัติ \(2\/6\)/);
  assert.equal(nodes['#connect'].disabled, true, 'still a session: the retry carries on');
});

test('while connected a refresh never moves to another tab', async () => {
  await boot({tabs: [tab(1)]});
  await submit();
  const ws = sockets.at(-1);
  ws.onopen();
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'sid1', secret: 'secret-key'})});
  await settle();
  tabList = [tab(9, {url: MARKER, active: true}), tab(1)];  // a better-looking tab appears
  calls.length = 0;
  await nodes['#refresh'].onclick();
  await settle();
  assert.deepEqual(new Set(calls.map(c => c.tabId)), new Set([1]), 'info and credit stay on the connected tab');
});

// Recovery of a pinned AiPASS tab that was closed, discarded or left the chat. Real Desktop users hit "Open de.aipass.net/chat first." forever.
const CHAT = 'https://de.aipass.net/chat';
const ok = {chat: async () => [{result: {text: 'ok'}}]};
async function live(options) {
  await boot(options);
  await submit();
  const ws = sockets.at(-1);
  ws.onopen();
  await ws.onmessage({data: JSON.stringify({pinned: null, sid: 'sid1', secret: 'secret-key'})});
  await settle();
  calls.length = 0;
  return ws;
}
const job = (ws, id = 'j1', model = 'mock') => ws.onmessage({data: JSON.stringify({id, model, prompt: 'hi'})});
const reply = (ws, id = 'j1') => ws.sent.findLast(m => m.id === id);
const chats = () => calls.filter(c => c.op === 'chat');
const remove = id => { tabList = tabList.filter(t => t.id !== id); };
// A bounded wait is a run of 500 ms steps: step it until the condition holds.
async function steps(done) { for (let i = 0; i < 40 && !done(); i++) { await settle(); const t = timers.findLast(x => x.live && x.ms === 500); if (t) { t.live = false; t.fn(); } } await settle(); }

test('a closed pinned tab is replaced by another valid chat tab before the job is sent; fresh models are read first', async () => {
  const ws = await live({tabs: [tab(1), tab(2, {url: CHAT + '/abc'})], behaviour: {1: ok, 2: ok}});
  remove(1);
  await job(ws);
  await settle();
  assert.deepEqual(calls.filter(c => c.op !== 'credit').map(c => [c.tabId, c.op]).slice(0, 2), [[2, 'info'], [2, 'chat']], 'models first, then the job');
  assert.deepEqual(reply(ws), {id: 'j1', text: 'ok'});
  assert.equal(created.length, 0, 'an existing chat tab is never joined by a new one');
});

test('a working pinned tab is not touched: no extra read, no query-based re-pick', async () => {
  const ws = await live({tabs: [tab(1, {active: true}), tab(2)], behaviour: {1: ok, 2: ok}});
  await job(ws);
  await settle();
  assert.deepEqual(chats().map(c => c.tabId), [1]);
  assert.equal(calls.filter(c => c.op === 'info' && c.tabId === 1).length, 1, 'only the usual refresh after the answer');
});

test('discarded, loading or off-chat pinned tabs count as unusable', async () => {
  for (const bad of [{discarded: true}, {status: 'loading'}, {url: 'https://de.aipass.net/settings'}]) {
    const ws = await live({tabs: [tab(1), tab(2)], behaviour: {1: ok, 2: ok}});
    tabList[0] = tab(1, bad);
    await job(ws);
    await settle();
    assert.deepEqual(chats().map(c => c.tabId), [2], JSON.stringify(bad));
  }
});

test('a foreground settings tab must not win over a replacement chat', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {2: ok, 3: ok}});
  remove(1);
  tabList.push(tab(2, {active: true, url: 'https://de.aipass.net/settings'}), tab(3));
  await job(ws);
  assert.deepEqual(chats().map(c => c.tabId), [3]);
});

test('cancellation while checking the pinned tab prevents submission', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {1: ok}});
  const pending = job(ws);
  await ws.onmessage({data: JSON.stringify({cancel: 'j1'})});
  await pending;
  assert.equal(chats().length, 0);
});

test('Desktop with no chat tab opens exactly one background chat tab, waits for it, then sends once', async () => {
  const ws = await live({desktop: true, tabs: [tab(1)], behaviour: {100: ok}});
  remove(1);
  job(ws);
  await settle();
  assert.deepEqual(created.map(t => [t.url, t.active]), [[CHAT, false]]);
  assert.equal(chats().length, 0, 'not sent while the new tab is loading');
  await steps(() => timers.some(t => t.live && t.ms === 500));
  tabList.find(t => t.id === 100).status = 'complete';
  await steps(() => reply(ws));
  assert.deepEqual(reply(ws), {id: 'j1', text: 'ok'});
  assert.deepEqual(chats().map(c => c.tabId), [100]);
  assert.equal(created.length, 1);
});

test('Desktop: a tab that never becomes ready ends in a bounded error, and the next message reuses it instead of opening more', async () => {
  const ws = await live({desktop: true, tabs: [tab(1)], behaviour: {100: ok}});
  remove(1);
  job(ws);
  await steps(() => reply(ws));
  assert.deepEqual(reply(ws), {id: 'j1', error: 'tab'});
  assert.equal(chats().length, 0);
  assert.equal(timers.filter(t => t.live && t.ms === 500).length, 0, 'no background loop is left running');
  job(ws, 'j2');
  await settle();
  assert.equal(created.length, 1, 'still the one tab');
  tabList.find(t => t.id === 100).status = 'complete';
  await steps(() => reply(ws, 'j2'));
  assert.deepEqual(reply(ws, 'j2'), {id: 'j2', text: 'ok'});
});

test('outside Desktop no tab is ever opened: the job fails with the missing-tab error and the next message may recover', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {1: ok, 2: ok}});
  remove(1);
  await job(ws);
  await settle();
  assert.deepEqual(reply(ws), {id: 'j1', error: 'tab'});
  assert.equal(created.length, 0);
  assert.match(nodes['#status'].textContent, /ไม่พบแท็บ AiPASS/);
  tabList.push(tab(2));
  await job(ws, 'j2');
  await settle();
  assert.deepEqual(reply(ws, 'j2'), {id: 'j2', text: 'ok'});
});

test('a model missing from the fresh list is reported without sending, and the list on the page is updated', async () => {
  const ws = await live({tabs: [tab(1), tab(2)], behaviour: {2: {info: async () => [{result: {models: ['other']}}]}}});
  remove(1);
  await job(ws);
  await settle();
  assert.deepEqual(reply(ws), {id: 'j1', error: 'model'});
  assert.equal(chats().length, 0);
  assert.deepEqual(nodes['#model'].options.map(o => o.value), ['other']);
});

test('a tab that closes mid-send is reported as uncertain, never replayed, and the next message recovers', async () => {
  const ws = await live({tabs: [tab(1), tab(2)], behaviour: {1: {chat: async () => { throw new Error('The tab was closed.'); }}, 2: ok}});
  await job(ws);
  await settle();
  assert.deepEqual(reply(ws), {id: 'j1', error: 'closed'});
  assert.match(nodes['#status'].textContent, /ไม่ส่งซ้ำ|ส่งงานไม่สำเร็จ/);
  assert.deepEqual(chats().map(c => c.tabId), [1], 'sent once, never to a second tab');
  remove(1);
  await settle();
  assert.equal(chats().length, 1, 'closing the tab afterwards does not resubmit it either');
  await job(ws, 'j2');
  await settle();
  assert.deepEqual(chats().map(c => c.tabId), [1, 2]);
  assert.deepEqual(reply(ws, 'j2'), {id: 'j2', text: 'ok'});
});

test('manual refresh recovers when the pinned tab is gone, but never moves a tab under a running job', async () => {
  let finish;
  const ws = await live({tabs: [tab(1), tab(2)], behaviour: {1: {chat: () => new Promise(resolve => { finish = resolve; })}}});
  job(ws);
  await settle();
  remove(1);
  calls.length = 0;
  await nodes['#refresh'].onclick();
  assert.deepEqual(new Set(calls.map(c => c.tabId)), new Set([1]), 'a job is running: the tab stays');
  finish([{result: {text: 'late'}}]);
  await settle();
  calls.length = 0;
  await nodes['#refresh'].onclick();
  await settle();
  assert.ok(calls.some(c => c.tabId === 2 && c.op === 'info'), 'no job: the dead tab is replaced');
  assert.equal(nodes['#refresh'].disabled, false);
});

test('manual refresh on Desktop with no chat tab opens one background tab; a second click does not open another', async () => {
  const ws = await live({desktop: true, tabs: [tab(1)]});
  remove(1);
  const first = nodes['#refresh'].onclick();
  const second = nodes['#refresh'].onclick();
  await steps(() => created.length);
  assert.equal(created.length, 1);
  tabList.find(t => t.id === 100).status = 'complete';
  await steps(() => !nodes['#refresh'].disabled);
  await Promise.all([first, second]);
  assert.equal(created.length, 1);
  assert.equal(nodes['#refresh'].disabled, false);
});

// Dia may freeze a background chat tab even though it is not discardable: a trivial probe tells, a real job never does.
const frozenUntilShown = id => ({ping: () => tabList.find(t => t.id === id).active ? [{result: {pong: true}}] : hang()});
async function pump(done, ms = 2500) {
  for (let i = 0; i < 40 && !done(); i++) { await settle(); const t = timers.findLast(x => x.live && x.ms === ms); if (t) { t.live = false; t.fn(); } }
  await settle();
}
// Fire whatever bounded wait is pending (probe, credit, info) until the condition holds.
async function drain(done) {
  for (let i = 0; i < 40 && !done(); i++) { await settle(); const t = timers.findLast(x => x.live && [2500, 6000, 10000].includes(x.ms)); if (t) { t.live = false; t.fn(); } }
  await settle();
}
const USER = 'https://example.com/work';
const activations = () => updates.filter(u => u.active === true).map(u => u.id);

test('a healthy tab costs one silent probe: no activation, background stays background, then the job is sent', async () => {
  const ws = await live({tabs: [tab(1), tab(5, {active: true, url: USER})], behaviour: {1: ok}});
  await job(ws);
  await settle();
  assert.deepEqual(pings.map(p => p.tabId), [1]);
  assert.deepEqual(updates, []);
  assert.deepEqual(reply(ws), {id: 'j1', text: 'ok'});
  assert.ok(jobs.find(j => j.op === 'chat').deadline > Date.now(), 'the page is told when to stop starting');
});

test('a frozen background chat is shown once, answers, the job is sent once, and the user\'s tab is put back', async () => {
  const ws = await live({tabs: [tab(1), tab(5, {active: true, url: USER})], behaviour: {1: {...ok, ...frozenUntilShown(1)}}});
  job(ws);
  await pump(() => reply(ws));
  assert.deepEqual(activations(), [1, 5], 'wake once, then give the tab back');
  assert.deepEqual(chats().map(c => c.tabId), [1]);
  assert.deepEqual(reply(ws), {id: 'j1', text: 'ok'});
  assert.equal(created.length, 0, 'never a second chat');
  assert.ok(pings.length >= 2 && calls.every(c => c.op !== 'chat' || pings.length >= 2), 'the job was never the probe');
});

test('a user who switched tabs while the chat was being woken is left where they went', async () => {
  let n = 0;
  const ping = () => ++n < 3 ? hang() : (tabList.forEach(t => { t.active = t.id === 6; }), [{result: {pong: true}}]);
  const ws = await live({tabs: [tab(1), tab(5, {active: true, url: USER}), tab(6, {url: USER})], behaviour: {1: {...ok, ping}}});
  job(ws);
  await pump(() => reply(ws));
  assert.deepEqual(activations(), [1], 'no restoring over the user\'s own choice');
  assert.deepEqual(reply(ws), {id: 'j1', text: 'ok'});
});

test('a chat that stays frozen fails fast and clearly, once woken once, with nothing sent and nothing closed or opened', async () => {
  const ws = await live({tabs: [tab(1), tab(5, {active: true, url: USER})], behaviour: {1: {...ok, ping: hang}}});
  job(ws);
  await pump(() => reply(ws));
  assert.deepEqual(reply(ws), {id: 'j1', error: 'tab'});
  assert.match(nodes['#status'].textContent, /ค้าง.*ไม่เสียเครดิต/);
  assert.equal(chats().length, 0);
  assert.deepEqual(activations(), [1, 5]);
  assert.equal(created.length, 0);
  assert.equal(timers.filter(t => t.live && t.ms === 2500).length, 0, 'no probe is left pending');
  job(ws, 'j2');  // a later message tries again from scratch: still single-flight, still one tab
  await pump(() => reply(ws, 'j2'));
  assert.deepEqual(reply(ws, 'j2'), {id: 'j2', error: 'tab'});
  assert.equal(created.length, 0);
});

test('a frozen chat that is already in front is not "woken": it just fails', async () => {
  const ws = await live({tabs: [tab(1, {active: true})], behaviour: {1: {...ok, ping: hang}}});
  job(ws);
  await pump(() => reply(ws));
  assert.deepEqual(reply(ws), {id: 'j1', error: 'tab'});
  assert.deepEqual(updates, []);
});

test('a job the page refuses because its deadline passed is a safe failure, never forwarded as "stale"', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {1: {chat: async () => [{result: {error: 'stale'}}]}}});
  await job(ws);
  await settle();
  assert.deepEqual(reply(ws), {id: 'j1', error: 'tab'});
  assert.match(nodes['#status'].textContent, /ค้าง/);
});

test('cancel (e.g. the 180 s timeout) clears the waiting label, lets the next job start, and a late answer changes nothing', async () => {
  let finish;
  const ws = await live({tabs: [tab(1)], behaviour: {1: {chat: () => new Promise(resolve => { finish = resolve; })}}});
  job(ws);
  await settle();
  assert.match(nodes['#status'].textContent, /กำลังรอคำตอบ/);
  await ws.onmessage({data: JSON.stringify({cancel: 'j1'})});
  assert.match(nodes['#status'].textContent, /ยกเลิก/);
  assert.doesNotMatch(nodes['#status'].textContent, /กำลังรอคำตอบ/);
  finish([{result: {text: 'late'}}]);
  await settle();
  assert.equal(reply(ws), undefined, 'a late answer is dropped');
  assert.match(nodes['#status'].textContent, /ยกเลิก/);
});

test('a credit read that times out wakes the tab once and reads again; a frozen one reports the timeout as before', async () => {
  let reads = 0, armed = false;
  const credit = () => !armed ? [{result: {}}] : ++reads === 1 ? hang() : [{result: {credits: {available: 5, limit: 10, decimals: 0}}}];
  const ws = await live({desktop: true, tabs: [tab(1), tab(5, {active: true, url: USER})], behaviour: {1: {...ok, ...frozenUntilShown(1)}}});
  armed = true;
  behave[1].credit = credit;
  ws.onmessage({data: JSON.stringify({op: 'credit', id: 'u1'})});
  await drain(() => reply(ws, 'u1'));
  assert.deepEqual(reply(ws, 'u1').credits, {available: 5, limit: 10, decimals: 0});
  assert.deepEqual(activations(), [1, 5]);
  assert.equal(reads, 2);
});

test('first pairing: a silent first tab is woken once and asked again before it is given up on', async () => {
  let asks = 0;
  const info = () => ++asks === 1 ? hang() : [MODELS];
  await boot({desktop: true, tabs: [tab(1), tab(5, {active: true, url: USER})], behaviour: {1: {...frozenUntilShown(1), info}}});
  let done = false;
  const pending = nodes['#refresh'].onclick().then(() => { done = true; });
  await drain(() => done);
  await pending;
  assert.deepEqual(activations(), [1, 5]);
  assert.equal(asks, 2);
  assert.deepEqual(nodes['#model'].options.map(o => o.value), ['mock', 'other']);
});

test('Dia reports complete and frozen together: activate before the first probe and ignore stale frozen snapshots', async () => {
  const t = tab(1, {frozen: true}), previous = tab(5, {active: true, url: USER});
  const ping = () => {
    assert.equal(t.active, true, 'a known frozen tab is woken without waiting for a script timeout');
    t.frozen = false;
    return [{result: {pong: true}}];
  };
  const ws = await live({desktop: true, tabs: [t, previous], behaviour: {1: {...ok, ping}}});
  assert.deepEqual(activations(), [1, 5]);
  await nodes['#refresh'].onclick();
  assert.deepEqual(activations(), [1, 5], 'a pairing snapshot must not steal focus on the next refresh');
  t.frozen = true;
  await job(ws);
  await settle();
  assert.deepEqual(activations(), [1, 5, 1, 5]);
  assert.equal(chats().length, 1);
  assert.equal(reply(ws).text, 'ok');
  t.frozen = true;
  await ws.onmessage({data: JSON.stringify({id: 'fresh-credit', op: 'credit'})});
  assert.deepEqual(activations(), [1, 5, 1, 5, 1, 5]);
  assert.equal(chats().length, 1);
});

// v0.4.4: the last model that really answered, shown above the selector and kept as {model, at} only.
const shown = () => nodes['#last'].textContent;
const local = at => new Date(at).toLocaleString('th-TH', {dateStyle: 'medium', timeStyle: 'medium'});

test('last used model: empty state first, then the job model (not the selector) with local time, stored as {model, at} only', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {1: ok}});
  assert.match(shown(), /ยังไม่มีประวัติ/);
  assert.equal(stored.lastUsed, undefined);
  nodes['#model'].value = 'mock';  // the dropdown choice is not what gets recorded
  const before = Date.now();
  await job(ws, 'j1', 'other');
  await settle();
  const {model, at} = stored.lastUsed;
  assert.deepEqual(Object.keys(stored.lastUsed).sort(), ['at', 'model']);
  assert.equal(model, 'other');
  assert.ok(at >= before && at <= Date.now());
  assert.equal(shown(), 'other\n' + local(at));
  assert.equal(nodes['#model'].value, 'mock', 'display only: the selector is untouched');
});

test('last used model: failures, cancels, credit reads and the default pick record nothing', async () => {
  const ws = await live({tabs: [tab(1)], behaviour: {1: {chat: async () => [{result: {error: 'limit'}}]}}});
  await job(ws);
  await settle();
  assert.match(shown(), /ยังไม่มีประวัติ/);
  behave = {1: {chat: ok.chat}};
  const pending = job(ws, 'j2');
  await ws.onmessage({data: JSON.stringify({cancel: 'j2'})});
  await pending;
  await ws.onmessage({data: JSON.stringify({op: 'credit', id: 'c1'})});
  await settle();
  assert.match(shown(), /ยังไม่มีประวัติ/);
  assert.equal(stored.lastUsed, undefined);
});

test('last used model: survives a reload, bad stored values are ignored, and an answer racing the read wins', async () => {
  await boot({tabs: [tab(1)], saved: {lastUsed: {model: 'old', at: 1766200000000}}});
  assert.equal(shown(), 'old\n' + local(1766200000000));
  for (const bad of [{model: 'x'}, {model: '', at: 5}, {model: 'x', at: 'now'}, 'old', null]) {
    await boot({tabs: [tab(1)], saved: {lastUsed: bad}});
    assert.match(shown(), /ยังไม่มีประวัติ/, JSON.stringify(bad));
  }
  const real = chrome.storage.local.get;
  let release;
  chrome.storage.local.get = key => key === 'lastUsed' ? new Promise(resolve => { release = () => resolve({lastUsed: {model: 'old', at: 1}}); }) : real(key);
  try {
    const ws = await live({tabs: [tab(1)], behaviour: {1: ok}});
    await job(ws, 'j1', 'other');
    await settle();
    release();
    await settle();
    assert.match(shown(), /^other\n/, 'a stored value older than this session\'s answer never replaces it');
  } finally { chrome.storage.local.get = real; }
});
