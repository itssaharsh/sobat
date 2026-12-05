const $ = s => document.querySelector(s);
const MSG = { // reason -> [Marathi, English]
  bad_signature: ['अवैध तिकीट', 'Invalid ticket (bad signature)'],
  wrong_station: ['चुकीचे स्टेशन', 'Wrong station for this ticket'],
  already_used: ['तिकीट वापरलेले आहे', 'Ticket already used'],
  already_inside: ['आधीच आत आहे', 'Already inside'],
  not_entered: ['प्रवेश नोंदवलेला नाही', 'Never scanned in at entry'],
};
let dir = 'in', busy = false, last = '';

fetch('/api/stations').then(r => r.json()).then(d => {
  const sel = $('#station');
  d.stations.forEach(s => sel.add(new Option(`${s.name_mr || ''} · ${s.name}`, s.name)));
  try { sel.value = localStorage.getItem('gateStation') || sel.value; } catch { }
  const q = new URLSearchParams(location.search); // opened from a rider's ticket: prefill and check once
  if (q.get('station')) sel.value = q.get('station');
  if (q.get('code')) { check(q.get('code')); history.replaceState(null, '', '/gate'); }
});
$('#station').onchange = e => { try { localStorage.setItem('gateStation', e.target.value); } catch { } };
document.querySelectorAll('[data-dir]').forEach(b => b.onclick = () => {
  dir = b.dataset.dir;
  document.querySelectorAll('[data-dir]').forEach(x => x.setAttribute('aria-pressed', x === b));
});

function show(cls, mr, en, small = '') {
  const p = $('#plate'); p.className = 'plate ' + cls;
  const t = document.createElement('b'); t.lang = 'mr'; t.textContent = mr;
  const e = document.createElement('span'); e.textContent = en;
  const s = document.createElement('small'); s.textContent = small;
  p.replaceChildren(t, e, s);
}

async function check(code) {
  code = code.trim(); if (!code) return;
  try {
    const r = await fetch('/api/tickets/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code, station: $('#station').value, direction: dir }) });
    const d = await r.json();
    const route = d.ticket ? `${d.ticket.from} → ${d.ticket.to}` : '';
    if (d.ok) dir === 'in' ? show('ok', 'प्रवेश', 'Entry OK', route) : show('ok', 'निर्गमन', 'Exit OK', route);
    else { const [mr, en] = MSG[d.reason] || ['नाकारले', 'Rejected']; show('bad', mr, en, route); }
  } catch { show('bad', 'नेटवर्क त्रुटी', 'Network error, try again'); }
}

$('#paste').onsubmit = e => { e.preventDefault(); check($('#code').value); $('#code').value = ''; };

function loadJsQR() {
  return new Promise((ok, no) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js'; // pinned
    s.onload = () => ok(window.jsQR); s.onerror = no; document.head.append(s);
  });
}

async function startCam() {
  try {
    const v = $('#video');
    v.srcObject = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    await v.play(); $('.cam').classList.add('on');
    const det = 'BarcodeDetector' in window ? new BarcodeDetector({ formats: ['qr_code'] }) : null;
    const jsQR = det ? null : await loadJsQR();
    const cv = document.createElement('canvas'), cx = cv.getContext('2d', { willReadFrequently: true });
    const tick = async () => {
      let code = '';
      if (v.videoWidth && !busy) {
        try {
          if (det) code = (await det.detect(v))[0]?.rawValue || '';
          else { cv.width = v.videoWidth; cv.height = v.videoHeight; cx.drawImage(v, 0, 0); const i = cx.getImageData(0, 0, cv.width, cv.height); code = jsQR(i.data, i.width, i.height)?.data || ''; }
        } catch { }
        if (code && code !== last) { busy = true; await check(code); setTimeout(() => { busy = false; }, 1500); }
        last = code;
      }
      setTimeout(tick, 200);
    };
    tick();
  } catch { $('#cam-note').textContent = 'Camera unavailable. Paste the code below. · कॅमेरा नाही, कोड टाका.'; }
}
$('#cam-btn').onclick = startCam;
