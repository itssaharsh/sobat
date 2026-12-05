import { drawLine } from './line.js';

const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ago = t => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? `${s}s ago` : `${Math.round(s / 60)} min ago`; };
let STATIONS = [], board = { help: [], reports: [], tickets: {} }, sig = '';

function pins() {
  const p = {};
  for (const h of board.help.filter(h => h.status !== 'done')) {
    const kind = (h.need || '').toUpperCase().startsWith('EMERGENCY') ? 'sos' : 'help';
    p[h.station] = { kind: p[h.station]?.kind === 'sos' ? 'sos' : kind, count: (p[h.station]?.count || 0) + 1 };
  }
  for (const r of board.reports.filter(r => r.status !== 'fixed')) {
    p[r.station] ||= { kind: 'report', count: 0 }; p[r.station].count++;
  }
  return p;
}

function helpCard(h) {
  const sos = (h.need || '').toUpperCase().startsWith('EMERGENCY');
  return `<article class="card req ${sos ? 'sos' : ''} st-${h.status}" data-id="${esc(h.id)}">
    <header><b lang="mr">${esc(h.station_mr || h.station)}</b><span>${esc(h.station)}</span><time>${ago(h.created)}</time></header>
    <h3>${esc(h.need)}</h3>
    <dl>${h.wearing ? `<dt>Wearing</dt><dd>${esc(h.wearing)}</dd>` : ''}${h.destination ? `<dt>Going to</dt><dd>${esc(h.destination)}</dd>` : ''}
      <dt>Said</dt><dd class="heard">“${esc(h.heard)}” <small>${esc(h.language || '')}</small></dd></dl>
    ${h.photo ? `<img class="ph" alt="rider's photo" src="${h.photo}">` : ''}
    ${h.reply ? `<p class="sent">Sent to rider: “${esc(h.reply)}”</p>` : ''}
    <div class="row">
      ${h.status === 'waiting' ? `<button class="btn" data-act="accepted">Accept</button>` : ''}
      ${h.status !== 'done' ? `<button class="btn ghost" data-act="done">Done</button>` : '<span class="done">Done</span>'}
      ${h.status !== 'done' ? `<button class="btn mic-reply" data-reply>Hold to reply in Marathi</button>` : ''}
    </div></article>`;
}

function reportCard(r) {
  return `<article class="card rep sev-${esc(r.severity)} st-${r.status}" data-rid="${esc(r.id)}">
    <header><b>${esc(r.station)}</b><span>${esc(r.category)} · ${esc(r.severity)}</span><time>${ago(r.created)}</time></header>
    <h3>${esc(r.description)}</h3>
    ${r.heard ? `<p class="heard">“${esc(r.heard)}”</p>` : ''}
    ${r.photo ? `<img class="ph" alt="reported photo" src="${r.photo}">` : ''}
    <div class="row">${r.status === 'open' ? `<button class="btn" data-ract="acknowledged">Acknowledge</button>` : ''}
      ${r.status !== 'fixed' ? `<button class="btn ghost" data-ract="fixed">Fixed</button>` : '<span class="done">Fixed</span>'}</div></article>`;
}

function render() {
  drawLine($('#map'), STATIONS, { pins: pins() });
  const open = board.help.filter(h => h.status !== 'done').length, rep = board.reports.filter(r => r.status !== 'fixed').length;
  $('#count-help').textContent = open; $('#count-rep').textContent = rep;
  $('#count-tix').textContent = board.tickets.count || 0; $('#count-rev').textContent = '₹' + (board.tickets.revenue_inr || 0);
  $('#queue').innerHTML = board.help.map(helpCard).join('') + board.reports.map(reportCard).join('') ||
    `<p class="empty">No riders waiting. Requests from the One Stop voice agent appear here with the rider's own words.</p>`;
}

async function poll() {
  try {
    const r = await fetch('/api/board'); if (!r.ok) throw 0;
    board = await r.json(); $('#offline').hidden = true;
    const s = JSON.stringify([board.help.map(h => [h.id, h.status, h.reply]), board.reports.map(r => [r.id, r.status]), board.tickets.count]);
    if (s !== sig && !recording) { sig = s; render(); }
  } catch { $('#offline').hidden = false; }
}

document.addEventListener('click', async e => {
  const b = e.target.closest('[data-act],[data-ract]'); if (!b) return;
  const card = b.closest('.card');
  const url = b.dataset.act ? `/api/help/${card.dataset.id}` : `/api/reports/${card.dataset.rid}`;
  await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: b.dataset.act || b.dataset.ract }) });
  poll();
});

// guard replies by voice: hold, speak Marathi, release; Gemini puts it into the rider's language
let rec = null, recording = false;
document.addEventListener('pointerdown', async e => {
  const b = e.target.closest('[data-reply]'); if (!b) return;
  e.preventDefault();
  const id = b.closest('.card').dataset.id;
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { const t = prompt('Type the reply'); if (t) reply(id, { text: t }); return; }
  const chunks = []; recording = true; b.classList.add('rec'); b.textContent = 'Listening… release to send';
  rec = new MediaRecorder(stream);
  rec.ondataavailable = ev => chunks.push(ev.data);
  rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); recording = false; reply(id, { audio: new Blob(chunks, { type: rec.mimeType }) }); };
  rec.start();
  const stop = () => { if (rec?.state === 'recording') rec.stop(); document.removeEventListener('pointerup', stop); };
  document.addEventListener('pointerup', stop);
});

async function reply(id, { text, audio }) {
  const f = new FormData(); if (text) f.append('text', text); if (audio) f.append('audio', audio, 'reply.webm');
  const card = document.querySelector(`[data-id="${id}"]`); card?.classList.add('sending');
  await fetch(`/api/help/${id}/reply`, { method: 'POST', body: f });
  sig = ''; poll();
}

(async () => {
  STATIONS = (await (await fetch('/api/stations')).json()).stations;
  render(); poll(); setInterval(poll, 2000); setInterval(() => !recording && render(), 30000);
})();
