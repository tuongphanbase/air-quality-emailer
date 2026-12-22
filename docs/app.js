// Fills the page from latest.json, which every run of the bot rewrites.
const LEVELS = [
  [50, 'Tốt', '#00e400', '#000'], [100, 'Trung bình', '#ffff00', '#000'],
  [150, 'Kém', '#ff7e00', '#000'], [200, 'Xấu', '#ff0000', '#fff'],
  [300, 'Rất xấu', '#8f3f97', '#fff'], [Infinity, 'Nguy hại', '#7e0023', '#fff'],
];
const level = (aqi) => LEVELS.find(([upper]) => aqi <= upper);
const p2 = (n) => String(n).padStart(2, '0');

function timeAgo(d){
  const m = Math.floor((Date.now() - d.getTime()) / 60000);
  if(m < 1) return 'vừa xong';
  if(m < 60) return `${m} phút trước`;
  const h = Math.floor(m / 60);
  if(h < 24) return `${h} giờ trước`;
  return `${Math.floor(h / 24)} ngày trước`;
}

function cityCard(c){
  const card = document.createElement('article');
  card.className = 'city panel';
  const name = document.createElement('h2');
  name.textContent = c.name;
  card.appendChild(name);
  if(c.aqi == null){
    const err = document.createElement('p');
    err.className = 'city-err';
    err.textContent = `Không đọc được dữ liệu${c.error ? ': ' + c.error : ''}`;
    card.appendChild(err);
    return card;
  }
  const [, label, bg, fg] = level(c.aqi);
  const badge = document.createElement('div');
  badge.className = 'aqi';
  badge.style.background = bg;
  badge.style.color = fg;
  badge.textContent = c.aqi;
  const lvl = document.createElement('div');
  lvl.className = 'aqi-label';
  lvl.textContent = label;
  card.append(badge, lvl);
  const facts = [];
  if(c.pm25 != null) facts.push(`PM2.5 ${Math.round(c.pm25)} µg/m³`);
  if(c.peak != null){
    const hour = c.peak_time && c.peak_time.length >= 13 ? ` lúc ${c.peak_time.slice(11, 13)}h` : '';
    facts.push(`Cao nhất hôm nay${hour}: ${c.peak} (${level(c.peak)[1]})`);
  }
  facts.push(c.station ? `${c.source} · trạm ${c.station}` : c.source);
  const p = document.createElement('p');
  p.className = 'city-facts';
  p.textContent = facts.join(' · ');
  card.appendChild(p);
  return card;
}

async function load(){
  const state = document.getElementById('state');
  let data = null;
  try{
    const res = await fetch('latest.json', {cache: 'no-store'});
    if(res.ok) data = await res.json();
  }catch(e){}
  if(!data){ state.textContent = 'Chưa có dữ liệu'; return; }
  const ok = data.status === 'ok';
  state.textContent = ok ? 'Đọc được dữ liệu' : 'Không đọc được nguồn';
  state.className = `tag ${ok ? 'success' : 'warning'}`;
  document.getElementById('email').textContent = !ok ? 'Không gửi' :
    data.email_due ? 'Có, vì không khí xấu' : 'Không, không khí ổn';
  if(data.updated_at){
    const d = new Date(data.updated_at);
    document.getElementById('updated').textContent =
      `${p2(d.getHours())}:${p2(d.getMinutes())} ${p2(d.getDate())}/${p2(d.getMonth() + 1)} · ${timeAgo(d)}`;
  }
  if(!ok){
    const note = document.getElementById('note');
    note.textContent = 'Lần chạy này không đọc được chỉ số của thành phố nào, nên không gửi email. Bot sẽ thử lại vào sáng mai.';
    note.hidden = false;
  }
  const box = document.getElementById('cities');
  (data.cities || []).forEach(c => box.appendChild(cityCard(c)));
  document.getElementById('foot').textContent =
    `Email gửi khi AQI (thang US) lúc chạy hoặc trong dự báo hôm nay từ ${data.threshold ?? 101} trở lên. ` +
    'Open-Meteo dùng dữ liệu CAMS (Copernicus), là mô hình theo vùng nên có thể khác số của một trạm đo.';
}
/* ------------------------------------------------------------
   "Những ngày qua": the day's highest AQI per city, the same data
   (aqi_history.csv) as the chart in the email. The Pages workflow copies
   the file next to this page.
   ------------------------------------------------------------ */
const CHART_DAYS = 90;
const SVG_NS = 'http://www.w3.org/2000/svg';
const dayMs = 86400000;
const toDate = (s) => new Date(`${s}T00:00:00Z`);
const dm = (d) => `${d.getUTCDate()}/${d.getUTCMonth() + 1}`;

