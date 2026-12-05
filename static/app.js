import { startLive, stopLive } from './live.js';

const $ = s => document.querySelector(s);
const SID = localStorage.sobatSid || (localStorage.sobatSid = crypto.randomUUID().replace(/-/g, '').slice(0, 20));
let STATIONS = [], CONFIG = {}, photo = null, busy = false;
let station = localStorage.sobatStation || 'District Court (Pink Line)';
const log = $('#log'), results = $('#results'), line = $('#line');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const SHORT = {
  'Shree Shiv Chhatrapati Shivaji Maharaj Chowk Hinjawadi': 'शिवाजी महाराज चौक',
  'Shree Shiv Chhatrapati Sports Complex Mahalunge': 'क्रीडा संकुल महाळुंगे',
  'R K Laxman Museum Balewadi': 'आर के लक्ष्मण म्युझियम',
  'Savitribai Phule Pune University': 'पुणे विद्यापीठ',
  'District Court (Pink Line)': 'जिल्हा न्यायालय',
  'Maan MIDC Circle - Phase 2': 'माण एमआयडीसी',
};
const mr = s => SHORT[s.name] || s.name_mr || s.name;
const deva = n => String(n).replace(/\d/g, d => '०१२३४५६७८९'[d]);

// ---------- the Pink Line pillar ----------
function buildLine() {
  line.innerHTML = STATIONS.map((s, i) => `<li class="st" data-i="${i}" title="${esc(s.name)}"><i></i><b lang="mr">${esc(mr(s))}</b></li>`).join('');
  line.querySelectorAll('.st').forEach(li => li.addEventListener('click', () => setStation(STATIONS[li.dataset.i].name)));
  markCurrent();
}
function markCurrent() {
  line.querySelectorAll('.st').forEach((li, i) => li.classList.toggle('cur', STATIONS[i].name === station));
  if (!line.dataset.route) { const i = STATIONS.findIndex(s => s.name === station); const f = i / (STATIONS.length - 1); line.style.setProperty('--to', f); line.style.setProperty('--from', f); }
}
let lightTimer = [];
function lightRoute(path) {
  lightTimer.forEach(clearTimeout); lightTimer = [];
  const idx = path.map(n => STATIONS.findIndex(s => s.name === n)).filter(i => i >= 0);
  if (idx.length < 2) return;
  const n = STATIONS.length - 1, lo = Math.min(...idx), hi = Math.max(...idx);
  const lis = [...line.querySelectorAll('.st')];
  lis.forEach(li => li.classList.remove('lit', 'end'));
  line.dataset.route = '1';
  const start = idx[0] / n;
  line.style.setProperty('--to', start); line.style.setProperty('--from', start);
  requestAnimationFrame(() => { line.style.setProperty('--to', lo / n); line.style.setProperty('--from', hi / n); });
  idx.forEach((i, k) => lightTimer.push(setTimeout(() => lis[i].classList.add('lit'), 75 * k)));
  [idx[0], idx.at(-1)].forEach(i => lis[i].classList.add('end'));
}
function setStation(name) {
  station = name; localStorage.sobatStation = name; $('#station').value = name;
  delete line.dataset.route; line.querySelectorAll('.st').forEach(li => li.classList.remove('lit', 'end'));
  markCurrent();
}
// nearest station from the phone's location (the Pink Line is elevated, so GPS works on the platform)
function locate(quiet) {
  navigator.geolocation?.getCurrentPosition(p => {
    const { latitude: la, longitude: lo } = p.coords, k = Math.cos(la * Math.PI / 180);
    const near = STATIONS.reduce((b, s) => { const d = (s.lat - la) ** 2 + ((s.lon - lo) * k) ** 2; return d < b.d ? { s, d } : b; }, { d: Infinity }).s;
    if (near) setStation(near.name);
  }, () => { if (!quiet) $('#locate').title = 'Location is off; pick your station'; }, { timeout: 8000, maximumAge: 60000 });
}
$('#locate').addEventListener('click', () => locate(false));
const pathBetween = (a, b) => {
  const p = STATIONS.map(s => s.name), i = p.indexOf(a), j = p.indexOf(b);
  return i < 0 || j < 0 ? [] : i < j ? p.slice(i, j + 1) : p.slice(j, i + 1).reverse();
};

