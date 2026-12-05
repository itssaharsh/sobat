// Ticket wallet: saves issued tickets in localStorage and shows each card's live state. Styles: wallet.css.
const KEY = 'sobat.wallet';
const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
const write = w => { try { localStorage.setItem(KEY, JSON.stringify(w)); } catch { } };
const cards = id => [...document.querySelectorAll('.card.ticket')].filter(c => c.dataset.tid === id);
const done = {}; // ids that reached "used" or vanished server-side: stop polling

const LABEL = {
  issued: ['Not used yet', 'अजून वापरले नाही'],
  entered: t => [`Inside, entered at ${t.entered_station}`, `आत, ${t.entered_station} येथे प्रवेश`],
  used: ['Journey done', 'प्रवास पूर्ण'],
};

function paint(id, t) {
  const l = LABEL[t.state]; const [en, mr] = typeof l === 'function' ? l(t) : l;
  cards(id).forEach(c => {
    let el = c.querySelector('.tk-state');
    if (!el) { el = document.createElement('div'); el.className = 'tk-state'; (c.querySelector('.tk-row') || c).after(el); }
    el.dataset.s = t.state; el.textContent = `${mr} · ${en}`;
  });
}

function adopt(c) {
  const id = c.querySelector('img[alt^="QR ticket "]')?.alt.slice(10);
  if (!id || c.dataset.tid || c.dataset.replay) return;
  c.dataset.tid = id;
  const w = read();
  if (!w[id]) { w[id] = { id, html: c.outerHTML, at: Date.now() }; write(w); }
  poll();
}

let timer = 0;
async function poll() {
  clearTimeout(timer);
  const ids = Object.keys(read()).filter(id => !done[id]);
  await Promise.all(ids.map(async id => {
    try {
      const r = await fetch(`/api/tickets/${encodeURIComponent(id)}`);
      if (r.status === 404) { done[id] = 1; return; } // server restarted: ticket no longer exists
      const t = await r.json(); paint(id, t);
      if (t.state === 'used') done[id] = 1;
    } catch { }
  }));
  if (ids.some(id => !done[id])) timer = setTimeout(poll, 3000);
}

function start() {
  document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: '/static/wallet.css' }));
  const results = document.querySelector('#results');
  new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => {
    if (n.nodeType !== 1) return;
    (n.matches('.card.ticket') ? [n] : [...n.querySelectorAll('.card.ticket')]).forEach(adopt);
  }))).observe(document.body, { childList: true, subtree: true });
  // bring back saved tickets after a reload (newest on top)
  Object.values(read()).sort((a, b) => a.at - b.at).forEach(s => {
    const d = document.createElement('div'); d.innerHTML = s.html;
    const c = d.firstElementChild; if (c) { c.querySelector('.tk-state')?.remove(); c.style.animation = 'none'; results?.prepend(c); }
  });
  poll();
}
document.readyState === 'loading' ? addEventListener('DOMContentLoaded', start) : start();
