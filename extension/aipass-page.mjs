// Adapted from AI-Web-UI/extension/aipass/aipass-page.js and
// github.com/niawjunior/aipass-bridge@5e19e78 (MIT, see LICENSE).
// Chrome serializes this function into the tab's isolated world.
export async function inPage(job) {
  if (window.location.origin !== 'https://de.aipass.net') return {error: 'tab'};
  const jobs = (window.__openCodeJobs ??= new Map());
  if (job.op === 'cancel') {
    jobs.get(job.id)?.abort();
    return {};
  }
  // Liveness only: no network, no state. A tab Chrome has frozen never answers it.
  if (job.op === 'ping') return {pong: true};
  // A job queued behind a frozen page runs when the page thaws; past its deadline it must not start. Nothing was sent.
  if (job.deadline && Date.now() > job.deadline) return {error: 'stale'};
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), job.op === 'chat' ? 180000 : 15000);
  jobs.set(job.id, controller);
  const {signal} = controller;
  // Progressive text goes to the connect page over a port, in order, as it arrives; the final return value stays authoritative.
  let port = null, n = 0;
  if (job.op === 'chat' && job.stream === true) {
    try { port = chrome.runtime.connect({name: 'opencode-delta'}); } catch { /* streams only at the end */ }
  }
  const push = (text) => { try { port?.postMessage({id: job.id, n: n++, text}); } catch { port = null; } };
  // react-router turbo-stream: a flat pool where objects address keys and values by index.
  const decode = (text) => {
    const flat = JSON.parse(text);
    const seen = new Map();
    const at = (ref) => {
      if (typeof ref !== 'number') return ref;
      if (ref < 0) return null;
      if (seen.has(ref)) return seen.get(ref);
      const v = flat[ref];
      if (v && typeof v === 'object') {
        const out = Array.isArray(v) ? [] : {};
        seen.set(ref, out);
        if (Array.isArray(v)) v.forEach((e) => out.push(at(e)));
        else for (const [k, r] of Object.entries(v)) out[at(Number(k.slice(1)))] = at(r);
        return out;
      }
      seen.set(ref, v);
      return v;
    };
    return at(0);
  };
  function objects(root) {
    const seen = new Set();
    function visit(item) {
      if (!item || typeof item !== 'object' || seen.has(item)) return;
      seen.add(item);
      Object.values(item).forEach(visit);
    }
    visit(root);
    return [...seen];
  }

  async function request(path, body, type = 'application/json') {
    const res = await fetch(path, {
      method: body ? 'POST' : 'GET', body, signal, credentials: 'same-origin',
      redirect: 'error', headers: body ? {'content-type': type} : {},
    });
    if (!res.ok) throw new Error(String(res.status));
    return res;
  }

  // Credit is a separate, non-blocking read: a slow or broken quota never delays the model list.
  async function credits() {
    try {
      const status = (await (await request('/loaders/get-usage-quota')).json())?.creditStatus;
      // Numbers or numeric strings only; anything else (empty, NaN, Infinity) means unavailable, never a guessed scale.
      const num = v => (typeof v === 'number' || (typeof v === 'string' && v.trim() !== '')) ? Number(v) : NaN;
      const decimals = status?.creditsDecimals == null ? 0 : num(status.creditsDecimals);
      const available = num(status?.credits?.available), limit = num(status?.credits?.limit);
      if (Number.isInteger(decimals) && decimals >= 0 && decimals <= 20 && Number.isFinite(available) && available >= 0 &&
          Number.isFinite(limit) && limit > 0) {
        return {available: available / 10 ** decimals, limit: limit / 10 ** decimals, decimals};
      }
    } catch {
      // credit is a nice-to-have
    }
    return null;
  }

  async function listModels() {
    const listing = await request('/loaders/list-models.data?_routes=routes%2Floaders%2Flist-models');
    const models = objects(decode(await listing.text()))
      .filter(m => (m.providerName || m.provider) && m.ready !== false && m.selectable !== false)
      .map(m => m.id ?? m.modelId)
      // Chat models only (image/video/music/research left out, as in the original extension); the
      // bridge accepts just this ID shape, and "extension" is its reserved alias.
      .filter(id => typeof id === 'string' && /^[A-Za-z0-9][A-Za-z0-9_./:-]{0,159}$/.test(id) && id !== 'extension' &&
        !/seedream|gpt-image|flux|-image$|image-preview|^veo-|seedance|^sora-|^wan\d|lyria|deep-research/i.test(id));
    if (models.length) window.__openCodeModels = {at: Date.now(), models: [...new Set(models)].slice(0, 200)};
    return models;
  }

  try {
    if (job.op === 'credit') return {credits: await credits()};
    // A chat turn trusts a list read in the last minute (the refresh after every turn keeps it warm) and saves
    // one round trip before the first token; a model the list lacks is re-checked against the account first.
    const warm = window.__openCodeModels;
    const cached = job.op === 'chat' && warm && Date.now() - warm.at < 60000 && warm.models.includes(job.model);
    const models = cached ? warm.models : await listModels();
    if (!models.length) return {error: 'signed-out'};
    if (job.op === 'info') return {models: [...new Set(models)].slice(0, 200)};
    if (!models.includes(job.model)) return {error: 'model'};

    const created = await request('/chat.data', 'intent=create-temporary-chat',
      'application/x-www-form-urlencoded;charset=UTF-8');
    const items = objects(decode(await created.text()));
    const id = items.find(x => typeof x.conversationId === 'string')?.conversationId ??
               items.find(x => typeof x.id === 'string')?.id;
    if (!id) throw new Error();
    if (job.deadline && Date.now() > job.deadline) return {error: 'stale'};  // last moment before anything is submitted
    const sent = await request('/actions/send-message/' + encodeURIComponent(id), JSON.stringify({
      modelId: job.model, imageAspectRatio: '1:1', isTemporary: true,
      messages: [{id: crypto.randomUUID(), role: 'user', metadata: {modelId: job.model},
                  parts: [{type: 'text', text: job.prompt}]}],
    }));

    const reader = sent.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '', text = '';
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) throw new Error('stream cut');
      pending += chunk.value;
      const before = text.length;
      let cut;
      while ((cut = pending.search(/\r?\n\r?\n/)) !== -1) {
        const frame = pending.slice(0, cut);
        pending = pending.slice(cut).replace(/^\r?\n\r?\n/, '');
        const data = frame.split(/\r?\n/).filter(l => l.startsWith('data:'))
          .map(l => l.slice(5).trim()).join('\n');
        if (!data) continue;
        const event = data === '[DONE]' ? {type:'finish'} : JSON.parse(data);
        if (event.type === 'text-delta') text += event.delta ?? '';
        if (event.type === 'error' || event.type === 'abort') throw new Error();
        if (event.type === 'finish') {
          if (!text.trim() || (event.finishReason && event.finishReason !== 'stop')) throw new Error();
          return {text};
        }
      }
      if (text.length > before) push(text.slice(before));
    }
  } catch (err) {
    if (['401','403'].includes(err.message)) return {error: 'signed-out'};
    return {error: err.message === '429' ? 'limit' : 'failed'};
  } finally {
    clearTimeout(timer);
    port?.disconnect();
    controller.abort();
    jobs.delete(job.id);
  }
}