function parseHistory(text){
  const byCity = new Map();
  text.trim().split(/\r?\n/).slice(1).forEach(line => {
    const [date, city, aqi] = line.split(',');
    const v = Number(aqi);
    if(!date || !city || !Number.isFinite(v)) return;
    if(!byCity.has(city)) byCity.set(city, []);
    byCity.get(city).push({date, d: toDate(date), v});
  });
  byCity.forEach(rows => rows.sort((a, b) => a.d - b.d));
  return byCity;
}

function el(name, attrs, text){
  const node = document.createElementNS(SVG_NS, name);
  Object.entries(attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
  if(text != null) node.textContent = text;
  return node;
}

function drawChart(rows){
  const W = 480, H = 190, L = 32, R = 10, T = 8, B = 22;
  const last = rows[rows.length - 1].d;
  const first = new Date(last.getTime() - (CHART_DAYS - 1) * dayMs);
  const top = Math.max(200, Math.ceil(Math.max(...rows.map(r => r.v)) / 50) * 50);
  const x = (d) => L + (d - first) / (last - first || dayMs) * (W - L - R);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const svg = el('svg', {viewBox: `0 0 ${W} ${H}`, role: 'img'});

  // Coloured bands for the AQI levels, then the grid and its labels.
  let lower = 0;
  LEVELS.forEach(([upper, , color]) => {
    const hi = Math.min(upper, top);
    if(lower < top) svg.appendChild(el('rect', {class: 'band', x: L, width: W - L - R,
      y: y(hi), height: y(lower) - y(hi), fill: color}));
    lower = upper;
  });
  const step = top <= 300 ? 50 : 100;
  for(let v = 0; v <= top; v += step){
    svg.appendChild(el('line', {class: 'grid', x1: L, x2: W - R, y1: y(v), y2: y(v)}));
    svg.appendChild(el('text', {x: L - 5, y: y(v) + 4, 'text-anchor': 'end'}, v));
  }
  // A label on the first day of each month.
  for(let d = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 1)); d <= last;
      d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1))){
    svg.appendChild(el('text', {x: x(d), y: H - 6, 'text-anchor': 'middle'}, `1/${d.getUTCMonth() + 1}`));
  }

  // The line; a gap of more than one day breaks it. The last day is today's forecast.
  let path = '', prev = null;
  rows.forEach(r => {
    path += `${prev && r.d - prev.d <= dayMs ? 'L' : 'M'}${x(r.d).toFixed(1)},${y(r.v).toFixed(1)}`;
    prev = r;
  });
  svg.appendChild(el('path', {class: 'line', d: path}));
  const end = rows[rows.length - 1];
  svg.appendChild(el('circle', {cx: x(end.d), cy: y(end.v), r: 4, fill: level(end.v)[2],
    style: 'stroke:var(--text);stroke-width:1'}));
  return svg;
}

function chartCard(city, all){
  const last = all[all.length - 1].d;
  const rows = all.filter(r => last - r.d < CHART_DAYS * dayMs);
  const card = document.createElement('article');
  card.className = 'chart panel';
  const h = document.createElement('h3');
  h.textContent = city;
  const sum = document.createElement('p');
  sum.className = 'chart-sum';
  const end = rows[rows.length - 1];
  const peak = rows.reduce((a, b) => (b.v > a.v ? b : a));
  const bad = rows.filter(r => r.v > 100).length;
  sum.textContent = `${dm(end.d)}: ${end.v} (${level(end.v)[1]}) · cao nhất ${peak.v} ngày ${dm(peak.d)} · ` +
    `${bad}/${rows.length} ngày trên 100`;
  card.append(h, sum);
  if(rows.length >= 2){
    const svg = drawChart(rows);
    svg.setAttribute('aria-label', `AQI cao nhất mỗi ngày ở ${city}, ${rows.length} ngày. ${sum.textContent}`);
    card.appendChild(svg);
  }
  return card;
}

async function loadHistory(){
  let text = null;
  try{
    const res = await fetch('aqi_history.csv', {cache: 'no-store'});
    if(res.ok) text = await res.text();
  }catch(e){}
  if(!text) return;
  const byCity = parseHistory(text);
  if(!byCity.size) return;
  const box = document.getElementById('historyCharts');
  ['Hà Nội', 'TP.HCM'].concat([...byCity.keys()])
    .filter((c, i, a) => byCity.has(c) && a.indexOf(c) === i)
    .forEach(c => box.appendChild(chartCard(c, byCity.get(c))));
  document.getElementById('historyNote').textContent =
    `AQI cao nhất mỗi ngày theo Open-Meteo, ${CHART_DAYS} ngày gần nhất, ngày cuối là dự báo. ` +
    'Nền màu theo mức: xanh tốt, vàng trung bình, cam kém, đỏ xấu, tím rất xấu.';
  document.getElementById('history').hidden = false;
}

load();
loadHistory();
