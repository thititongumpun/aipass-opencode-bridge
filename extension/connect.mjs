import {inPage} from './aipass-page.mjs';

const $ = selector => document.querySelector(selector);
const form = $('form'), status = $('#status'), connect = $('#connect'), stop = $('#stop'), code = $('#code'),
  select = $('#model'), last = $('#last'), credit = $('#credit'), refreshButton = $('#refresh'), remember = $('#remember'), forget = $('#forget'),
  dot = $('#dot'), badge = $('#badge'), modeVal = $('#mode-val'), modelCount = $('#model-count'), pairDetails = $('#pair-details');
// #desktop: the dedicated bridge of the "OpenCode AiPASS" shortcut. Own port; resume identity kept only if the user ticks remember.
const desktop = globalThis.location?.hash === '#desktop', PORT = desktop ? 47837 : 47836, TRUST = 'desktopTrust';
const syncUi = (state, label) => {
  if (dot) dot.dataset.state = state;
  if (badge) { badge.dataset.state = state; badge.textContent = label; }
  if (modeVal) modeVal.textContent = desktop ? 'Desktop' : 'Terminal';
  if (pairDetails && typeof pairDetails.open === 'boolean') pairDetails.open = state !== 'ok';
};
syncUi('warn', 'WAITING');
const FALLBACK = 'DeepSeek-V4-Flash';
// Last answered job, for display only: {model, at: epoch ms}. Never the prompt, the reply or credit; the selector ignores it.
const LAST = 'lastUsed';
let used = null;
const showUsed = () => { last.textContent = used ? used.model + '\n' + new Date(used.at).toLocaleString('th-TH', {dateStyle: 'medium', timeStyle: 'medium'}) :
  'ยังไม่มีประวัติ · ชื่อโมเดลจะแสดงเมื่อได้รับคำตอบแรก'; };
showUsed();
// A job that answers before this read returns is newer than the stored value and wins.
Promise.resolve(chrome.storage.local.get(LAST)).then(({[LAST]: v}) => {
  if (typeof v?.model === 'string' && v.model && v.at > 0 && Number.isFinite(v.at) && !(used?.at >= v.at)) { used = {model: v.model, at: v.at}; showUsed(); }
}).catch(() => {});
let socket, tab, current, live = false, sent = '', pinned = null, version = 0, count = 0, streamed = false;
// Resume identity of this pairing: memory only, never stored and never the pair code. The secret is not sent again.
let session = null, attempt = 0, timer = null, guard = null;
const DELAYS = [1000, 2000, 4000, 8000, 16000, 30000];
// Every wait is bounded from this side: a frozen tab or a silent socket must never leave the page stuck.
const TAB_MS = 10000, CREDIT_MS = 6000, OPEN_MS = 8000, SHAKE_MS = 10000, TRIES = 3, PING_MS = 2500, START_MS = 30000, WAIT_STEP_MS = 500, WAIT_STEPS = 30;
const SITE = 'https://de.aipass.net/*', CHAT_URL = 'https://de.aipass.net/chat';
const MARKER = /^https:\/\/de\.aipass\.net\/chat#opencode-aipass$/, CHAT = /^https:\/\/de\.aipass\.net\/chat(?:[/?#]|$)/;
const ISSUES = {
  missing: 'ไม่พบแท็บ AiPASS · เปิด https://de.aipass.net/chat ในเบราว์เซอร์นี้ (โหมด Desktop: เปิดทางลัด “OpenCode AiPASS” อีกครั้ง) แล้วลองใหม่',
  idle: 'แท็บ AiPASS ยังโหลดไม่เสร็จหรือถูกพักไว้ · คลิกแท็บนั้นให้เห็นหน้าแชต แล้วลองใหม่',
  'signed-out': 'ยังไม่ได้เข้าสู่ระบบ AiPASS · เข้าสู่ระบบในแท็บแชต แล้วลองใหม่',
  timeout: 'แท็บ AiPASS ไม่ตอบสนอง (อาจค้างหรือถูกพัก) · กด F5 ที่แท็บแชต AiPASS หรือปิดแท็บ AiPASS เก่าที่ค้างให้เหลือแท็บเดียว แล้วลองใหม่',
  permission: 'ส่วนขยายไม่มีสิทธิ์อ่านแท็บ de.aipass.net · เปิด chrome://extensions → AiPASS for OpenCode → สิทธิ์เข้าถึงเว็บไซต์ แล้วอนุญาต de.aipass.net',
  limit: 'AiPASS ตอบว่าเกินจำนวนครั้งหรือโควต้า (429) · รอสักครู่แล้วลองใหม่',
  closed: 'แท็บ AiPASS ถูกปิดหรือหยุดตอบระหว่างส่ง · ไม่ทราบว่าข้อความถึง AiPASS แล้วหรือไม่ จึงไม่ส่งซ้ำ · ส่งข้อความใหม่ได้ ส่วนขยายจะกู้แท็บให้เอง',
  frozen: 'แท็บแชต AiPASS ค้าง (เบราว์เซอร์อาจพักแท็บพื้นหลัง) · ลองปลุกแล้วยังไม่ตอบ จึงยังไม่ได้ส่งข้อความและไม่เสียเครดิต · คลิกแท็บแชต AiPASS หรือกด F5 หนึ่งครั้ง แล้วส่งใหม่',
  failed: 'อ่านรายชื่อโมเดลจากแท็บ AiPASS ไม่สำเร็จ · รีเฟรชแท็บแชต AiPASS แล้วลองใหม่',
};
const classify = error => /^timeout$/.test(error?.message) ? 'timeout' : /permission|cannot access/i.test(error?.message) ? 'permission' :
  /no tab|closed/i.test(error?.message) ? 'missing' : 'failed';
