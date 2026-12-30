// Small pure helpers for the status page (also loaded by tests/page.test.cjs).
(function(root){
  const SEVERITY = {
    3: {name: 'Nguy hiểm', color: '#c62828'},
    2: {name: 'Cảnh báo', color: '#ef8a00'},
    1: {name: 'Theo dõi', color: '#7a7f87'},
    0: {name: 'Bình thường', color: '#2e7d32'},
  };
  const KIND_NAMES = {
    storm: 'Bão, áp thấp', river: 'Lũ sông', flood: 'Lũ lụt', rain: 'Mưa lớn', wind: 'Gió mạnh',
    quake: 'Động đất', cold: 'Rét', heat: 'Nắng nóng', drought: 'Hạn hán',
  };

  const p2 = (n) => String(n).padStart(2, '0');

  function ddmm(day){
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(day || '');
    return m ? `${m[3]}/${m[2]}` : (day || '');
  }

  // 12345.6 -> "12.346" (Vietnamese thousands dot).
  function fmtInt(v){
    if(v == null || isNaN(v)) return '—';
    return String(Math.round(v)).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  }

  function timeAgo(d, now){
    const m = Math.floor(((now || Date.now()) - d.getTime()) / 60000);
    if(m < 1) return 'vừa xong';
    if(m < 60) return `${m} phút trước`;
    const h = Math.floor(m / 60);
    if(h < 24) return `${h} giờ trước`;
    return `${Math.floor(h / 24)} ngày trước`;
  }

  function esc(s){
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  }

  // The worst severity of the findings for one city on one day.
  function cellSeverity(findings, place, day){
    let worst = 0;
    for(const f of findings || []){
      if(f.place === place && f.date === day && ['rain', 'wind', 'cold', 'heat'].includes(f.kind)) worst = Math.max(worst, f.severity);
    }
    return worst;
  }

  // An SVG line chart of one river: the past days solid, the forecast dashed,
  // the ensemble's highest forecast as a light band, the flood levels as lines.
  function riverSvg(r, opts){
    const W = (opts && opts.width) || 320, H = (opts && opts.height) || 130;
    const pad = {l: 44, r: 8, t: 8, b: 18};
    const n = (r.dates || []).length;
    const vals = (r.q || []).concat(r.qmax || []).filter((v) => v != null);
    if(!n || !vals.length) return '';
    const t = r.thresholds || {};
    let top = Math.max(...vals, t.q2 || 0) * 1.1;
    if(top <= 0) top = 1;
    const x = (i) => pad.l + (W - pad.l - pad.r) * (n === 1 ? 0 : i / (n - 1));
    const y = (v) => pad.t + (H - pad.t - pad.b) * (1 - v / top);
    const path = (pts) => pts.map(([i, v], k) => `${k ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
    const today = (opts && opts.today) || '';
    let split = r.dates.findIndex((d) => d >= today);
    if(split < 0) split = n - 1;
    const past = [], future = [], band = [];
    (r.q || []).forEach((v, i) => { if(v == null) return; if(i <= split) past.push([i, v]); if(i >= split) future.push([i, v]); });
    (r.qmax || []).forEach((v, i) => { if(v != null && i >= split) band.push([i, v]); });
    const parts = [];
    [['q2', 'Lũ 2 năm', '#ef8a00'], ['q5', 'Lũ 5 năm', '#c62828'], ['q20', 'Lũ 20 năm', '#7b1fa2']].forEach(([k, label, color]) => {
      if(!t[k] || t[k] > top) return;
      const yy = y(t[k]).toFixed(1);
      parts.push(`<line x1="${pad.l}" x2="${W - pad.r}" y1="${yy}" y2="${yy}" stroke="${color}" stroke-width="1" stroke-dasharray="2 3"/>`,
                 `<text x="${W - pad.r}" y="${(+yy - 3).toFixed(1)}" text-anchor="end" font-size="10" fill="${color}">${label}</text>`);
    });
    if(band.length > 1){
      const low = future.slice().reverse();
      parts.push(`<path d="${path(band)}L${low.map(([i, v]) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('L')}Z" fill="#1a73e8" opacity="0.12"/>`);
    }
    const tx = x(split).toFixed(1);
    parts.push(`<line x1="${tx}" x2="${tx}" y1="${pad.t}" y2="${H - pad.b}" stroke="currentColor" stroke-opacity="0.25"/>`,
               `<text x="${tx}" y="${H - 5}" text-anchor="middle" font-size="10" fill="currentColor" fill-opacity="0.6">hôm nay</text>`,
               `<text x="${pad.l}" y="${H - 5}" font-size="10" fill="currentColor" fill-opacity="0.6">${esc(ddmm(r.dates[0]))}</text>`,
               `<text x="${W - pad.r}" y="${H - 5}" text-anchor="end" font-size="10" fill="currentColor" fill-opacity="0.6">${esc(ddmm(r.dates[n - 1]))}</text>`,
               `<text x="${pad.l - 4}" y="${pad.t + 8}" text-anchor="end" font-size="10" fill="currentColor" fill-opacity="0.6">${fmtInt(top)}</text>`,
               `<text x="${pad.l - 4}" y="${H - pad.b}" text-anchor="end" font-size="10" fill="currentColor" fill-opacity="0.6">0</text>`);
    if(past.length > 1) parts.push(`<path d="${path(past)}" fill="none" stroke="#1a73e8" stroke-width="2"/>`);
    if(future.length > 1) parts.push(`<path d="${path(future)}" fill="none" stroke="#1a73e8" stroke-width="2" stroke-dasharray="5 3"/>`);
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Lưu lượng ${esc(r.name)}">${parts.join('')}</svg>`;
  }

  const api = {SEVERITY, KIND_NAMES, p2, ddmm, fmtInt, timeAgo, esc, cellSeverity, riverSvg};
  if(typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ThienTai = api;
})(this);
