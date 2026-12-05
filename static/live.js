// Live conversation: mic -> /api/live (PCM16 16 kHz) and model audio (PCM16 24 kHz) -> speakers.
const WORKLET = `
class Cap extends AudioWorkletProcessor {
  constructor() { super(); this.buf = []; this.n = 0; this.pos = 0; this.last = 0; }
  process(inputs) {
    const x = inputs[0][0];
    if (!x) return true;
    const step = sampleRate / 16000;  // linear-interpolated downsample to 16 kHz
    for (; this.pos < x.length; this.pos += step) {
      const i = Math.floor(this.pos), f = this.pos - i;
      const a = i < 0 ? this.last : x[i], b = x[Math.min(i + 1, x.length - 1)];
      this.buf.push(a + (b - a) * f);
    }
    this.pos -= x.length; this.last = x[x.length - 1];
    if (this.buf.length >= 1600) {  // ~100 ms
      const out = new Int16Array(this.buf.length);
      for (let k = 0; k < out.length; k++) out[k] = Math.max(-1, Math.min(1, this.buf[k])) * 32767;
      this.buf = [];
      this.port.postMessage(out.buffer, [out.buffer]);
    }
    return true;
  }
}
registerProcessor('cap', Cap);`;

let L = null;

export async function startLive({ session, station, onHeard, onSaid, onAction, onState }) {
  if (L) stopLive();
  const state = (s) => onState && onState(s);
  state('connecting');
  const cur = (L = { playing: new Set(), next: 0, closed: false, onState });
  try {
    cur.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    if (cur.closed) return release(cur);  // stopped while the mic permission was pending
    cur.ctx = new AudioContext();
    await cur.ctx.resume();
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
    await cur.ctx.audioWorklet.addModule(url);
    URL.revokeObjectURL(url);
    if (cur.closed) return release(cur);
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const q = new URLSearchParams({ session, station: station || '' });
    cur.ws = new WebSocket(`${proto}://${location.host}/api/live?${q}`);
    cur.ws.binaryType = 'arraybuffer';
    await new Promise((res, rej) => { cur.ws.onopen = res; cur.ws.onerror = () => rej(new Error('connection failed')); });
    if (cur.closed) return release(cur);
    cur.ws.onclose = () => { if (L === cur) { stopLive(); } };
    cur.ws.onmessage = (e) => {
      if (e.data instanceof ArrayBuffer) return play(cur, e.data);
      const m = JSON.parse(e.data);
      if (m.type === 'heard') onHeard && onHeard(m.text);
      else if (m.type === 'said') { state('speaking'); onSaid && onSaid(m.text); }
      else if (m.type === 'action') onAction && onAction(m.action);
      else if (m.type === 'interrupted') { flush(cur); state('listening'); }
      else if (m.type === 'turn_complete') state('listening');
      else if (m.type === 'error') { state('error:' + m.message); }
    };
    const src = cur.ctx.createMediaStreamSource(cur.stream);
    cur.node = new AudioWorkletNode(cur.ctx, 'cap');
    cur.node.port.onmessage = (e) => { if (cur.ws.readyState === 1) cur.ws.send(e.data); };
    src.connect(cur.node);  // no connection to destination: the mic is never played back
    state('listening');
  } catch (err) {
    if (cur.closed) return;  // the rider already stopped it
    stopLive();
    state('error:' + (err.message || err));
    throw err;
  }
}

function play(cur, buf) {
  const pcm = new Int16Array(buf.slice(0, buf.byteLength & ~1));
  const f = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 32768;
  const ab = cur.ctx.createBuffer(1, f.length, 24000);
  ab.copyToChannel(f, 0);
  const s = cur.ctx.createBufferSource();
  s.buffer = ab;
  s.connect(cur.ctx.destination);
  cur.next = Math.max(cur.next, cur.ctx.currentTime + 0.03);  // gapless: chain each chunk at the previous end
  s.start(cur.next);
  cur.next += ab.duration;
  cur.playing.add(s);
  s.onended = () => cur.playing.delete(s);
}

function flush(cur) {  // barge-in: drop everything queued
  cur.playing.forEach((s) => { try { s.stop(); } catch (e) { /* already ended */ } });
  cur.playing.clear();
  cur.next = 0;
}

export function stopLive() {
  const cur = L;
  if (!cur) return;
  L = null;
  cur.closed = true;
  try { if (cur.ws && cur.ws.readyState === 1) cur.ws.send(JSON.stringify({ type: 'stop' })); } catch (e) { /* closing */ }
  release(cur);
  if (cur.onState) cur.onState('idle');
}

function release(cur) {  // free whatever was opened so far (also used when stop arrives mid-connect)
  try { cur.ws && cur.ws.close(); } catch (e) { /* closing */ }
  try { cur.node && cur.node.disconnect(); } catch (e) { /* closing */ }
  flush(cur);
  cur.stream && cur.stream.getTracks().forEach((t) => t.stop());
  cur.ctx && cur.ctx.state !== 'closed' && cur.ctx.close().catch(() => {});
}
