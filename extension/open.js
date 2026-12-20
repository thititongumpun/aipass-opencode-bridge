// One Desktop connect page (connect.html#desktop), shared by the toolbar icon and the "OpenCode AiPASS" shortcut marker.
// The page is found again from chrome.tabs / storage.session on every event, so a restarted service worker and two clicks
// at once still give exactly one page. Only the explicit icon click may focus it; nothing here navigates or reloads a tab.
const MARKER = /^https:\/\/de\.aipass\.net\/chat#opencode-aipass$/, CHAT = /^https:\/\/de\.aipass\.net\/chat(?:[/?#]|$)/;
const PAGE = chrome.runtime.getURL('connect.html'), SITE = 'https://de.aipass.net/*', FRESH_MS = 15000;
let queue = Promise.resolve();
const fresh = new Map();  // tab id -> creation time, to tell a launcher's brand-new marker tab from an old one

// Only a toolbar click may start Windows. Keep the page usable on machines without the optional host.
let starting;
async function startDesktopFromIcon() {
  return starting ??= chrome.runtime.sendNativeMessage('net.aipass.opencode_desktop', {action: 'open'})
    .finally(() => { starting = null; });
}

const enqueue = job => (queue = queue.then(job).catch(() => {}));  // one at a time, in order
const usable = t => !!t && !t.discarded && (t.status ?? 'complete') === 'complete' && CHAT.test(t.url ?? '');
const isPage = t => { const url = t?.url || t?.pendingUrl || ''; return url.startsWith(PAGE) && url.endsWith('#desktop'); };
const noSleep = id => Promise.resolve().then(() => chrome.tabs.update(id, {autoDiscardable: false})).catch(() => {});
// null: no page is listening; otherwise its answer, {pinned: the AiPASS tab it is working through, or null}
const ask = message => chrome.runtime.sendMessage(message).then(answer => answer ?? {}, () => null);

async function page() {
  const {page: id} = await chrome.storage.session.get('page').catch(() => ({}));
  const known = id === undefined ? null : await chrome.tabs.get(id).catch(() => null);
  return isPage(known) ? known : (await chrome.tabs.query({url: PAGE + '*'}).catch(() => [])).find(isPage);
}

async function openDesktop(explicit) {
  const found = await page();
  const answer = await ask({desktop: 'start', explicit});
  if (found) {
    noSleep(found.id);
    if (explicit) {
      await chrome.tabs.update(found.id, {active: true});
      await chrome.windows.update(found.windowId, {focused: true});
    }
    return;
  }
  if (answer) return;  // a page we cannot see answered: it is the one
  const {id} = await chrome.tabs.create({url: PAGE + '#desktop', active: explicit});
  await chrome.storage.session.set({page: id});
  noSleep(id);
}

// A repeated shortcut opens one more marker chat tab. Close it only when it was just created, a usable chat already
// exists elsewhere, and the page is not working through it. Never an old tab, never the user's other chats.
async function dedupe(tab) {
  if (!MARKER.test(tab.url ?? '') || tab.pinned || Date.now() - (fresh.get(tab.id) ?? 0) > FRESH_MS) return;
  if (!(await chrome.tabs.query({url: SITE})).some(t => t.id !== tab.id && usable(t))) return;
  if ((await ask({desktop: 'peek'}))?.pinned === tab.id) return;
  const now = await chrome.tabs.get(tab.id).catch(() => null);
  if (!now || now.pinned || !MARKER.test(now.pendingUrl || now.url || '')) return;
  await chrome.tabs.remove(tab.id).catch(() => {});
}

chrome.action.onClicked.addListener(() => {
  Promise.resolve().then(startDesktopFromIcon).catch(() => {});
  enqueue(() => openDesktop(true));
});
chrome.tabs.onCreated.addListener(tab => {
  for (const [id, at] of fresh) if (Date.now() - at > FRESH_MS) fresh.delete(id);
  fresh.set(tab.id, Date.now());
});
chrome.tabs.onRemoved.addListener(id => { fresh.delete(id); });
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (MARKER.test(change.url ?? '') || (change.status === 'complete' && MARKER.test(tab.url ?? '')))
    enqueue(async () => { await dedupe(tab); await openDesktop(false); });
});
