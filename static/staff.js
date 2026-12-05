import { RS, SEV, closed, reportCard as repCard } from '/static/reports-staff.js';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ago = t => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`; };
const isSos = h => (h.need || '').toUpperCase().startsWith('EMERGENCY');
const MIC = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="2.5" width="6" height="12" rx="3" fill="currentColor"/><path d="M5 11a7 7 0 0014 0M12 18v3.5"/></svg>';
let STATIONS = [], board = { help: [], reports: [], tickets: {} }, sig = '';
let ONLY = new URLSearchParams(location.search).get('station') || '';  // one station's guards, or every station
const mine = x => !ONLY || stIndex(x.station) === stIndex(ONLY);

// board station strings look like "District Court (Pink Line)": match the longest station name inside
function stIndex(name) {
  const n = (name || '').toLowerCase(); let best = -1, len = 0;
  const exact = STATIONS.findIndex(s => s.name.toLowerCase() === n);  // "Maan" is not "Maan MIDC Circle - Phase 2"
  if (exact >= 0) return exact;
  STATIONS.forEach((s, i) => { const m = s.name.toLowerCase(); if ((n.includes(m) || m.includes(n)) && m.length > len && n) { best = i; len = m.length; } });
  return best;
}

function drawPillar(p) {
  const ol = $('#line');
  ol.innerHTML = STATIONS.map((s, i) => {
    const q = p[i];
    return `<li class="st ${q ? 'on k-' + q.kind : ''}"><i></i><b lang="mr">${esc(s.name_mr)}</b><em title="${q ? q.count + ' open' : ''}">${q ? q.count : ''}</em></li>`;
  }).join('') + '<span class="glow"></span>';
  const lit = Object.keys(p).map(Number), g = ol.querySelector('.glow');
  const calm = !lit.length; document.body.classList.toggle('calm', calm);
  if (!calm) { const n = STATIONS.length - 1, a = Math.min(...lit), b = Math.max(...lit); g.style.top = (a / n * 100) + '%'; g.style.bottom = ((1 - b / n) * 100) + '%'; }
}

function pins() {
  const p = {};
  const add = (st, kind) => { const i = stIndex(st); if (i < 0) return; const q = p[i] ||= { kind, count: 0 }; q.count++; if (kind === 'sos') q.kind = 'sos'; else if (kind === 'help' && q.kind === 'report') q.kind = 'help'; };
  for (const h of board.help.filter(h => h.status !== 'done' && mine(h))) add(h.station, isSos(h) ? 'sos' : 'help');
  for (const r of board.reports.filter(r => !closed(r) && mine(r))) add(r.station, 'report');
  return p;
}

// Accept -> Reply -> Done: the next step is the one big button, the rest stay small
function helpActions(h) {
  if (h.status === 'done') return '<span class="done">Done</span>';
  const step = h.status === 'waiting' ? 'accept' : h.reply ? 'done' : 'reply';
  const accept = step === 'accept' ? '<button class="btn big" data-act="accepted">1 · Accept<small lang="mr">स्वीकारा</small></button>' : '';
  const mic = `<button class="mic-reply ${step === 'reply' ? '' : 'sub'}" data-reply aria-label="Hold to reply in Marathi"><span class="ic">${MIC}</span><span class="t">${step === 'reply' ? '2 · ' : ''}धरून मराठीत उत्तर द्या<small>Hold to reply in Marathi</small></span></button><button class="typed" data-type-reply>किंवा लिहा · or type a reply</button>`;
  const done = `<button class="btn ${step === 'done' ? 'big' : 'ghost sm'}" data-act="done">${step === 'done' ? '3 · Done<small lang="mr">पूर्ण</small>' : 'Done'}</button>`;
  const [first, ...rest] = step === 'accept' ? [accept, mic, done] : step === 'reply' ? [mic, done] : [done, mic];
  return first + `<details class="more"><summary>More <span lang="mr">अधिक</span></summary>${rest.join('')}</details>`;
}

function helpCard(h) {
  const sos = isSos(h), actions = helpActions(h);
  return `<article class="card req ${sos ? 'sos' : ''} st-${esc(h.status)}" data-id="${esc(h.id)}">
    <div class="kick"><span>${sos ? 'Emergency' : 'Help request'}<span class="pill ${h.status === 'waiting' ? '' : 'ok'}">${esc(h.status)}</span></span><time>${ago(h.created)}</time></div>
    <h2 lang="mr">${esc(h.station_mr || h.station)}<small>${esc(h.station)}</small></h2>
    <p class="need">${esc(h.need)}</p>
    ${h.wearing || h.destination ? `<p class="meta">${h.wearing ? `<span><b>Wearing</b>${esc(h.wearing)}</span>` : ''}${h.destination ? `<span><b>Going to</b>${esc(h.destination)}</span>` : ''}</p>` : ''}
    <p class="said">“${esc(h.heard)}”${h.language ? `<small>${esc(h.language)}</small>` : ''}</p>
    ${h.photo ? `<img class="ph" alt="rider's photo" src="${esc(h.photo)}">` : ''}
    ${h.reply ? `<p class="sent"><b>Sent to rider (in their language)</b>“${esc(h.reply)}”</p>` : ''}
    ${actions}
  </article>`;
}

// report actions come from reports-staff.js: keep the first as the big button and fold the rest under "More"
const reportCard = r => repCard(r, STATIONS[stIndex(r.station)]?.name_mr).replace(/<div class="row">([\s\S]*)<\/div><\/article>$/, (m, inner) => {
  const btns = inner.match(/<button[\s\S]*?<\/button>|<span class="done">[\s\S]*?<\/span>/g) || [];
  if (btns.length <= 2) return m;
  const [a, ...rest] = btns;
  return `<div class="row">${a.replace(/class="btn( ghost)?"/, 'class="btn big"')}<details class="more"><summary>More <span lang="mr">अधिक</span></summary><div class="row">${rest.join('')}</div></details></div></article>`;
});

// emergencies and critical reports first, finished last; reports by severity then oldest, help newest first
const rank = x => (x.status === 'done' || closed(x)) ? 2 : x.need && isSos(x) || x.severity === 'critical' ? 0 : 1;
const EMPTY = `<section class="empty"><div class="halo"></div><p class="kicker">शांत · All calm</p>
  <h2><em>No riders</em> waiting.</h2><p class="mr" lang="mr">सध्या कोणीही मदतीची वाट पाहत नाही.</p>
  <p>Requests from the Sobat voice agent appear here with the rider's own words.</p></section>`;

