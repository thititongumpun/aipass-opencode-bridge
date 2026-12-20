import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

// Service worker: toolbar icon and launcher marker share one Desktop connect page; only the icon may focus or cold-start.
const MARKER = 'https://de.aipass.net/chat#opencode-aipass';
const EXT = 'chrome-extension://' + 'a'.repeat(32) + '/';
const PAGE = EXT + 'connect.html#desktop';
const source = readFileSync(new URL('../extension/open.js', import.meta.url), 'utf8');
let tabList, session, messages, updates, removed, windowsFocused, created, pageAnswer, hooks, nextId, generation = 0;
const settle = () => new Promise(resolve => setTimeout(resolve, 20));
const match = (pattern, url) => pattern.endsWith('*') ? (url ?? '').startsWith(pattern.slice(0, -1)) : url === pattern;
const listener = name => ({addListener: fn => { hooks[name] = fn; }});

function install() {
  hooks = {}; tabList = []; session = {}; messages = []; updates = []; removed = []; windowsFocused = []; created = []; nextId = 100;
  pageAnswer = null;  // null: no page listening
  globalThis.starts = []; globalThis.startFails = false;
}
globalThis.chrome = {
  action: {onClicked: listener('click')},
  runtime: {
    sendNativeMessage: async (name, message) => {
      starts.push([name, message]);
      if (globalThis.startFails) throw new Error('no host');
      return {ok: true};
    },
    getURL: path => EXT + path,
    sendMessage: async message => { messages.push(message); if (!pageAnswer) throw new Error('no receiver'); return pageAnswer(message); },
  },
  storage: {session: {get: async key => ({[key]: session[key]}), set: async values => Object.assign(session, values)}},
  windows: {update: async (id, props) => { windowsFocused.push([id, props]); }},
  tabs: {
    onCreated: listener('created'), onUpdated: listener('updated'), onRemoved: listener('removed'),
    query: async ({url}) => tabList.filter(t => match(url, t.url)).map(t => ({...t})),
    get: async id => { const t = tabList.find(x => x.id === id); if (!t) throw new Error('No tab'); return {...t}; },
    create: async ({url, active}) => { const t = {id: nextId++, url, active, windowId: 7, status: 'complete'}; created.push({url, active}); tabList.push(t); return {...t}; },
    update: async (id, props) => { assert.ok(!('url' in props), 'never navigate a tab'); updates.push({id, ...props}); },
    remove: async id => { if (!tabList.some(t => t.id === id)) throw new Error('No tab'); removed.push(id); tabList = tabList.filter(t => t.id !== id); },
    reload: () => assert.fail('never reload a tab'),
  },
};
// Each boot is a fresh service worker (module state gone) over the same browser (tabs, session storage).
async function boot() { hooks = {}; await import('data:text/javascript,' + encodeURIComponent(source + `\n//${++generation}`)); }
const chat = (id, extra = {}) => ({id, url: 'https://de.aipass.net/chat', status: 'complete', discarded: false, ...extra});
const openMarker = (id, extra = {}) => {  // the launcher's new tab: created, then its url and load events
  const tab = chat(id, {url: MARKER, ...extra});
  tabList.push(tab);
  hooks.created({id});
  hooks.updated(id, {status: 'loading', url: MARKER}, tab);
  hooks.updated(id, {status: 'complete'}, tab);
};
const pages = () => tabList.filter(t => t.url?.startsWith(EXT));

test('one marker load opens the desktop page once, in the background, kept awake, without starting Windows', async () => {
  install(); await boot();
  openMarker(1);
  await settle();
  assert.deepEqual(created, [{url: PAGE, active: false}]);
  assert.ok(updates.length && updates.every(u => u.id === 100 && u.autoDiscardable === false && Object.keys(u).length === 2), 'only the keep-awake flag is set');
  assert.equal(starts.length, 0, 'the shortcut never runs the icon cold start');
  assert.deepEqual(windowsFocused, []);
  assert.equal(removed.length, 0, 'the first marker tab is the only chat: kept');
});

test('a relaunch only pings the open page, never focuses it, even when it is found only through the tab list', async () => {
  pageAnswer = () => ({pinned: null});
  openMarker(2, {url: MARKER});
  tabList.find(t => t.id === 2).url = MARKER;
  await settle();
  assert.equal(created.length, 1);
  assert.ok(messages.some(m => m.desktop === 'start' && !m.explicit));
  assert.deepEqual(windowsFocused, []);
  assert.ok(updates.every(u => !u.active), 'no tab is activated');
});