// ---------- conversation ----------
function bubble(who, text, extra = '') {
  const el = document.createElement('div');
  const label = who.startsWith('rider') ? 'तुम्ही · You' : who.includes('guard') ? 'Guard · रक्षक' : 'Sobat';
  el.className = `m ${who}${who === 'rider' && String(text).length <= 3 ? ' short' : ''}`;
  el.innerHTML = `<small>${label}</small><p>${esc(text)}</p>${extra}`;
  log.append(el);
  log.scrollTop = log.scrollHeight;
  return el;
}
const toolsHTML = (trace, ms) => trace?.length ? `<div class="tools">${trace.map(t => `<span class="tool">${esc(t.tool)}()</span>`).join('')}${ms ? `<span class="ms">${(ms / 1000).toFixed(1)} s · Gemini</span>` : ''}</div>` : '';

// the guard spoke Marathi; Gemini put it into the rider's language. Show both.
const guardBubble = h => bubble('agent guard', h.reply, h.reply_heard && h.reply_heard !== h.reply
  ? `<p class="orig"><span>रक्षक मराठीत म्हणाले · Guard said, in Marathi</span><i lang="mr">“${esc(h.reply_heard)}”</i></p>` : '');

function card(html, cls = '') {
  const el = document.createElement('article');
  el.className = `card ${cls}`;
  el.innerHTML = html;
  if (matchMedia('(max-width: 700px)').matches) { el.classList.add('inchat'); log.append(el); log.scrollTop = log.scrollHeight; }
  else results.prepend(el);
  return el;
}

function ticketHTML(t, i, n, qrSrc) {
  return `<article class="card ticket">
    <div class="kick"><span class="bi"><b lang="mr">तिकीट ${deva(i + 1)}/${deva(n)}</b><small>Pink Line ticket</small></span><span>QR</span></div>
    <div class="tk-route" lang="mr">${esc(t.from_mr || t.from)} → ${esc(t.to_mr || t.to)}<span>${esc(t.from)} → ${esc(t.to)}</span></div>
    <div class="tk-row"><img alt="QR ticket ${esc(t.id)}" src="${qrSrc || `/api/tickets/${encodeURIComponent(t.id)}/qr.svg`}">
      <div class="tk-fare">₹${deva(t.fare_inr)}<small>एक प्रवासी · one rider</small><div class="tk-id">${esc(t.id)}</div><div class="tk-id">Sandbox: not valid for travel</div></div></div>${t.qr ? `<a class="tk-gate" target="_blank" rel="noopener" href="/gate?station=${encodeURIComponent(t.from)}&code=${encodeURIComponent(t.qr)}">गेटवर स्कॅन करा · Scan at the gate ↗</a>` : ''}</article>`;
}

// PAYMENTS=razorpay: the Pay button becomes the Razorpay UPI link, and tickets appear once the server has verified payment
async function razorpay(el, d) {
  const info = async () => (await fetch(`/api/whatsapp/order/${encodeURIComponent(d.order_id)}`)).json();
  let j; try { j = await info(); } catch { return; }
  if (j.mode !== 'razorpay' || !j.pay_url) return;
  el.querySelector('.pay')?.replaceWith(Object.assign(document.createElement('a'), { className: 'btn', href: j.pay_url, target: '_blank', rel: 'noopener', textContent: `Pay ₹${d.total_inr} via UPI` }));
  const fine = el.querySelector('.fine'); if (fine) fine.textContent = `${j.banner}. Pay in the new tab; your tickets appear here.`;
  for (let i = 0; i < 200 && el.isConnected; i++) {
    await new Promise(r => setTimeout(r, 3000));
    try { j = await info(); } catch { continue; }
    if (j.status === 'paid' && j.issued?.length) { renderAction({ type: 'tickets', data: { tickets: j.issued } }); return; }
  }
}

