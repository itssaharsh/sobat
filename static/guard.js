// Guard handset (/guard): one guard at one station. Claims a rider's request, replies by voice, marks it done.
// Uses the same endpoints as the staff screen: GET /api/board, POST /api/help/{id}, POST /api/help/{id}/reply.
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const store = { get: k => { try { return localStorage.getItem(k) || ''; } catch { return ''; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { } } };
const SOS = /emergenc|sos|collaps|unconscious|faint|bleed|chest pain|बेहोश|आपत्काल|बेशुद्ध/i;
const LANG = { hi: 'हिंदी · Hindi', mr: 'मराठी · Marathi', en: 'English' };

let station = '', name = '', seen = new Set(), sig = '', busy = false, ctx = null, first = true;

fetch('/api/stations').then(r => r.json()).then(d => {
  const sel = $('#g-station');
  d.stations.forEach(s => sel.add(new Option(`${s.name_mr || ''} · ${s.name}`, s.name)));
  sel.value = new URLSearchParams(location.search).get('station') || store.get('guardStation') || sel.value;
  $('#g-name').value = store.get('guardName');
});

$('#g-start').onclick = () => {
  name = $('#g-name').value.trim(); station = $('#g-station').value;
  if (!name) { $('#g-name').focus(); return; }
  store.set('guardName', name); store.set('guardStation', station);
  try { ctx = new (window.AudioContext || window.webkitAudioContext)(); } catch { } // unlocked by this tap, so alerts can ring later
  $('#setup').hidden = true; $('#duty').hidden = false; $('#g-live').hidden = false;
  $('#g-where').textContent = station; $('#g-who').textContent = name;
  first = true; poll(); setInterval(poll, 2000);
};
$('#g-end').onclick = () => location.reload();

function ring() {
  navigator.vibrate?.([300, 150, 300, 150, 300]);
  if (!ctx) return;
  [0, .35, .7].forEach(t => { const o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = 880; g.gain.value = .2;
    o.connect(g).connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + .2); });
  let n = 0; const id = setInterval(() => { document.title = n++ % 2 ? 'Sobat · Guard' : '🔔 नवीन विनंती · New request'; if (n > 9) { clearInterval(id); document.title = 'Sobat · Guard'; } }, 600);
}

async function poll() {
  if (busy) return; // never redraw under a finger that is holding the mic
  let board; try { const r = await fetch('/api/board'); if (!r.ok) return; board = await r.json(); } catch { return; }
  const mine = board.help.filter(h => h.station === station && h.status !== 'done');
  const fresh = mine.filter(h => h.status === 'waiting' && !seen.has(h.id));
  fresh.forEach(h => seen.add(h.id));
  if (fresh.length && !first) ring();
  first = false;
  const s = JSON.stringify(mine.map(h => [h.id, h.status, h.guard, h.reply, h.heard, h.language]));
  if (s === sig) return; sig = s;
  mine.sort((a, b) => (SOS.test(b.need + ' ' + b.heard) - SOS.test(a.need + ' ' + a.heard)) || (a.created - b.created));
  $('#g-list').innerHTML = mine.length ? mine.map(h => card(h, board.now)).join('')
    : `<div class="g-empty"><b>शांत आहे</b><span>No riders waiting at ${esc(station)}. Keep this page open.</span></div>`;
}