test('a restarted service worker finds the same page; a page nobody answers for is still found by tab or storage', async () => {
  const before = created.length;
  await boot();  // new worker, same browser
  pageAnswer = null;
  hooks.updated(3, {status: 'complete'}, {url: MARKER, id: 3});
  await settle();
  assert.equal(created.length, before);
  session = {};  // storage.session lost too: the tab list is enough
  hooks.updated(3, {status: 'complete'}, {url: MARKER, id: 3});
  await settle();
  assert.equal(created.length, before);
});

test('the icon opens and shows the same page once, starts Windows, and survives a failing start', async () => {
  install(); await boot();
  hooks.click(); hooks.click(); hooks.click();  // concurrent clicks
  await settle();
  assert.deepEqual(created, [{url: PAGE, active: true}], 'one page, shown');
  assert.deepEqual(starts, [['net.aipass.opencode_desktop', {action: 'open'}]], 'rapid clicks share one native launch');
  assert.ok(messages.every(m => m.desktop === 'start'));
  assert.equal(messages.at(-1).explicit, true);
  pageAnswer = () => ({pinned: null});
  globalThis.startFails = true;
  hooks.click();
  await settle();
  assert.equal(created.length, 1, 'a failing cold start changes nothing else');
  assert.ok(updates.filter(u => u.active).length >= 1 && updates.filter(u => u.active).every(u => u.id === 100), 'only the one page is shown, by a click');
  assert.deepEqual(windowsFocused.at(-1), [7, {focused: true}]);
});

test('the icon and the marker race: still one page', async () => {
  install(); await boot();
  hooks.click();
  openMarker(1);
  hooks.click();
  openMarker(2);
  await settle();
  assert.equal(pages().length, 1);
});

test('a repeated marker tab is closed only when it is new, another usable chat exists and the page does not use it', async () => {
  install(); await boot();
  pageAnswer = () => ({pinned: 10});
  tabList.push(chat(10, {url: MARKER}));  // the first launcher tab, old, in use
  const mine = tabList.find(t => t.id === 10);
  openMarker(11);
  await settle();
  assert.deepEqual(removed, [11], 'the new duplicate goes');
  assert.equal(tabList.includes(mine), true, 'the chat in use stays');

  pageAnswer = () => ({pinned: 12});
  openMarker(12);
  await settle();
  assert.deepEqual(removed, [11], 'a tab the page works through is never closed');

  pageAnswer = () => ({pinned: null});
  hooks.updated(10, {status: 'complete'}, mine);  // not created in this worker's last 15 s: an old tab
  await settle();
  assert.equal(removed.includes(10), false, 'an old tab is never closed');
});

test('no dedupe without another usable chat, for the user\'s plain chats, or while the other one still loads', async () => {
  install(); await boot();
  pageAnswer = () => ({pinned: null});
  openMarker(1);
  await settle();
  assert.deepEqual(removed, [], 'alone');
  tabList.push(chat(2, {status: 'loading'}), chat(3, {discarded: true}), chat(4, {url: 'https://de.aipass.net/settings'}));
  openMarker(5);
  await settle();
  assert.equal(removed.includes(5), true, 'tab 1 is usable, so the new one goes');
  removed.length = 0;
  tabList = tabList.filter(t => t.id !== 1);
  openMarker(6);
  await settle();
  assert.deepEqual(removed, [], 'loading, discarded or non-chat tabs do not count as an existing chat');
  hooks.created({id: 20});
  hooks.updated(20, {url: 'https://de.aipass.net/chat'}, chat(20));
  await settle();
  assert.deepEqual(removed, [], 'the user\'s own chat is not the marker');
});

test('other pages and other hashes are ignored', async () => {
  install(); await boot();
  for (const url of ['https://de.aipass.net/chat', 'https://de.aipass.net/chat#other', 'https://evil.example/chat#opencode-aipass',
                     'https://de.aipass.net/chat#opencode-aipass-x']) {
    hooks.updated(5, {url}, {url});
    hooks.updated(5, {status: 'complete'}, {url});
  }
  await settle();
  assert.equal(created.length, 0);
  assert.equal(starts.length, 0);
});