function renderAction(a, { replay = false, qr = {} } = {}) {
  const d = a.data;
  if (a.type === 'trip') {
    lightRoute(d.path);
    card(`<div class="kick"><span class="bi"><b lang="mr">मार्ग</b><small>Trip</small></span><span>${esc(d.direction)}</span></div>
      <h3 lang="mr">${esc(d.from_mr || d.from)} → ${esc(d.to_mr || d.to)}</h3><p class="en">${esc(d.from)} → ${esc(d.to)}</p>
      <p class="facts"><span><b>${d.stops}</b> stops</span><span><b>₹${d.fare_inr}</b> fare</span><span><b>~${d.minutes}</b> min</span></p>`, 'trip');
  } else if (a.type === 'quote') {
    lightRoute(pathBetween(d.from, d.to));
    const wa = CONFIG.whatsapp ? `<a class="btn ghost" target="_blank" rel="noopener" href="https://wa.me/${encodeURIComponent(CONFIG.whatsapp)}?text=Hi">Official ticket on WhatsApp</a>` : '';
    const el = card(`<div class="kick"><span class="bi"><b lang="mr">तिकीट</b><small>Ticket order</small></span><span>${esc(d.order_id)}</span></div>
      <h3>${d.passengers} × ${esc(d.from)} → ${esc(d.to)}</h3>
      <p class="facts"><span>₹${d.fare_inr} each</span><span><b>₹${d.total_inr}</b></span></p>
      <div class="row"><button class="btn pay"${replay ? ' disabled' : ''}>Pay ₹${d.total_inr} · हो</button>${wa}</div>
      <p class="fine">Say “हो” or tap Pay. Sandbox payment: no money moves.</p>`, 'quote');
    el.querySelector('.pay')?.addEventListener('click', async e => {
      e.target.disabled = true;
      const f = new FormData(); f.append('session', SID);
      try {
        const r = await fetch(`/api/orders/${encodeURIComponent(d.order_id)}/pay`, { method: 'POST', body: f });
        if (!r.ok) throw 0;
        renderAction({ type: 'tickets', data: await r.json() });
      } catch { e.target.disabled = false; bubble('agent error', 'Payment did not go through. Tap Pay again. (पैसे भरता आले नाही, पुन्हा दाबा.)'); }
    });
    if (!replay) razorpay(el, d);
  } else if (a.type === 'tickets') {
    document.querySelectorAll('.card.quote').forEach(q => q.remove());  // on phones the quote sits in the chat, not in #results
    const n = d.tickets.length;
    [...d.tickets].reverse().forEach((t, k) => {
      const el = document.createElement('div');
      el.innerHTML = ticketHTML(t, n - 1 - k, n, qr[t.id]);
      const node = el.firstElementChild; node.style.animationDelay = `${0.35 * k}s`;
      if (replay) node.dataset.replay = 1;  // the recorded demo ticket is not the rider's: the wallet must not save or poll it
      results.prepend(node);
    });
  } else if (a.type === 'help') {
    card(`<div class="kick"><span class="bi"><b lang="mr">मदत</b><small>Help</small></span><span>${esc(d.request_id)}</span></div>
      <h3>Guards at ${esc(d.station)} have your request</h3>
      ${d.need ? `<p class="sent-as"><span>Their screen shows</span>${[d.need, d.wearing && 'wearing ' + d.wearing, d.destination && 'going to ' + d.destination].filter(Boolean).map(esc).join(' · ')}</p>` : ''}
      <p class="status" data-help="${esc(d.request_id)}">Waiting for a guard to accept</p>`, 'help');
    if (!replay) watch();
  } else if (a.type === 'report') {
    card(`<div class="kick"><span class="bi"><b lang="mr">तक्रार</b><small>Report</small></span><span>${esc(d.report_id)}</span></div>
      <h3>Filed at ${esc(d.station)}</h3>
      <p class="status" data-report="${esc(d.report_id)}">Open: station staff see it now</p>
      <div class="row"><button class="btn" data-authority="${esc(d.report_id)}">Send to Maha-Metro</button></div>`, 'report');
    if (!replay) watch();
  } else if (a.type === 'info') {
    card(`<div class="kick"><span class="bi"><b lang="mr">स्टेशन</b><small>Station</small></span><span>${d.open ? 'Open' : 'Not open yet'}</span></div>
      <h3 lang="mr">${esc(d.name_mr || d.name)}</h3><p class="en">${esc(d.name)} · ${esc(d.position)}</p>
      <p class="fine">Entrances: ${esc(Array.isArray(d.entrances) ? d.entrances.join(', ') : d.entrances)}. ${esc(d.hours)}</p>`, 'info');
  }
}

