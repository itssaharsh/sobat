import { drawLine } from './line.js';

const $ = s => document.querySelector(s);
const SID = localStorage.oneStopSid || (localStorage.oneStopSid = crypto.randomUUID().replace(/-/g, '').slice(0, 20));
let STATIONS = [], CONFIG = {}, photo = null, busy = false, route = [];
let station = localStorage.oneStopStation || 'District Court (Pink Line)';
const log = $('#log'), results = $('#results'), map = $('#map');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function redraw() { drawLine(map, STATIONS, { route, labels: [station] }); }

function bubble(who, text, extra = '') {
  const el = document.createElement('div');
  el.className = `msg ${who}`;
  el.innerHTML = `<p lang="${who === 'rider' ? '' : 'mr'}">${esc(text)}</p>${extra}`;
  log.append(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

function card(html, cls = '') {
  const el = document.createElement('article');
  el.className = `card ${cls}`;
  el.innerHTML = html;
  results.prepend(el);
  return el;
}

function ticketHTML(t, qrSrc) {
  return `<div class="ticket">
    <div class="ticket-qr"><img alt="QR ticket ${esc(t.id)}" src="${qrSrc || `/api/tickets/${encodeURIComponent(t.id)}/qr.svg`}"></div>
    <div class="ticket-body">
      <div class="ticket-line">गुलाबी लाईन · Pink Line</div>
      <div class="ticket-route"><b lang="mr">${esc(t.from_mr || t.from)}</b><span>→</span><b lang="mr">${esc(t.to_mr || t.to)}</b></div>
      <div class="ticket-en">${esc(t.from)} → ${esc(t.to)}</div>
      <div class="ticket-meta"><span>₹${esc(t.fare_inr)}</span><span>${esc(t.id)}</span></div>
    </div></div>`;
}

function renderAction(a, { replay = false, qr = {} } = {}) {
  const d = a.data;
  if (a.type === 'trip') {
    route = d.path; redraw();
    card(`<h3>${esc(d.from)} → ${esc(d.to)}</h3>
      <p class="facts"><span>${d.stops} stops</span><span>${esc(d.direction)}</span><span>₹${d.fare_inr}</span><span>about ${d.minutes} min</span></p>`, 'trip');
  } else if (a.type === 'quote') {
    route = []; const p = STATIONS.map(s => s.name); const i = p.indexOf(d.from), j = p.indexOf(d.to);
    if (i >= 0 && j >= 0) { route = (i < j ? p.slice(i, j + 1) : p.slice(j, i + 1).reverse()); redraw(); }
    const wa = CONFIG.whatsapp ? `<a class="btn ghost" target="_blank" rel="noopener" href="https://wa.me/${CONFIG.whatsapp}?text=Hi">Official ticket on WhatsApp</a>` : '';
    const el = card(`<h3>${d.passengers} × ${esc(d.from)} → ${esc(d.to)}</h3>
      <p class="facts"><span>₹${d.fare_inr} each</span><span class="total">₹${d.total_inr}</span></p>
      <div class="row"><button class="btn pay" ${replay ? 'disabled' : ''}>Pay ₹${d.total_inr}</button>${wa}</div>
      <p class="fine">Sandbox payment: no money moves.</p>`, 'quote');
    el.querySelector('.pay')?.addEventListener('click', async e => {
      e.target.disabled = true;
      const f = new FormData(); f.append('session', SID);
      const r = await fetch(`/api/orders/${encodeURIComponent(d.order_id)}/pay`, { method: 'POST', body: f });
      if (r.ok) { el.remove(); renderAction({ type: 'tickets', data: await r.json() }); }
      else e.target.disabled = false;
    });
  } else if (a.type === 'tickets') {
    document.querySelectorAll('.card.quote').forEach(q => q.remove());
    card(`<h3>${d.tickets.length > 1 ? d.tickets.length + ' tickets' : 'Your ticket'} · paid ₹${d.total_inr ?? d.tickets.reduce((s, t) => s + t.fare_inr, 0)}</h3>
      ${d.tickets.map(t => ticketHTML(t, qr[t.id])).join('')}`, 'tickets');
  } else if (a.type === 'help') {
    const el = card(`<h3>Guards at ${esc(d.station)} have your request</h3>
      <p class="status" data-help="${esc(d.request_id)}">Waiting for a guard to accept…</p>`, 'help');
    if (!replay) watch();
  } else if (a.type === 'report') {
    card(`<h3>Report ${esc(d.report_id)} filed at ${esc(d.station)}</h3>
      <p class="status" data-report="${esc(d.report_id)}">Open: station staff see it now.</p>`, 'report');
    if (!replay) watch();
  } else if (a.type === 'info') {
    card(`<h3 lang="mr">${esc(d.name_mr || d.name)}</h3><p class="facts"><span>${esc(d.position)}</span><span>${d.open ? 'Open' : 'Not open yet'}</span></p>
      <p>Entrances: ${esc(Array.isArray(d.entrances) ? d.entrances.join(', ') : d.entrances)}</p><p class="fine">${esc(d.hours)}</p>`, 'info');
  }
}

async function say(text, lang = 'mr') {
  if (!text || $('#mute').checked) return;
  try {
    const r = await fetch('/api/speak', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, lang }) });
    if (r.ok) new Audio(URL.createObjectURL(await r.blob())).play().catch(() => {});
  } catch { /* text stays on screen */ }
}

