// Rider side: poll station announcements, show a signage strip on the plaque, speak it unless muted.
(() => {
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const LABEL = { info: ['सूचना', 'Notice'], delay: ['विलंब', 'Delay'], emergency: ['आणीबाणी', 'Emergency'] };
  const plaque = document.querySelector('.plaque');
  const strip = document.createElement('div');
  strip.id = 'ann'; strip.setAttribute('role', 'alert'); strip.hidden = true;
  plaque.prepend(strip);
  let since = 0, first = true, audio = null;

  async function speak(text, lang) {
    if (!text || document.querySelector('#mute')?.checked) return;
    try {
      const r = await fetch('/api/speak', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, lang }) });
      if (!r.ok) return;
      audio?.pause();
      audio = new Audio(URL.createObjectURL(await r.blob()));
      audio.play().catch(() => {});  // the strip stays on screen if the browser blocks autoplay
    } catch { /* text is enough */ }
  }

  function show(a) {
    const lang = ['mr', 'hi', 'en'].includes(document.body.dataset.lang) ? document.body.dataset.lang : 'mr';
    const [mr, en] = LABEL[a.kind];
    strip.className = 'ann-' + a.kind;
    strip.innerHTML = `<div class="ann-k"><span lang="mr">${mr}</span><span>${en}${a.station === 'all' ? '' : ' · ' + esc(a.station)}</span>
      <button type="button" aria-label="Dismiss · बंद करा">×</button></div>
      <p class="ann-big" lang="${lang}">${esc(a.texts[lang])}</p>
      ${lang === 'en' ? '' : `<p class="ann-en">${esc(a.texts.en)}</p>`}`;
    strip.hidden = false;
    strip.querySelector('button').onclick = () => { strip.hidden = true; audio?.pause(); };
    speak(a.texts[lang], lang);
  }

  async function poll() {
    try {
      const st = document.querySelector('#station')?.value || '';
      const r = await fetch(`/api/announcements?station=${encodeURIComponent(st)}&since=${since}`);
      if (!r.ok) return;
      let items = (await r.json()).items;
      if (!items.length) return;
      since = Math.max(...items.map(i => i.id));
      // on page load, ignore anything older than two minutes
      if (first) items = items.filter(i => Date.now() / 1000 - i.ts < 120);
      if (items.length) show(items.find(i => i.kind === 'emergency') || items[items.length - 1]);
    } catch { /* retry next tick */ } finally { first = false; }
  }
  poll(); setInterval(poll, 3000);
})();
