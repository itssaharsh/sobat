// Departures board: next trains at the selected station, counted down every second, refetched each minute.
const sel = document.getElementById('station');
const board = document.createElement('section');
board.className = 'dep';
board.setAttribute('aria-label', 'Next trains · पुढच्या गाड्या');
board.innerHTML = `<div class="dep-head"><span>पुढची गाडी · Next train</span><span class="dep-st"></span></div>
  <div class="dep-rows"></div><p class="dep-note"></p>`;
const rows = board.querySelector('.dep-rows'), note = board.querySelector('.dep-note'), stEl = board.querySelector('.dep-st');

// right-hand aside above #results; under the h1 on mobile
const mobile = matchMedia('(max-width: 700px)');
function place() {
  if (mobile.matches) document.querySelector('.plaque h1').after(board);
  else document.querySelector('aside').prepend(board);
}
mobile.addEventListener('change', place); place();

const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let shown = '', data = null, t0 = 0, lastFetch = 0;

async function load() {
  const name = sel.value; if (!name) return;
  shown = name; lastFetch = Date.now();
  try {
    const r = await fetch('/api/departures?station=' + encodeURIComponent(name));
    if (!r.ok || sel.value !== name) return;
    data = await r.json(); t0 = performance.now();
    stEl.textContent = data.station_mr ? `${data.station_mr} · ${data.station}` : data.station;
    note.textContent = `${data.note_mr} · ${data.note}`;
    draw();
  } catch { /* keep the last board; the next minute retries */ }
}

function draw() {
  if (!data) return;
  const el = (performance.now() - t0) / 1000;
  const toward = ['Maan', 'District Court'].map(t => data.departures.find(d => d.towards === t) || { towards: t, none: true });
  rows.innerHTML = toward.map(d => {
    const mr = d.towards_mr || (d.towards === 'Maan' ? 'मान' : 'जिल्हा न्यायालय');
    const head = `<div class="dep-to"><b lang="mr">${esc(mr)} कडे</b><i>towards ${esc(d.towards)}</i></div>`;
    if (d.none) return `<div class="dep-row">${head}<div class="dep-t dep-end" lang="mr">शेवटचे स्थानक<i>Terminus</i></div></div>`;
    const left = Math.max(0, d.seconds - el);
    const far = d.seconds > 3600;  // before the first train: show the clock time, not a long countdown
    const t = far ? `<span class="dep-clock">${esc(d.time)}</span><i>${d.next_day ? 'उद्या · tomorrow' : 'first train'}</i>`
      : `<span>${Math.floor(left / 60)}:${String(Math.floor(left % 60)).padStart(2, '0')}</span><i>min · मिनिट</i>`;
    return `<div class="dep-row">${head}<div class="dep-t${left < 60 && !far ? ' soon' : ''}">${t}</div></div>`;
  }).join('');
  if (data.departures.some(d => d.seconds - el <= 0) && Date.now() - lastFetch > 3000) load();
}

setInterval(() => {
  if (sel.value !== shown) load();
  else if (Date.now() - lastFetch >= 60000) load();
  draw();
}, 1000);
sel.addEventListener('change', load);
load();
