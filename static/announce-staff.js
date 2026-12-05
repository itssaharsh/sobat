// Staff side: "Announce · घोषणा" panel. Hold to talk or type; the server returns Marathi, Hindi and English.
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const KIND = { info: 'Info · सूचना', delay: 'Delay · विलंब', emergency: 'Emergency · आणीबाणी' };
  const panel = document.createElement('section');
  panel.id = 'ann-panel';
  panel.innerHTML = `<h2>घोषणा<small>Announce to riders</small></h2>
    <div class="a-body">
      <textarea id="a-text" rows="2" maxlength="400" aria-label="Announcement text" placeholder="येथे लिहा किंवा धरून बोला… Type, or hold to talk"></textarea>
      <div class="a-row">
        <label>Station · स्थानक<select id="a-station"><option value="all">All stations · सर्व स्थानके</option></select></label>
        <label>Kind · प्रकार<select id="a-kind"><option value="info">Info · सूचना</option><option value="delay">Delay · विलंब</option><option value="emergency">Emergency · आणीबाणी</option></select></label>
      </div>
      <div class="a-row"><button id="a-mic" class="a-mic" type="button">🎙 धरून बोला · Hold to talk</button><button id="a-send" type="button">पाठवा · Send</button></div>
      <p id="a-msg" class="a-msg" role="status"></p>
    </div><div id="ann-list"></div>`;
  document.querySelector('#queue').before(panel);
  const $ = s => panel.querySelector(s);
  const msg = t => { $('#a-msg').textContent = t || ''; };

  async function send({ text, audio }) {
    const f = new FormData();
    f.append('station', $('#a-station').value); f.append('kind', $('#a-kind').value);
    if (text) f.append('text', text); if (audio) f.append('audio', audio, 'announce.webm');
    $('#a-send').disabled = true; msg('Gemini is translating… अनुवाद सुरू आहे…');
    try {
      const r = await fetch('/api/announce', { method: 'POST', body: f });
      if (!r.ok) throw 0;
      $('#a-text').value = ''; msg('');
    } catch { msg('Not sent. Try again · पाठवले नाही, पुन्हा प्रयत्न करा'); }
    $('#a-send').disabled = false; load();
  }
  $('#a-send').onclick = () => {
    const t = $('#a-text').value.trim();
    if (!t) return msg('Type or speak first · आधी लिहा किंवा बोला');
    if ($('#a-kind').value === 'emergency' && !confirm('Send an EMERGENCY announcement to riders?')) return;
    send({ text: t });
  };

  // hold to talk (same shape as the reply mic in staff.js, plus pointercancel and release before the stream starts)
  const mic = $('#a-mic'), IDLE = mic.textContent;
  let rec = null, held = false;
  const release = () => {
    held = false;
    if (rec?.state === 'recording') rec.stop();
    removeEventListener('pointerup', release); removeEventListener('pointercancel', release);
  };
  mic.addEventListener('pointerdown', async e => {
    e.preventDefault();
    if (held || rec) return;
    held = true;
    addEventListener('pointerup', release); addEventListener('pointercancel', release);
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { release(); return msg('Microphone blocked: type instead · माइक बंद आहे'); }
    if (!held) { stream.getTracks().forEach(t => t.stop()); return; }  // let go before the stream started
    const chunks = [];
    rec = new MediaRecorder(stream);
    rec.ondataavailable = ev => chunks.push(ev.data);
    rec.onstop = () => {
      stream.getTracks().forEach(t => t.stop());
      const type = rec.mimeType; rec = null; mic.classList.remove('rec'); mic.textContent = IDLE;
      const blob = new Blob(chunks, { type });
      if (blob.size > 1500) send({ audio: blob });
    };
    rec.start(); mic.classList.add('rec'); mic.textContent = 'ऐकत आहे… सोडा · Release to send';
  });

  async function load() {
    try {
      const j = await (await fetch('/api/announcements')).json();
      $('#ann-list').innerHTML = j.items.slice().reverse().map(a => `<article class="${esc(a.kind)}">
        <div class="a-meta">${esc(KIND[a.kind])} · ${a.station === 'all' ? 'All stations' : esc(a.station)} · ${new Date(a.ts * 1000).toLocaleTimeString()}</div>
        <p lang="mr">${esc(a.texts.mr)}</p><p lang="hi">${esc(a.texts.hi)}</p><p lang="en">${esc(a.texts.en)}</p></article>`).join('');
    } catch { /* offline banner is staff.js's job */ }
  }

  (async () => {
    const sel = $('#a-station');
    try {
      const st = (await (await fetch('/api/stations')).json()).stations;
      sel.insertAdjacentHTML('beforeend', st.map(s => `<option value="${esc(s.name)}">${esc(s.name_mr)} · ${esc(s.name)}</option>`).join(''));
    } catch { /* "all" still works */ }
    const want = new URLSearchParams(location.search).get('station');
    if ([...sel.options].some(o => o.value === want)) sel.value = want;
    document.querySelector('#only')?.addEventListener('change', e => { if ([...sel.options].some(o => o.value === e.target.value) && e.target.value) sel.value = e.target.value; });
    load(); setInterval(load, 5000);
  })();
})();
