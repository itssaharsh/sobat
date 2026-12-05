// The Pink Line drawn from OpenStreetMap coordinates: stations, a lit route, and pins.
export function drawLine(svg, stations, { route = [], pins = {}, labels = [], onPick } = {}) {
  const W = 1000, H = 420, pad = 60;
  const lons = stations.map(s => s.lon), lats = stations.map(s => s.lat);
  const [x0, x1, y0, y1] = [Math.min(...lons), Math.max(...lons), Math.min(...lats), Math.max(...lats)];
  const k = Math.min((W - 2 * pad) / (x1 - x0), (H - 2 * pad) / (y1 - y0));
  const ox = (W - (x1 - x0) * k) / 2, oy = (H - (y1 - y0) * k) / 2;
  const P = s => [ox + (s.lon - x0) * k, H - (oy + (s.lat - y0) * k)];
  const pts = stations.map(P);
  const lit = new Set(route);
  const idx = route.map(n => stations.findIndex(s => s.name === n)).filter(i => i >= 0);
  const seg = idx.length > 1 ? stations.slice(Math.min(...idx), Math.max(...idx) + 1).map(P) : [];
  const show = new Set([stations[0].name, stations.at(-1).name, ...labels, ...(route.length ? [route[0], route.at(-1)] : []), ...Object.keys(pins)]);
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.innerHTML = `
    <polyline class="line-base" points="${pts.map(p => p.join(',')).join(' ')}"/>
    ${seg.length ? `<polyline class="line-lit" pathLength="1" points="${seg.map(p => p.join(',')).join(' ')}"/>` : ''}
    ${stations.map((s, i) => {
      const [x, y] = pts[i]; const on = lit.has(s.name); const pin = pins[s.name];
      const lab = show.has(s.name) ? `<text class="st-label${on ? ' on' : ''}" x="${x}" y="${y - 16}" text-anchor="middle">${s.name_mr || s.name}</text>` : '';
      const pinEl = pin ? `<g class="pin pin-${pin.kind}" transform="translate(${x},${y})"><circle class="pulse" r="18"/><circle r="11"/><text y="4" text-anchor="middle">${pin.count}</text></g>` : '';
      return `<g class="st${on ? ' on' : ''}" data-name="${s.name}"><title>${s.name}</title><circle cx="${x}" cy="${y}" r="${on ? 7 : 5}"/>${lab}</g>${pinEl}`;
    }).join('')}`;
  if (onPick) svg.querySelectorAll('.st').forEach(g => g.addEventListener('click', () => onPick(g.dataset.name)));
}
