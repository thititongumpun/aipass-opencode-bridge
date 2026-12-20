import test from 'node:test';
import assert from 'node:assert/strict';
import { inPage } from '../extension/aipass-page.mjs';
import { pool } from './testpool.mjs';

const job = { id: "turn1", model: "mock", prompt: "อ่านไฟล์", op: "chat" };

function mockTab(t, frames) {
  globalThis.window = { location: { origin: 'https://de.aipass.net' } };
  const urls = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    urls.push(url);
    if (url.startsWith('/loaders/list-models')) return new Response(
      '[{"_1":2,"_3":4},"providerName","mockProvider","id","mock"]');
    if (url === '/chat.data') return new Response('[{"_1":2},"conversationId","temporary"]');
    assert.equal(url, '/actions/send-message/temporary');
    const data = JSON.parse(options.body);
    assert.equal(data.modelId, 'mock');
    assert.equal(data.isTemporary, true);
    assert.deepEqual(data.messages[0].parts, [{type:'text',text:job.prompt}]);
    return new Response(frames);
  });
  return urls;
}

test('temporary text chat without a PDF, collected from SSE', async t => {
  const urls = mockTab(t, 'data: {"type":"text-delta","delta":"สวัสดี"}\r\n\r\ndata: [DONE]\n\n');
  assert.deepEqual(await inPage(job), { text: "สวัสดี" });
  assert.equal(urls.length, 3);
});

test('never turns a truncated stream into a completed command', async t => {
  mockTab(t, 'data: {"type":"text-delta","delta":"partial"}\n\n');
  assert.equal((await inPage(job)).error, "failed");
});

test('never sends a job after navigation away from AiPASS', async t => {
  const urls = mockTab(t, '');
  window.location.origin = "https://elsewhere.example";
  assert.equal((await inPage(job)).error, "tab");
  assert.equal(urls.length, 0);
});

function mockInfo(t, models, quota) {
  globalThis.window = { location: { origin: 'https://de.aipass.net' } };
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.startsWith('/loaders/list-models')) return new Response(pool(models));
    assert.equal(url, '/loaders/get-usage-quota');
    return typeof quota === 'number' ? new Response('{}', { status: quota }) : new Response(quota);
  });
}

const info = { id: 'info1', op: 'info' }, quotaJob = { id: 'credit1', op: 'credit' };
const chat = id => ({ id, providerName: 'p' });

test('info lists selectable chat models only and never touches the quota; credit scales by the decimals', async t => {
  mockInfo(t, [chat('DeepSeek-V4-Flash'), chat('gpt-image-1'), chat('veo-3'), { id: 'off', providerName: 'p', ready: false },
    chat('bad id'), chat('extension'), chat('DeepSeek-V4-Flash'), { modelId: 'Other', provider: 'p' }],
  JSON.stringify({ creditStatus: { credits: { available: 12345, limit: 100000 }, creditsDecimals: 2 } }));
  assert.deepEqual(await inPage(info), { models: ['DeepSeek-V4-Flash', 'Other'] });
  assert.deepEqual(await inPage(quotaJob), { credits: { available: 123.45, limit: 1000, decimals: 2 } });
});

test('credit is its own read: it never fetches the model list', async t => {
  globalThis.window = { location: { origin: 'https://de.aipass.net' } };
  const urls = [];
  t.mock.method(globalThis, 'fetch', async url => {
    urls.push(url);
    return new Response(JSON.stringify({ creditStatus: { credits: { available: 5, limit: 10 } } }));
  });
  assert.deepEqual(await inPage(quotaJob), { credits: { available: 5, limit: 10, decimals: 0 } });
  assert.deepEqual(urls, ['/loaders/get-usage-quota']);
});

test('zero credit stays visible; missing, broken or empty quota is just unavailable', async t => {
  const quota = (available, limit, creditsDecimals) => JSON.stringify({ creditStatus: { credits: { available, limit }, creditsDecimals } });
  for (const [body, credits] of [
    [quota(0, 500, 0), { available: 0, limit: 500, decimals: 0 }],
    [quota(123456789, 1000000000, 8), { available: 1.23456789, limit: 10, decimals: 8 }],
    [quota(1, 10, 20), { available: 1e-20, limit: 1e-19, decimals: 20 }],
    [quota(5, 10, undefined), { available: 5, limit: 10, decimals: 0 }],
    [quota('12345', '100000', '2'), { available: 123.45, limit: 1000, decimals: 2 }],
    ...[21, 99, -3, 1.5, 'x', '', true, []].map(d => [quota(5, 10, d), null]),
    ...['', 'x', true, [], null, 'Infinity', -1].map(v => [quota(v, 10, 2), null]),
    ...['', 'x', true, [], null, 'Infinity', 0, -1].map(v => [quota(5, v, 2), null]),
    ['{"creditStatus":{"credits":{"available":1e999,"limit":10}}}', null],
    ['{"creditStatus":{"credits":{"available":5,"limit":1e999}}}', null],
    [quota(undefined, 10, 2), null],
    ['{}', null], ['not json', null], [500, null]]) {
    mockInfo(t, [chat('mock')], body);
    assert.deepEqual(await inPage(quotaJob), { credits }, String(body));
    t.mock.restoreAll();
  }
});

test('info without any selectable model is signed-out', async t => {
  mockInfo(t, [chat('seedream-4')], 500);
  assert.deepEqual(await inPage(info), { error: 'signed-out' });
});

test('a chat job cannot use a model that is not a selectable chat model', async t => {
  mockInfo(t, [chat('mock'), chat('gpt-image-1')], 500);
  assert.equal((await inPage({ ...job, model: 'gpt-image-1' })).error, 'model');
});

