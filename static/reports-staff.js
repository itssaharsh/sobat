// Staff report card: triage fields, rider count, timeline, and the assign / found actions.
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ago = t => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`; };
export const SEV = { low: 0, medium: 1, high: 2, critical: 3 };
export const closed = r => r.status === 'fixed' || r.status === 'found';
const FLOWI = r => ['open', 'triaged', 'sent_to_authority', 'acknowledged', 'assigned', 'fixed'].indexOf(r.status);
const EV = { email_sent: 'Email sent', call_placed: 'Call placed', call_answered: 'Answered', acknowledged_by_authority: 'Pressed 1, acknowledged', call_completed: 'Call ended', 'call_no-answer': 'No answer', call_busy: 'Busy', call_failed: 'Call failed' };
export const RS = { refresh: () => {} };  // staff.js sets refresh to re-poll the board

export function reportCard(r, mr) {
  const lost = r.category === 'lost_and_found', crit = r.severity === 'critical';
  return `<article class="card rep ${crit && !closed(r) ? 'sos' : ''} sev-${esc(r.severity)} st-${esc(r.status)}" data-rid="${esc(r.id)}">
    <div class="kick"><span>${lost ? 'Lost item' : 'Report'} · ${esc((r.category || '').replace(/_/g, ' '))}<span class="pill">${esc(r.severity)}</span>${r.riders > 1 ? `<span class="pill">${r.riders} riders</span>` : ''}</span><time>${ago(r.created)}</time></div>
    <h2 lang="mr">${esc(mr || r.station)}<small>${esc(r.station)}${r.location_hint ? ' · ' + esc(r.location_hint) : ''}</small></h2>
    <p class="need">${esc(r.description)}</p>
    ${r.object || r.problem ? `<p class="meta">${r.object ? `<span><b>Object</b>${esc(r.object)}</span>` : ''}${r.problem ? `<span><b>Problem</b>${esc(r.problem)}</span>` : ''}</p>` : ''}
    ${r.suggested_action ? `<p class="meta"><span><b>Suggested</b>${esc(r.suggested_action)}</span></p>` : ''}
    ${r.heard ? `<p class="said">“${esc(r.heard)}”</p>` : ''}
    ${r.photo ? `<img class="ph" alt="reported photo" src="${r.photo}">` : ''}
    <p class="meta">${(r.timeline || []).map(t => `<span><b>${esc(EV[t.status] || t.status)}</b>${new Date(t.t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}${t.name ? ' · ' + esc(t.name) : ''}</span>`).join('')}</p>
    ${r.found_at ? `<p class="sent"><b>Rider sees</b>${esc(r.found_at)}</p>` : ''}
    <div class="row">${FLOWI(r) < 3 ? `<button class="btn" data-ract="acknowledged">Acknowledge</button>` : ''}
      ${FLOWI(r) < 2 ? `<button class="btn ghost" data-rs="send">Send to Maha-Metro</button><button class="btn ghost" data-rs="sent_to_authority">Mark sent</button>` : ''}
      ${FLOWI(r) < 5 && !(r.authority?.call && r.authority?.email) ? `<button class="btn ghost" data-rs="authority">Call + email authority</button>` : ''}
      ${FLOWI(r) < 4 ? `<button class="btn ghost" data-rs="assigned">Assign</button>` : ''}
      ${lost && !closed(r) ? `<button class="btn ghost" data-rs="found">Found, collect at counter</button>` : ''}
      ${closed(r) ? `<span class="done">${r.status === 'found' ? 'Found' : 'Fixed'}</span>` : `<button class="btn ghost" data-ract="fixed">Fixed</button>`}</div></article>`;
}

document.addEventListener('click', async e => {
  const b = e.target.closest('[data-rs]'); if (!b) return;
  let name;
  if (b.dataset.rs === 'assigned') { name = prompt('Assign to (staff name)'); if (!name?.trim()) return; }
  const rid = b.closest('.card').dataset.rid;
  if (b.dataset.rs === 'authority') {  // exact destinations first, then one explicit confirm for this report
    const p = await (await fetch(`/api/reports/${rid}/authority-plan`)).json();
    if (!p.ok) { alert(p.reason); return; }
    if (!confirm(`Send report ${rid} now?\n\nCall: ${p.call_to || 'none'}\nEmail: ${p.email_to || 'none'}\nPhoto: ${p.photo}`)) return;
    const res = await fetch(`/api/reports/${rid}/send-authority`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: true }) });
    if (!res.ok) alert((await res.json()).detail || 'Not sent');
    RS.refresh(); return;
  }
  if (b.dataset.rs === 'send') {  // adapter sends if configured; otherwise we get a prefilled link for a person to send
    const j = await (await fetch(`/api/reports/${rid}/send`, { method: 'POST' })).json();
    if (j.link) window.open(j.link, '_blank'); else if (j.detail) alert(j.detail);
    RS.refresh(); return;
  }
  const res = await fetch(`/api/reports/${rid}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: b.dataset.rs, name }) });
  if (!res.ok) alert((await res.json()).detail || 'Not allowed');
  RS.refresh();
});