// ---------- speech ----------
let speaking = null;
async function say(text, lang = 'mr') {
  if (!text || $('#mute').checked) return;
  try {
    const r = await fetch('/api/speak', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, lang }) });
    if (!r.ok) return;
    speaking?.pause();
    speaking = new Audio(URL.createObjectURL(await r.blob()));
    speaking.play().catch(() => {});
  } catch { /* the text stays on screen */ }
}

// ---------- one turn ----------
async function send({ text, audio }) {
  if (busy) return;
  busy = true; document.body.classList.add('thinking'); speaking?.pause();
  const f = new FormData();
  f.append('session', SID); f.append('station', station);
  if (text) f.append('text', text);
  if (audio) f.append('audio', audio, 'voice.' + (audio.type.includes('mp4') ? 'mp4' : 'webm'));
  if (photo) f.append('photo', photo, 'photo.jpg');
  const mine = bubble('rider', text || '🎙');
  if (photo) mine.insertAdjacentHTML('beforeend', `<img class="thumb" alt="your photo" src="${URL.createObjectURL(photo)}">`);
  clearPhoto();
  const work = bubble('agent working', 'Gemini is listening and choosing what to do');
  try {
    const r = await fetch('/api/talk', { method: 'POST', body: f, signal: AbortSignal.timeout(90000) });  // a stalled call shows the error, never spins forever
    const j = await r.json();
    work.remove();
    if (!r.ok) throw new Error(j.error || r.status);
    mine.querySelector('p').textContent = j.heard || text || '';
    mine.classList.toggle('short', (j.heard || '').length <= 3);
    bubble('agent', j.reply, toolsHTML(j.trace, j.ms));
    j.actions.forEach(a => renderAction(a));
    document.body.dataset.lang = j.lang;  // announce.js reads the rider's language from here
    say(j.reply, j.lang);
  } catch {
    work.remove();
    bubble('agent error', 'मला आत्ता Gemini पर्यंत पोहोचता आले नाही. पुन्हा प्रयत्न करा, किंवा ही स्क्रीन कोणत्याही मेट्रो कर्मचाऱ्याला दाखवा. (Could not reach Gemini just now. Try again, or show this screen to any metro staff.)');
  } finally { busy = false; document.body.classList.remove('thinking'); }
}

// ---------- guard replies come back ----------
let watching = null;
function watch() {
  if (watching) return;
  watching = setInterval(async () => {
    const r = await fetch(`/api/me/${SID}`); if (!r.ok) return;
    const j = await r.json();
    for (const h of j.help) {
      const el = document.querySelector(`[data-help="${h.id}"]`); if (!el) continue;
      el.textContent = h.status === 'done' ? 'Done. Have a good journey.' : h.status === 'accepted' ? 'A guard accepted your request' : 'Waiting for a guard to accept';
      el.classList.toggle('ok', h.status !== 'waiting');
      if (h.reply && el.dataset.spoken !== h.reply) { el.dataset.spoken = h.reply; guardBubble(h); say(h.reply, h.language || 'mr'); }
    }
    for (const rp of j.reports) {
      const el = document.querySelector(`[data-report="${rp.id}"]`); if (!el) continue;
      el.textContent = rp.found_at || (rp.status === 'sent_to_authority' ? 'Sent to Maha-Metro' : '') || (rp.status === 'fixed' ? 'Fixed. Thank you for reporting.' : rp.status === 'assigned' ? `Assigned to ${rp.assignee}` : rp.status === 'acknowledged' ? 'Staff acknowledged it' : 'Open: station staff see it now');
      el.classList.toggle('ok', rp.status !== 'open');
    }
    if (!j.help.some(h => h.status !== 'done') && !j.reports.some(x => x.status !== 'fixed' && x.status !== 'found')) { clearInterval(watching); watching = null; }
  }, 2500);
}