const stage = (n, text) => { status.textContent = `ขั้นที่ ${n}/3 · ${text}`; };
const within = (promise, ms) => new Promise((resolve, reject) => {
  const id = setTimeout(() => reject(new Error('timeout')), ms);
  promise.then(resolve, reject).finally(() => clearTimeout(id));
});
const importKey = secret => crypto.subtle.importKey('raw', new TextEncoder().encode(secret),
  {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
const hex = buffer => [...new Uint8Array(buffer)].map(b => b.toString(16).padStart(2, '0')).join('');
const sign = (key, role, first, second) => crypto.subtle.sign('HMAC', key,
  new TextEncoder().encode(`${role}|${first}|${second}`)).then(hex);

async function run(job, tabId = tab.id, ms = 0) {
  const call = chrome.scripting.executeScript({target: {tabId}, func: inPage, args: [job], world: 'ISOLATED'});
  const [response] = await (ms ? within(call, ms) : call);
  return response?.result ?? {error:'failed'};
}

// Liveness probe: a trivial script, no network, no state. Chrome never runs it in a frozen tab, so a timeout means frozen.
const ping = tabId => run({op:'ping', id: crypto.randomUUID()}, tabId, PING_MS).then(r => r.pong === true, () => false);
const front = async windowId => (await chrome.tabs.query({active: true, windowId}).catch(() => [])).find(t => t.active);
// Is this tab answering? If not, show it once (the only thing that thaws it), probe again, and give the user's tab back
// unless they have switched on their own meanwhile. Never closes or reloads, and never carries a real job.
async function awake(id, frozen = false) {
  if (!frozen && await ping(id)) return true;
  const t = await chrome.tabs.get(id).catch(() => null);
  if (!t || !CHAT.test(t.url ?? '')) return false;
  if (t.active) return frozen && ping(id);
  const before = await front(t.windowId);
  try {
    await chrome.tabs.update(id, {active: true});
    return await ping(id) || await ping(id);
  } catch {
    return false;
  } finally {
    if (before && (await front(t.windowId))?.id === id) await Promise.resolve().then(() => chrome.tabs.update(before.id, {active: true})).catch(() => {});
  }
}
// The credit read is idempotent: if it times out, wake the tab once and read again.
async function readCreditOf(tabId, id) {
  // Dia reports a frozen tab as fully loaded. Wake it before the bridge's eight-second credit timeout.
  const target = desktop && await chrome.tabs.get(tabId).catch(() => null);
  if (target?.frozen && !await awake(tabId, true)) throw new Error('timeout');
  try {
    return await run({op:'credit', id}, tabId, CREDIT_MS);
  } catch (error) {
    if (!desktop || classify(error) !== 'timeout' || !await awake(tabId)) throw error;
    return run({op:'credit', id: crypto.randomUUID()}, tabId, CREDIT_MS);
  }
}

// A pinned tab is trusted only while chrome.tabs still says it is a loaded, awake AiPASS chat.
const usable = t => !!t && !t.discarded && (t.status ?? 'complete') === 'complete' && CHAT.test(t.url ?? '');
const alive = async () => !!tab && usable(await chrome.tabs.get(tab.id).catch(() => null));
const usableTabs = async () => (await chrome.tabs.query({url: SITE})).filter(usable);
let spawned = null, spawning = null;  // spawned: the one chat tab this page opened; reused, never piled up
// Desktop: the chat tab we work through must not be put to sleep by Chrome (that is what strands a running session).
const noSleep = id => desktop && Promise.resolve().then(() => chrome.tabs.update(id, {autoDiscardable: false})).catch(() => {});
const AIPASS = /^https:\/\/de\.aipass\.net\//, LOGIN = /login|sign|auth/i;

// Wait (bounded) for a chat tab that is loading; Desktop opens one background chat tab only if there is none. Our own tab
// counts while it is anywhere on AiPASS (a login redirect is the user's to finish), and a login or loading tab of the user
// counts too, so there is never a second tab or a login loop. A discarded tab of ours is woken, not replaced.
const spawn = () => spawning ??= (async () => {
  const mine = spawned === null ? null : await chrome.tabs.get(spawned).catch(() => null);
  const ours = !!mine && (mine.status === 'loading' || AIPASS.test(mine.url ?? ''));
  if (ours && mine.discarded) await chrome.tabs.reload(mine.id).catch(() => {});
  let wait = ours || (await chrome.tabs.query({url: SITE})).some(t => !t.discarded &&
    (CHAT.test(t.url ?? '') || t.status === 'loading' || LOGIN.test(t.url ?? '')));
  if (desktop && !wait) { spawned = (await chrome.tabs.create({url: CHAT_URL, active: false})).id; noSleep(spawned); wait = true; }
  for (let i = 0; wait && i < WAIT_STEPS && !(await usableTabs()).length; i++) await new Promise(resolve => setTimeout(resolve, WAIT_STEP_MS));
})().finally(() => { spawning = null; });

function abort() {
  if (current) run({op:'cancel',id:current}).catch(() => {});
  current = null;
}

// Terminal: a manual stop or any failure forgets the resume identity, so re-pairing is needed.
function reset(message) {
  clearTimeout(timer);
  clearTimeout(guard);
  version++;  // an answer still in flight is stale now
  refreshButton.disabled = false;
  session = null;
  abort();
  socket?.close();
  socket = null;
  live = false;
  sent = '';
  stop.disabled = true;
  connect.disabled = false;
  status.textContent = message;
  syncUi(/ไม่ถูกต้อง|ไม่สำเร็จ|ไม่พบ|ไม่ได้|หยุด/.test(message) ? 'err' : 'warn', /ไม่ถูกต้อง|ไม่สำเร็จ|ไม่พบ|ไม่ได้|หยุด/.test(message) ? 'ATTENTION' : 'OFFLINE');
}

// Transient drop after a good pairing. The interrupted job is cancelled and never resubmitted.
function retry(why) {
  clearTimeout(guard);
  abort();
  socket = null;
  live = false;
  sent = '';
  stop.disabled = false;
  if (attempt >= DELAYS.length) return reset('เชื่อมต่อใหม่อัตโนมัติไม่สำเร็จ กรอกรหัสจับคู่ใหม่แล้วกดเชื่อมต่อ');
  status.textContent = `${why ?? 'ตัดการเชื่อมต่อ'} กำลังเชื่อมต่อใหม่อัตโนมัติ (${attempt + 1}/${DELAYS.length}) · เปิดแท็บนี้และแท็บ AiPASS ค้างไว้ หรือกดตัดการเชื่อมต่อเพื่อหยุด`;
  syncUi('warn', 'RETRYING');
  timer = setTimeout(() => open(true), DELAYS[attempt++]);
}

const ready = () => 'เชื่อมต่อแล้ว · ' + (pinned ? 'OpenCode เริ่มด้วย --model ' + pinned + ' (ตรึง)' :
  'ถ้าเลือกชื่อโมเดลใน T3 Code หรือ OpenCode ระบบจะใช้โมเดลที่เลือกในแอป');

// Send the list and the live choice; the bridge reads it again for every request. caps: what this version can do.
function push(force) {
  const text = JSON.stringify({state: {models: [...select.options].map(o => o.value), selected: select.value}, caps: ['stream', 'credit']});
  if (force || (live && text !== sent)) socket.send(sent = text);
}

function showCredit(c, timedOut) {
  const n = value => value.toLocaleString(undefined, {maximumFractionDigits: c.decimals});
  credit.textContent = timedOut ? 'เครดิต: อ่านไม่ทัน (หมดเวลา) · ไม่กระทบการเชื่อมต่อ' :
    !c ? 'เครดิต: อ่านไม่ได้ (บัญชีนี้อาจไม่มีข้อมูลเครดิต)' :
    'เครดิตคงเหลือ ' + n(c.available) + ' / ' + n(c.limit) + (c.available <= 0 ? ' · หมดแล้ว' : '');
}

// Credit never delays pairing: read after the models, bounded by its own short timeout.
async function readCredit(tabId, mine) {
  credit.textContent = 'เครดิต: กำลังอ่าน…';
  const result = await readCreditOf(tabId, crypto.randomUUID())
    .catch(error => ({timedOut: classify(error) === 'timeout'}));
  if (mine === version) showCredit(result.credits, result.timedOut);
}

// Models from the AiPASS tab. Resolves true, a Thai issue text, or null when a newer refresh or reset superseded it
// (a stale answer changes nothing). A failure keeps the last good list. While a session is live the tab never changes,
// unless recover is set: only a caller that found the pinned tab unusable and no job running may ask for that.
async function refresh(recover) {
  const mine = ++version;
  refreshButton.disabled = true;
  try {
    const keep = (live || current) && !recover;
    if (recover && live) await spawn();
    if (mine !== version) return null;
    let tabs = keep ? (tab ? [tab] : []) : null, issue = 'missing', found;
    if (!keep) {
      const all = await chrome.tabs.query({url: 'https://de.aipass.net/*'});
      tabs = recover ? all.filter(usable) : all.filter(t => !t.discarded && (t.status ?? 'complete') === 'complete');
      // The launcher's exact tab first (desktop), then the visible chat, then any chat, then the rest.
      const score = t => (desktop && MARKER.test(t.url ?? '') ? 8 : 0) + (t.active ? 4 : 0) + (CHAT.test(t.url ?? '') ? 2 : 0);
      tabs.sort((x, y) => score(y) - score(x) || (y.lastAccessed ?? 0) - (x.lastAccessed ?? 0));
      if (all.length && !tabs.length) issue = 'idle';
    }
    for (const [i, t] of tabs.slice(0, TRIES).entries()) {
      if (i) stage(1, `แท็บก่อนหน้าไม่ตอบ ลองแท็บ AiPASS ที่ ${i + 1}/${Math.min(tabs.length, TRIES)}…`);
      const ask = () => run({op:'info', id:crypto.randomUUID()}, t.id, TAB_MS).catch(error => ({error: classify(error)}));
      // A pinned Tab is a snapshot taken at pairing, not the tab's current lifecycle state.
      const state = keep && desktop ? await chrome.tabs.get(t.id).catch(() => null) : t;
      if (desktop && state?.frozen && CHAT.test(state.url ?? '')) {
        if (!await awake(t.id, true)) { issue = 'timeout'; continue; }
        if (mine !== version) return null;
      }
      let info = await ask();
      // First pairing only (a live session never shows tabs on its own): the first tab stayed silent, wake it once and ask again.
      if (desktop && tabs.length === 1 && !state?.frozen && !live && info.error === 'timeout' && mine === version) {
        stage(1, 'แท็บ AiPASS ไม่ตอบ กำลังลองปลุกแท็บ…');
        if (await awake(t.id) && mine === version) info = await ask();
      }
      if (mine !== version) return null;
      if (info.models?.length) { found = {tab: t, models: info.models}; break; }
      issue = ISSUES[info.error] ? info.error : 'failed';
      // One browser profile is one account: another tab would only say the same.
      if (issue === 'signed-out' || issue === 'limit') break;
    }
    if (!found) return credit.textContent = ISSUES[issue];
    const {model: saved} = await chrome.storage.local.get('model');
    if (mine !== version) return null;
    if (!keep) { tab = found.tab; noSleep(tab.id); }
    const choice = [select.value, saved, FALLBACK].find(id => found.models.includes(id)) ?? found.models[0];
    select.replaceChildren(...found.models.map(id => new Option(id, id)));
    select.value = choice;
    select.disabled = false;
    if (modelCount) modelCount.textContent = `${found.models.length} โมเดล`;
    if (live) push();
    readCredit(found.tab.id, mine);
    return true;
  } catch (error) {
    return mine !== version ? null : (credit.textContent = ISSUES[classify(error)]);
  } finally {
    if (mine === version) refreshButton.disabled = false;
  }
}

// A socket that never opens or never finishes the handshake ends like a drop: retried after a good pairing, else reported.
function watch(ws, ms, why) {
  clearTimeout(guard);
  guard = setTimeout(() => {
    if (ws !== socket) return;
    ws.close();
    if (session) retry(why); else reset(why);
  }, ms);
}

function open(resume) {
  const ws = socket = new WebSocket(`ws://127.0.0.1:${PORT}/extension`);
  stage(2, `กำลังเชื่อมต่อ bridge ที่ 127.0.0.1:${PORT}…`);
  watch(ws, OPEN_MS, `เชื่อมต่อ bridge ที่ 127.0.0.1:${PORT} ไม่ได้ภายใน ${OPEN_MS / 1000} วินาที · ตรวจว่าตัวเปิด/bridge ยังทำงานอยู่และพอร์ตตรงกัน`);
  const nonce = crypto.randomUUID();
  const key = session?.key;
  let verified = !resume;
  ws.onopen = () => {
    stage(3, resume ? 'กำลังยืนยันตัวตนกับ bridge…' : 'กำลังจับคู่กับ bridge…');
    watch(ws, SHAKE_MS, `bridge ไม่ตอบกลับภายใน ${SHAKE_MS / 1000} วินาทีหลังเชื่อมต่อ · ตรวจรหัสจับคู่หรือเริ่ม bridge ใหม่`);
    if (resume) return ws.send(JSON.stringify({resume: session.sid, nonce}));
    const pair = code.value.trim();
    ws.send(JSON.stringify(desktop ? {pair, remember: remember.checked} : {pair}));
    code.value = '';
  };
  ws.onclose = event => {
    if (ws !== socket) return;
    if (session && event.code !== 1008) return retry();
    if (desktop && resume && event.code === 1008) chrome.storage.local.remove(TRUST);  // bridge no longer knows it
    reset(event.code === 1008 ? 'รหัสไม่ถูกต้อง มีแท็บที่เชื่อมต่อแล้ว โมเดลที่ตรึงไว้ไม่มี หรือ bridge ไม่รับการเชื่อมต่อใหม่ ให้กรอกรหัสจับคู่ใหม่' :
                              'ตัดการเชื่อมต่อแล้ว ตรวจว่า bridge ยังเปิดอยู่');
  };
  ws.onmessage = async ({data}) => {
    if (ws !== socket) return;
    const job = JSON.parse(data);
    if (job.challenge !== undefined) {
      // The bridge must prove it knows the pairing secret before it may send us anything.
      if (!resume || verified || job.proof !== await sign(key, 'bridge', nonce, job.challenge))
        return reset('bridge ที่ตอบกลับไม่ตรงกับที่จับคู่ไว้ ไม่ได้ส่งข้อมูลใดไป ให้กรอกรหัสจับคู่ใหม่');
      verified = true;
      ws.send(JSON.stringify({proof: await sign(key, 'ext', job.challenge, nonce)}));
      return;
    }
    if (!verified) return reset('bridge ไม่ได้ยืนยันตัวตน ให้กรอกรหัสจับคู่ใหม่');
    if (!live) {
      pinned = job.pinned ?? null;
      if (pinned && ![...select.options].some(o => o.value === pinned))
        return reset('ไม่พบโมเดลที่ตรึงด้วย --model ใช้ ID ตามรายการในหน้านี้');
      const fresh = !resume && job.sid && job.secret && await importKey(job.secret);
      if (desktop && fresh) await (remember.checked ? chrome.storage.local.set({[TRUST]: {sid: job.sid, secret: job.secret}})
                                                    : chrome.storage.local.remove(TRUST));
      if (ws !== socket) return;
      if (fresh) session = {sid: job.sid, key: fresh};
      clearTimeout(guard);
      live = true;
      attempt = 0;
      push(true);
      stop.disabled = false;
      status.textContent = ready();
      syncUi('ok', 'CONNECTED');
      return;
    }
    if (job.cancel) {
      if (job.cancel === current) {
        abort();  // a stuck page may still hold the job; its own deadline stops it from ever sending
        status.textContent = 'งานถูกยกเลิก (หมดเวลาหรือยกเลิกจาก OpenCode) · ไม่ทราบว่าถึง AiPASS หรือไม่ จึงไม่ส่งซ้ำ · พร้อมรับงานใหม่ · ' + select.value;
      }
      return;
    }
    if (job.op === 'credit' && typeof job.id === 'string') {  // /aipass-usage in OpenCode: a read, never a chat job
      const result = await readCreditOf(tab.id, job.id)
        .catch(error => ({error: classify(error) === 'timeout' ? 'timeout' : 'tab'}));
      if (result.credits !== undefined) showCredit(result.credits);
      if (ws === socket) ws.send(JSON.stringify({id: job.id, ...result}));
      return;
    }
    if (typeof job.model !== 'string' || !job.id || typeof job.prompt !== 'string' || current) return;
    current = job.id;
    streamed = false;
    status.textContent = 'กำลังรอคำตอบ · ' + job.model;
    let result, why;
    const valid = await alive();
    if (ws !== socket || current !== job.id) return;  // cancelled while Chrome checked the target
    if (!valid) {  // nothing is submitted yet, so this is the one safe moment to recover and re-read the models
      const fixed = await refresh(true);
      if (ws !== socket || current !== job.id) return;
      if (fixed !== true) result = {error: 'tab'};
      else if (![...select.options].some(o => o.value === job.model)) result = {error: 'model'};
    }
    // Never send a real job into a frozen tab: probe (and wake once) first. Nothing is submitted yet, so failing here is safe.
    const target = !result && desktop && await chrome.tabs.get(tab.id).catch(() => null);
    if (!result && !await awake(tab.id, target?.frozen)) { result = {error: 'tab'}; why = 'frozen'; }
    if (ws !== socket || current !== job.id) return;
    // Once submitted, a thrown error (tab closed or frozen mid-send) is uncertain: reported as such, never run again.
    // The page refuses to start or send past the deadline, so a script that thaws late cannot submit after the timeout.
    result ??= await run({...job, op:'chat', deadline: Date.now() + START_MS}).catch(() => ({error: 'closed'}));
    if (ws !== socket || current !== job.id) return;
    if (result.error === 'stale') { result = {error: 'tab'}; why = 'frozen'; }  // never started: the safe kind of failure
    current = null;
    if (!result.error && typeof result.text === 'string') {  // only an answer counts: not a failure, a cancel, or the default pick
      used = {model: job.model, at: Date.now()};
      showUsed();
      Promise.resolve(chrome.storage.local.set({[LAST]: used})).catch(() => {});
    }
    status.textContent = result.error ? 'ส่งงานไม่สำเร็จ · ' + job.model + ' · ' + (ISSUES[why ?? (result.error === 'tab' ? 'missing' : result.error)] ?? result.error) :
      job.model + ' · ตอบแล้ว ' + (++count) + ' รอบ';
    ws.send(JSON.stringify({id:job.id, ...result}));
    refresh();
  };
}

// Progressive text from the AiPASS tab: only for the running job, only from this extension's own tab, in order.
globalThis.chrome?.runtime?.onConnect?.addListener(port => {
  if (port.name !== 'opencode-delta' || port.sender?.id !== chrome.runtime.id || !tab || port.sender?.tab?.id !== tab.id) return;
  port.onMessage.addListener(message => {
    if (!current || message?.id !== current || !socket || typeof message.text !== 'string' || !Number.isInteger(message.n)) return;
    if (!streamed) { streamed = true; status.textContent = status.textContent.replace('กำลังรอคำตอบ', 'กำลังตอบ (ส่งข้อความทีละส่วน)'); }
    try {
      socket.send(JSON.stringify({id: current, delta: message.text, n: message.n}));
    } catch {
      // dropped: the final reply still carries the whole text
    }
  });
});

form.onsubmit = async event => {
  event.preventDefault();
  if (connect.disabled) return;
  connect.disabled = true;
  stopped = false;
  stage(1, 'กำลังอ่านรายชื่อโมเดลจากแท็บ AiPASS…');
  try {
    if (desktop) await spawn();  // the user chose to connect: make sure one background chat exists
    const result = await refresh();
    if (result === null) return;  // superseded: reset() already released the buttons
    if (result !== true) return reset(result);
    attempt = 0;
    open(false);
  } catch {
    reset('เชื่อมต่อไม่สำเร็จ ตรวจแท็บ AiPASS แล้วลองใหม่');
  }
};
select.onchange = () => {
  chrome.storage.local.set({model: select.value});
  push();
  if (live && !current) status.textContent = ready();
};
refreshButton.onclick = async () => refresh(live && !current && !await alive());
// Desktop only: reconnect with the remembered identity, no typing. Only one such tab may do it, so two
// tabs holding the same trust cannot keep taking the socket from each other and interrupt a job.
const owner = !desktop || !globalThis.navigator?.locks ? Promise.resolve(true) : new Promise(resolve =>
  navigator.locks.request('opencode-aipass-desktop', {ifAvailable: true}, lock => lock ? (resolve(true), new Promise(() => {})) : resolve(false)));
let busy = false, tries = 0, stopped = false;  // stopped: the user pressed stop; only the icon or Connect starts again

async function autoPair() {
  if (busy || live || socket || session) return;
  busy = true;
  clearTimeout(timer);
  try {
    if (!await owner) return void (status.textContent = 'มีแท็บเชื่อมต่อ Desktop เปิดอยู่แล้ว ใช้แท็บนั้นหรือปิดแท็บนี้');
    const {[TRUST]: saved} = await chrome.storage.local.get(TRUST);
    if (typeof saved?.sid !== 'string' || typeof saved.secret !== 'string') {
      refresh();
      return void (status.textContent = 'ยังไม่ได้จดจำการจับคู่ ใส่ Pair code จากหน้าต่างตัวเปิด ติ๊กจดจำ แล้วกดเชื่อมต่อ');
    }
    connect.disabled = true;
    stage(1, 'เชื่อมต่อ OpenCode Desktop อัตโนมัติ · กำลังอ่านรายชื่อโมเดลจากแท็บ AiPASS…');
    await spawn();  // only with a remembered pairing: no AiPASS chat in the background before the user agreed
    if (stopped) return void (connect.disabled = false);
    const result = await refresh();
    if (result === null) return;
    if (result !== true) {  // the AiPASS tab may still be loading
      connect.disabled = false;
      status.textContent = (tries < DELAYS.length ? 'รอแล้วลองใหม่อัตโนมัติ · ' : 'หยุดลองอัตโนมัติ · ') + result;
      if (tries < DELAYS.length) timer = setTimeout(autoPair, DELAYS[tries++]);
      return;
    }
    tries = attempt = 0;
    session = {sid: saved.sid, key: await importKey(saved.secret)};
    open(true);
  } catch {
    reset('เชื่อมต่ออัตโนมัติไม่สำเร็จ ใส่ Pair code ใหม่');
  } finally {
    busy = false;
  }
}
if (desktop) {
  $('#desktop').hidden = false;
  forget.onclick = async () => {
    if (live) socket.send(JSON.stringify({forget: true}));
    await chrome.storage.local.remove(TRUST);
    status.textContent = 'ลืมการจับคู่ที่จดจำไว้แล้ว ครั้งหน้าต้องกรอก Pair code ใหม่';
  };
  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    const pinned = live && tab ? tab.id : null;  // the chat tab a running session works through
    if (message?.desktop === 'peek') return void reply({pinned});
    if (message?.desktop !== 'start') return;
    if (message.explicit) stopped = false;
    tries = 0;
    if (!stopped) autoPair();
    reply({pinned});
  });
}
stop.onclick = () => { stopped = true; reset('ตัดการเชื่อมต่อแล้ว'); };
window.addEventListener('pagehide', () => reset('ปิดแท็บแล้ว'));
if (desktop) autoPair();
else refresh();