async function send({ text, audio }) {
  if (busy) return;
  busy = true; document.body.classList.add('thinking');
  const f = new FormData();
  f.append('session', SID); f.append('station', station);
  if (text) f.append('text', text);
  if (audio) f.append('audio', audio, 'voice.' + (audio.type.includes('mp4') ? 'mp4' : 'webm'));
  if (photo) f.append('photo', photo, 'photo.jpg');
  const pending = bubble('rider', text || '🎙 …');
  if (photo) pending.insertAdjacentHTML('beforeend', `<img class="thumb" alt="your photo" src="${URL.createObjectURL(photo)}">`);
  clearPhoto();
  const work = bubble('agent working', 'Listening, choosing what to do…');
  try {
    const r = await fetch('/api/talk', { method: 'POST', body: f });
    const j = await r.json();
    work.remove();
    if (!r.ok) throw new Error(j.error || r.status);
    pending.querySelector('p').textContent = j.heard || text || '';
    const tools = j.trace.map(t => `<span class="tool${t.ok ? '' : ' bad'}">${esc(t.tool)}</span>`).join('');
    bubble('agent', j.reply, tools ? `<div class="tools">${tools}<span class="ms">${(j.ms / 1000).toFixed(1)} s</span></div>` : '');
    j.actions.forEach(a => renderAction(a));
    say(j.reply, j.lang);
  } catch (e) {
    work.remove();
    bubble('agent error', 'I could not reach Gemini just now. Try again, or show this screen to any metro staff.');
  } finally { busy = false; document.body.classList.remove('thinking'); }
}

// ---- watching guard replies ----
let watching = null;
function watch() {
  if (watching) return;
  watching = setInterval(async () => {
    const r = await fetch(`/api/me/${SID}`); if (!r.ok) return;
    const j = await r.json();
    for (const h of j.help) {
      const el = document.querySelector(`[data-help="${h.id}"]`); if (!el) continue;
      const text = h.status === 'done' ? 'Done. Have a good journey.' : h.status === 'accepted' ? 'A guard accepted and is coming to you.' : 'Waiting for a guard to accept…';
      if (el.dataset.state !== h.status + (h.reply || '')) {
        el.dataset.state = h.status + (h.reply || '');
        el.textContent = text;
        if (h.reply && el.dataset.spoken !== h.reply) { el.dataset.spoken = h.reply; bubble('agent guard', h.reply); say(h.reply); }
      }
    }
    for (const rp of j.reports) {
      const el = document.querySelector(`[data-report="${rp.id}"]`);
      if (el) el.textContent = rp.status === 'fixed' ? 'Fixed. Thank you.' : rp.status === 'acknowledged' ? 'Staff acknowledged it.' : 'Open: station staff see it now.';
    }
    if (!j.help.some(h => h.status !== 'done') && !j.reports.some(r => r.status !== 'fixed')) { clearInterval(watching); watching = null; }
  }, 2500);
}