// ---------- mic: hold to talk, or tap to start and tap to send ----------
let rec = null, stream = null, t0 = 0, toggled = false;
const mic = $('#mic'), micLabel = $('#mic-l').firstChild;
async function startRec() {
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { bubble('agent error', 'The microphone is blocked. Type below instead.'); $('#text').focus(); return false; }
  const chunks = [];
  rec = new MediaRecorder(stream);
  rec.ondataavailable = e => chunks.push(e.data);
  rec.onstop = () => {
    stream.getTracks().forEach(t => t.stop());
    const b = new Blob(chunks, { type: rec.mimeType }); rec = null; mic.classList.remove('rec'); micLabel.textContent = 'धरून ठेवा आणि बोला';
    if (b.size > 1500) send({ audio: b });
  };
  rec.start(); mic.classList.add('rec'); speaking?.pause();
  return true;
}
function stopRec() { if (rec?.state === 'recording') rec.stop(); toggled = false; }
let held = false, starting = false;
mic.addEventListener('pointerdown', async e => {
  e.preventDefault();
  if (busy || live || starting) return;
  if (rec) return stopRec();
  mic.setPointerCapture?.(e.pointerId);  // the release counts even if the finger slides off the button
  held = true; starting = true;
  const ok = await startRec(); starting = false;
  if (!ok) return;
  if (held) t0 = Date.now();
  else { toggled = true; micLabel.textContent = 'बोला, मग पुन्हा दाबा'; }  // released while the mic was opening: keep recording, tap to send
});
const release = () => {
  held = false;
  if (rec?.state !== "recording" || starting) return;
  if (Date.now() - t0 < 400) { toggled = true; micLabel.textContent = 'बोला, मग पुन्हा दाबा'; return; }
  if (!toggled) stopRec();
};
mic.addEventListener('pointerup', release);
mic.addEventListener('pointercancel', release);  // a touch that turns into a scroll or system gesture
mic.addEventListener('contextmenu', e => e.preventDefault());  // long-press menu on phones
mic.addEventListener('keydown', async e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); if (e.repeat || starting) return; rec ? stopRec() : await startRec(); } });

// ---------- Live conversation (Gemini Live API, streaming both ways) ----------
let live = false, liveHeard = null, liveSaid = null;
function liveOff() { live = false; $('#live').setAttribute('aria-pressed', 'false'); document.body.classList.remove('live'); }
$('#live').addEventListener('click', async () => {
  if (live) { stopLive(); liveOff(); return; }
  live = true; $('#live').setAttribute('aria-pressed', 'true'); document.body.classList.add('live');
  liveHeard = liveSaid = null; clearReplay(); speaking?.pause();
  try {
    await startLive({
      session: SID, station,
      onHeard: t => { if (!liveHeard) { liveHeard = bubble('rider', t); liveSaid = null; } else liveHeard.querySelector('p').textContent = t; },
      onSaid: t => { if (!liveSaid) liveSaid = bubble('agent', t); else liveSaid.querySelector('p').textContent = t; liveHeard = null; },
      onAction: a => renderAction(a),
      onState: s => { $('#live').dataset.state = s; if (String(s).startsWith('error') || s === 'idle') liveOff(); },  // idle: the socket dropped, so give the mic button back
    });
  } catch { liveOff(); bubble('agent error', 'Live conversation could not start. Hold the mic instead.'); }
});