// A reply the test releases piece by piece: what the page does between two network chunks is what matters.
function liveTab(t, models = ['mock']) {
  globalThis.window = { location: { origin: 'https://de.aipass.net' } };
  const urls = [], posts = [];
  let body;  // the controller of the newest reply
  t.mock.method(globalThis, 'fetch', async url => {
    urls.push(url);
    if (url.startsWith('/loaders/list-models')) return new Response(pool(models.map(chat)));
    if (url === '/chat.data') return new Response('[{"_1":2},"conversationId","temporary"]');
    return new Response(new ReadableStream({ start(controller) { body = controller; } }));
  });
  const port = { postMessage: m => posts.push(m), disconnect() { posts.push('disconnect'); } };
  globalThis.chrome = { runtime: { connect: options => (posts.push(options), port) } };
  t.after(() => { delete globalThis.chrome; });
  const send = text => body.enqueue(new TextEncoder().encode(text));
  const delta = text => `data: ${JSON.stringify({ type: 'text-delta', delta: text })}\n\n`;
  return { urls, posts, send, delta, end: () => body.close() };
}
const settle = () => new Promise(resolve => setTimeout(resolve, 20));

test('a streaming job posts each piece of text as it arrives, in order, before the reply is complete', async t => {
  const tab = liveTab(t);
  const result = inPage({ ...job, stream: true });
  await settle();
  assert.deepEqual(tab.posts, [{ name: 'opencode-delta' }]);
  tab.send(tab.delta('ส') + tab.delta('วัสดี'));  // one network chunk with two frames: one post
  await settle();
  assert.deepEqual(tab.posts.at(-1), { id: 'turn1', n: 0, text: 'สวัสดี' });
  tab.send(tab.delta(' ครับ'));
  await settle();
  assert.deepEqual(tab.posts.at(-1), { id: 'turn1', n: 1, text: ' ครับ' });
  tab.send('data: [DONE]\n\n');
  assert.deepEqual(await result, { text: 'สวัสดี ครับ' });  // the return value stays the authority
  assert.equal(tab.posts.at(-1), 'disconnect');
});

test('without the stream flag, or without a port, nothing is posted and the result is the same', async t => {
  const tab = liveTab(t);
  const plain = inPage(job);
  await settle();
  tab.send(tab.delta('ก') + 'data: [DONE]\n\n');
  assert.deepEqual(await plain, { text: 'ก' });
  assert.deepEqual(tab.posts, []);
  const blind = liveTab(t);
  globalThis.chrome = { runtime: { connect() { throw new Error('no extension context'); } } };
  const result = inPage({ ...job, id: 'turn2', stream: true });
  await settle();
  blind.send(blind.delta('ข') + 'data: [DONE]\n\n');
  assert.deepEqual(await result, { text: 'ข' });
});

test('a turn trusts a model list read in the last minute, but never for a model the list lacks', async t => {
  const tab = liveTab(t, ['mock', 'other']);
  let clock = 1000;
  t.mock.method(Date, 'now', () => clock);
  const turn = async (id, model = 'mock') => {
    const done = inPage({ ...job, id, model });
    await settle();
    if (!tab.urls.at(-1).startsWith('/actions/send-message')) return done;
    tab.send(tab.delta('ก') + 'data: [DONE]\n\n');
    return done;
  };
  assert.deepEqual(await inPage({ id: 'i', op: 'info' }), { models: ['mock', 'other'] });
  assert.equal((await turn('c1')).text, 'ก');
  assert.deepEqual(tab.urls.slice(1), ['/chat.data', '/actions/send-message/temporary']);  // no second listing
  clock += 61000;  // too old: listed again before the turn
  tab.urls.length = 0;
  assert.equal((await turn('c2')).text, 'ก');
  assert.equal(tab.urls.filter(u => u.startsWith('/loaders/list-models')).length, 1);
  tab.urls.length = 0;
  assert.deepEqual(await turn('c3', 'gone'), { error: 'model' });  // fresh list, model not on it: asked of the account again
  assert.deepEqual(tab.urls.map(u => u.split('?')[0]), ['/loaders/list-models.data']);
});

test('ping is a pure liveness answer: no network, no job state', async t => {
  const urls = mockTab(t, '');
  assert.deepEqual(await inPage({op: 'ping', id: 'p1'}), {pong: true});
  assert.deepEqual(urls, []);
  assert.equal(window.__openCodeJobs?.size ?? 0, 0);
});

test('a chat job whose deadline passed while the tab was frozen never starts: nothing is fetched', async t => {
  const urls = mockTab(t, '');
  assert.deepEqual(await inPage({...job, deadline: Date.now() - 1}), {error: 'stale'});
  assert.deepEqual(urls, []);
});

test('a deadline that passes before the send stops the job after the chat was created but before anything is submitted', async t => {
  const urls = [];
  t.mock.method(globalThis, 'fetch', async url => {
    urls.push(url);
    if (url.startsWith('/loaders/list-models')) return new Response('[{"_1":2,"_3":4},"providerName","mockProvider","id","mock"]');
    await new Promise(resolve => setTimeout(resolve, 60));  // the page was slow (or froze) while creating the chat
    return new Response('[{"_1":2},"conversationId","temporary"]');
  });
  globalThis.window = {location: {origin: 'https://de.aipass.net'}};
  assert.deepEqual(await inPage({...job, deadline: Date.now() + 30}), {error: 'stale'});
  assert.ok(!urls.some(u => u.startsWith('/actions/send-message')), 'the message was never sent');
});

test('a chat job inside its deadline is unchanged', async t => {
  mockTab(t, 'data: {"type":"text-delta","delta":"ok"}\n\ndata: {"type":"finish"}\n\n');
  assert.deepEqual(await inPage({...job, deadline: Date.now() + 30000}), {text: 'ok'});
});