// ---- mic: hold to talk, or tap to start and tap to send ----
let rec = null, stream = null, t0 = 0, toggled = false;
const mic = $('#mic');
async function startRec() {
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { bubble('agent error', 'The microphone is blocked. Type instead, below.'); $('#text').focus(); return false; }
  const chunks = [];
  rec = new MediaRecorder(stream);
  rec.ondataavailable = e => chunks.push(e.data);
  rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); const b = new Blob(chunks, { type: rec.mimeType }); rec = null; mic.classList.remove('rec'); if (b.size > 1500) send({ audio: b }); };
  rec.start(); mic.classList.add('rec'); return true;
}
function stopRec() { if (rec && rec.state === 'recording') rec.stop(); toggled = false; }
mic.addEventListener('pointerdown', async e => {
  e.preventDefault();
  if (busy) return;
  if (rec) return stopRec();
  t0 = Date.now(); await startRec();
});
mic.addEventListener('pointerup', () => { if (!rec) return; if (Date.now() - t0 < 400) { toggled = true; return; } if (!toggled) stopRec(); });
mic.addEventListener('keydown', async e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); rec ? stopRec() : await startRec(); } });

// ---- photo ----
function clearPhoto() { photo = null; $('#photo-chip').hidden = true; $('#photo').value = ''; }
$('#photo').addEventListener('change', async e => {
  const f = e.target.files[0]; if (!f) return;
  const img = await createImageBitmap(f);
  const s = Math.min(1, 1024 / Math.max(img.width, img.height));
  const c = Object.assign(document.createElement('canvas'), { width: img.width * s, height: img.height * s });
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
  photo = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.85));
  $('#photo-chip img').src = URL.createObjectURL(photo); $('#photo-chip').hidden = false;
});
$('#photo-clear').addEventListener('click', clearPhoto);

$('#form').addEventListener('submit', e => { e.preventDefault(); const t = $('#text').value.trim(); if (t || photo) { $('#text').value = ''; send({ text: t }); } });
document.querySelectorAll('[data-try]').forEach(b => b.addEventListener('click', () => send({ text: b.dataset.try })));

// ---- start: stations, then the recorded example ----
async function start() {
  const j = await (await fetch('/api/stations')).json();
  STATIONS = j.stations; CONFIG = j;
  const sel = $('#station');
  sel.innerHTML = STATIONS.map(s => `<option value="${esc(s.name)}"${s.name === station ? ' selected' : ''}>${esc(s.name_mr)} · ${esc(s.name)}</option>`).join('');
  sel.addEventListener('change', () => { station = sel.value; localStorage.oneStopStation = station; redraw(); });
  redraw();
  try {
    const rp = await (await fetch('/static/replay.json')).json();
    $('#replay-note').hidden = false; $('#replay-note').textContent = rp.note;
    for (const turn of rp.turns) {
      bubble('rider', turn.heard);
      bubble('agent', turn.reply, `<div class="tools">${turn.trace.map(t => `<span class="tool">${esc(t.tool)}</span>`).join('')}</div>`);
      turn.actions.forEach(a => renderAction(a, { replay: true, qr: rp.qr || {} }));
    }
  } catch { /* no recording yet */ }
}
$('#clear').addEventListener('click', () => { log.innerHTML = ''; results.innerHTML = ''; route = []; redraw(); $('#replay-note').hidden = true; });
start();
