// Simulator: posts Twilio-format form fields to the real webhook and renders the TwiML that comes back.
const $ = id => document.getElementById(id);
const thread = $('thread'), fileEl = $('file');
const from = () => 'sim:' + $('phone').value.trim();

function bubble(who, body, media) {
  const d = document.createElement('div');
  d.className = 'msg ' + who;
  // linkify http(s) URLs as real nodes, never innerHTML
  body.split(/(https?:\/\/\S+)/).forEach(p => {
    if (/^https?:\/\//.test(p)) { const a = document.createElement('a'); a.href = p; a.target = '_blank'; a.textContent = p; d.append(a); }
    else d.append(p);
  });
  if (media) { const i = document.createElement('img'); i.src = media; i.alt = 'Media'; d.append(i); }
  thread.append(d);
  thread.scrollTop = thread.scrollHeight;
}

const readDataUrl = f => new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });

fileEl.onchange = () => { $('chip').textContent = fileEl.files[0] ? 'photo ready' : ''; };

$('f').onsubmit = async e => {
  e.preventDefault();
  const text = $('text').value.trim(), file = fileEl.files[0];
  if (!text && !file) return;
  const p = new URLSearchParams({ From: from(), Body: text, NumMedia: file ? '1' : '0' });
  if (file) { p.set('MediaUrl0', await readDataUrl(file)); p.set('MediaContentType0', file.type); }
  bubble('me', (file ? '[photo] ' : '') + text);
  $('text').value = ''; fileEl.value = ''; $('chip').textContent = '';
  try {
    const r = await fetch('/api/whatsapp/webhook', { method: 'POST', body: p });
    if (!r.ok) throw new Error(r.status);
    const xml = new DOMParser().parseFromString(await r.text(), 'application/xml');
    xml.querySelectorAll('Message').forEach(m => bubble('bot', m.querySelector('Body')?.textContent || '', m.querySelector('Media')?.textContent));
  } catch (err) { bubble('bot', 'Webhook error: ' + err.message); }
};

// messages the server pushes later (tickets after the /pay page)
setInterval(async () => {
  try {
    const r = await fetch('/api/whatsapp/outbox?phone=' + encodeURIComponent(from()));
    if (r.ok) (await r.json()).messages.forEach(m => bubble('bot', m.body, m.media));
  } catch {}
}, 2500);

bubble('bot', 'Hi, I am Sobat. Try: "ticket from Aundh to District Court for 2". Then tap the pay link, or say "हो".');