// ---------- photo ----------
function clearPhoto() { photo = null; $('#photo-chip').hidden = true; $('#photo').value = ''; }
$('#photo').addEventListener('change', async e => {
  const f = e.target.files[0]; if (!f) return;
  const img = await createImageBitmap(f);
  const s = Math.min(1, 1024 / Math.max(img.width, img.height));
  const c = Object.assign(document.createElement('canvas'), { width: Math.round(img.width * s), height: Math.round(img.height * s) });
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
  photo = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85));
  $('#photo-chip img').src = URL.createObjectURL(photo); $('#photo-chip').hidden = false; $('#text').focus();
});
$('#photo-clear').addEventListener('click', clearPhoto);

$('#form').addEventListener('submit', e => { e.preventDefault(); const t = $('#text').value.trim(); if (t || photo) { $('#text').value = ''; clearReplay(); send({ text: t }); } });
document.querySelectorAll('[data-try]').forEach(b => b.addEventListener('click', () => { clearReplay(); send({ text: b.dataset.try }); }));

function clearReplay() {
  if ($('#replay-note').hidden) return;
  log.innerHTML = ''; results.innerHTML = ''; $('#replay-note').hidden = true; $('#clear').hidden = true; setStation(station);
}
$('#clear').addEventListener('click', clearReplay);

// ---------- start: stations, then a recorded real run plays ----------
async function start() {
  const j = await (await fetch('/api/stations')).json();
  STATIONS = j.stations; CONFIG = j;
  if (!STATIONS.some(s => s.name === station)) station = STATIONS.at(-1).name;
  const sel = $('#station');
  sel.innerHTML = STATIONS.map(s => `<option value="${esc(s.name)}"${s.name === station ? ' selected' : ''}>${esc(mr(s))} · ${esc(s.name)}</option>`).join('');
  sel.addEventListener('change', () => setStation(sel.value));
  buildLine();
  navigator.permissions?.query({ name: 'geolocation' }).then(q => q.state === 'granted' && locate(true)).catch(() => {});
  if (new URLSearchParams(location.search).has('live')) { $('.staff-link').hidden = true; return; }  // /both embeds the page live, with no replay
  try {
    const rp = await (await fetch('/static/replay.json')).json();
    $('#replay-note').textContent = rp.note; $('#replay-note').hidden = false; $('#clear').hidden = false;
    const fast = new URLSearchParams(location.search).get('t') === 'end';
    const wait = ms => new Promise(r => setTimeout(r, fast ? 0 : ms));
    for (const turn of rp.turns) {
      if (turn.guard) {  // a guard answered from the staff screen
        await wait(1200); if ($('#replay-note').hidden) return;
        const el = document.querySelector(`[data-help="${turn.guard.id}"]`);
        if (el) { el.textContent = 'A guard accepted your request'; el.classList.add('ok'); }
        guardBubble(turn.guard); await wait(1400); continue;
      }
      await wait(400); if ($('#replay-note').hidden) return; bubble('rider', turn.heard);
      await wait(1300); if ($('#replay-note').hidden) return; bubble('agent', turn.reply, toolsHTML(turn.trace, turn.ms));
      for (const a of turn.actions) { await wait(300); if ($('#replay-note').hidden) return; renderAction(a, { replay: true, qr: rp.qr || {} }); }
      await wait(900);
    }
  } catch { /* no recording */ }
}
start();

// the rider's tap is their consent; the link opens a prefilled complaint that they send themselves
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-authority]'); if (!b) return;
  const f = new FormData(); f.append('session', SID);
  const r = await fetch(`/api/reports/${b.dataset.authority}/consent`, { method: 'POST', body: f });
  if (r.ok) { window.open((await r.json()).link, '_blank'); b.textContent = 'Opened: press send in your app'; }
});