function card(h, now) {
  const sos = SOS.test(`${h.need} ${h.heard}`), mins = Math.max(0, Math.round((now - h.created) / 60));
  const taken = h.status === 'accepted' && h.guard && h.guard !== name, ours = h.status === 'accepted' && !taken;
  const meta = [h.wearing && `<span><b>कपडे · Wearing</b>${esc(h.wearing)}</span>`, h.destination && `<span><b>जायचे · Going to</b>${esc(h.destination)}</span>`,
    h.language && `<span><b>भाषा · Speaks</b>${esc(LANG[h.language] || h.language)}</span>`].filter(Boolean).join('');
  const act = taken ? `<p class="g-note">${esc(h.guard)} जात आहेत · ${esc(h.guard)} is on the way</p>`
    : !ours ? `<button class="g-go" data-go>मी जातो<small>I'll go to this rider</small></button>`
    : `<button class="g-mic" data-mic><i>🎙</i><span>धरून मराठीत बोला<small>Hold and speak Marathi. The rider hears their language.</small></span></button>
       <div class="g-row"><button data-type>लिहा · Type a reply</button><button class="g-done" data-done>झाले · Done</button></div>`;
  return `<article class="g-card${sos ? ' sos' : ''}${ours ? ' mine' : ''}${taken ? ' taken' : ''}" data-id="${esc(h.id)}">
    <div class="g-kick"><span>${sos ? 'आपत्काल · Emergency' : 'मदत · Help'}${ours ? ' · तुमचे · Yours' : ''}</span><time>${mins ? mins + ' min ago' : 'now'}</time></div>
    <p class="g-need">${esc(h.need)}</p>${meta ? `<div class="g-meta">${meta}</div>` : ''}
    ${h.heard ? `<p class="g-said">“${esc(h.heard)}”${h.language ? `<small>${esc(h.language)}</small>` : ''}</p>` : ''}
    ${h.reply ? `<p class="g-sent"><b>प्रवाशाला पाठवले · Sent to the rider${h.reply_heard ? ` · you said “${esc(h.reply_heard)}”` : ''}</b>${esc(h.reply)}</p>` : ''}
    ${act}</article>`;
}

async function setStatus(id, status) {
  const r = await fetch(`/api/help/${encodeURIComponent(id)}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status, guard: name }) });
  if (r.status === 409) alert((await r.json()).detail + ' · दुसरा रक्षक आधीच जात आहे');
  sig = ''; poll();
}

async function reply(id, { text, audio }) {
  const f = new FormData(); if (text) f.append('text', text); if (audio) f.append('audio', audio, 'reply.webm');
  const el = document.querySelector(`[data-id="${CSS.escape(id)}"]`); el?.classList.add('sending');
  try { const r = await fetch(`/api/help/${encodeURIComponent(id)}/reply`, { method: 'POST', body: f }); if (!r.ok) throw 0; }
  catch { alert('उत्तर पाठवता आले नाही, पुन्हा प्रयत्न करा · Reply not sent, try again'); }
  busy = false; sig = ''; poll();
}

document.addEventListener('click', e => {
  const c = e.target.closest('.g-card'); if (!c) return;
  if (e.target.closest('[data-go]')) setStatus(c.dataset.id, 'accepted');
  if (e.target.closest('[data-done]')) setStatus(c.dataset.id, 'done');
  if (e.target.closest('[data-type]')) { const t = prompt('मराठीत उत्तर लिहा · Type the reply'); if (t?.trim()) reply(c.dataset.id, { text: t.trim() }); }
});

// hold to talk: listen for the release before getUserMedia resolves, or a quick release leaves the mic open
let rec = null;
document.addEventListener('pointerdown', async e => {
  const b = e.target.closest('[data-mic]'); if (!b || busy) return;
  e.preventDefault(); busy = true;
  const id = b.closest('.g-card').dataset.id;
  let held = true;
  const up = () => { held = false; if (rec?.state === 'recording') rec.stop(); };
  document.addEventListener('pointerup', up, { once: true }); document.addEventListener('pointercancel', up, { once: true });
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { busy = false; const t = prompt('मराठीत उत्तर लिहा · Type the reply'); if (t?.trim()) reply(id, { text: t.trim() }); return; }
  if (!held) { stream.getTracks().forEach(t => t.stop()); busy = false; return; }
  b.classList.add('rec'); b.querySelector('span').innerHTML = 'ऐकत आहे… सोडल्यावर पाठवा<small>Listening… release to send</small>';
  const chunks = []; rec = new MediaRecorder(stream);
  rec.ondataavailable = ev => chunks.push(ev.data);
  rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); reply(id, { audio: new Blob(chunks, { type: rec.mimeType }) }); };
  rec.start();
});
document.addEventListener('contextmenu', e => { if (e.target.closest('[data-mic]')) e.preventDefault(); });