function render() {
  drawPillar(pins());
  const help = board.help.filter(mine), reports = board.reports.filter(mine);
  const open = help.filter(h => h.status !== 'done').length, rep = reports.filter(r => !closed(r)).length;
  $('#count-help').textContent = open; $('#count-rep').textContent = rep;
  $('.c-help').classList.toggle('on', open > 0); $('.c-rep').classList.toggle('on', rep > 0);
  $('#count-tix').textContent = board.tickets.count || 0; $('#count-rev').textContent = '₹' + (board.tickets.revenue_inr || 0);
  const items = [...help.map(h => ({ x: h, c: helpCard(h) })), ...reports.map(r => ({ x: r, c: reportCard(r) }))]
    .sort((a, b) => rank(a.x) - rank(b.x) || (SEV[b.x.severity] ?? -1) - (SEV[a.x.severity] ?? -1) || (a.x.severity ? a.x.created - b.x.created : b.x.created - a.x.created));
  $('#queue').innerHTML = items.map(i => i.c).join('') || EMPTY;
}

async function poll() {
  try {
    const r = await fetch('/api/board'); if (!r.ok) throw 0;
    board = await r.json(); $('#offline').hidden = true;
    const s = JSON.stringify([board.help.map(h => [h.id, h.status, h.reply, h.heard, h.language, h.guard]), board.reports.map(r => [r.id, r.status, r.heard, r.riders]), board.tickets.count]);
    if (s !== sig && !recording) { sig = s; render(); }
  } catch { $('#offline').hidden = false; }
}

document.addEventListener('click', async e => {
  const tr = e.target.closest('[data-type-reply]');
  if (tr) { const t = prompt('Reply to the rider (Marathi, Hindi or English)'); if (t?.trim()) reply(tr.closest('.card').dataset.id, { text: t.trim() }); return; }
  const b = e.target.closest('[data-act],[data-ract]'); if (!b) return;
  const card = b.closest('.card');
  const url = b.dataset.act ? `/api/help/${card.dataset.id}` : `/api/reports/${card.dataset.rid}`;
  await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: b.dataset.act || b.dataset.ract }) });
  poll();
});

// guard replies by voice: hold, speak Marathi, release; Gemini puts it into the rider's language
let rec = null, recording = false, starting = false;
document.addEventListener('pointerdown', async e => {
  const b = e.target.closest('[data-reply]'); if (!b) return;
  e.preventDefault();
  if (recording || starting) return;
  const id = b.closest('.card').dataset.id;
  // listen for the release before the (slow, possibly prompting) getUserMedia, or a quick release is missed and the mic stays open
  let held = true;
  const up = () => { held = false; if (rec?.state === 'recording') rec.stop(); };
  document.addEventListener('pointerup', up, { once: true }); document.addEventListener('pointercancel', up, { once: true });
  let stream; starting = true;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { starting = false; const t = prompt('Type the reply (Marathi)'); if (t) reply(id, { text: t }); return; }
  starting = false;
  if (!held) { stream.getTracks().forEach(t => t.stop()); return; }
  const chunks = []; recording = true; b.classList.add('rec'); b.querySelector('.t').innerHTML = 'ऐकत आहे… सोडल्यावर पाठवा<small>Listening… release to send</small>';
  rec = new MediaRecorder(stream);
  rec.ondataavailable = ev => chunks.push(ev.data);
  rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); recording = false; reply(id, { audio: new Blob(chunks, { type: rec.mimeType }) }); };
  rec.start();
});

async function reply(id, { text, audio }) {
  const f = new FormData(); if (text) f.append('text', text); if (audio) f.append('audio', audio, 'reply.webm');
  const card = document.querySelector(`[data-id="${id}"]`); card?.classList.add('sending');
  try {
    const r = await fetch(`/api/help/${id}/reply`, { method: 'POST', body: f });
    if (!r.ok) throw 0;
  } catch { alert('Reply not sent. Try again. · उत्तर पाठवता आले नाही, पुन्हा प्रयत्न करा.'); }
  sig = ''; poll();
}

RS.refresh = () => { sig = ''; poll(); };
(async () => {
  STATIONS = (await (await fetch('/api/stations')).json()).stations;
  const sel = $('#only');
  sel.insertAdjacentHTML('beforeend', STATIONS.map(s => `<option value="${esc(s.name)}">${esc(s.name_mr)} · ${esc(s.name)}</option>`).join(''));
  sel.value = STATIONS.some(s => s.name === ONLY) ? ONLY : (ONLY = '');
  sel.addEventListener('change', () => { ONLY = sel.value; history.replaceState(null, '', ONLY ? `?station=${encodeURIComponent(ONLY)}` : location.pathname); render(); });
  render(); poll(); setInterval(poll, 2000); setInterval(() => !recording && render(), 30000);
})();
