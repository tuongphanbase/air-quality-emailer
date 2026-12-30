// Fills the page from latest.json, which every run of the bot rewrites.
const {SEVERITY, KIND_NAMES, p2, ddmm, fmtInt, timeAgo, esc, cellSeverity, riverSvg} = window.ThienTai;
const SOURCE_NAMES = {flood: 'lưu lượng sông', weather: 'dự báo thời tiết', gdacs: 'bão và lũ (GDACS)', usgs: 'động đất (USGS)'};

function showFacts(data){
  const state = document.getElementById('state');
  const ok = data.status === 'ok';
  state.textContent = ok ? 'Đọc được dữ liệu' : 'Không đọc được nguồn';
  state.className = `tag ${ok ? 'success' : 'warning'}`;
  document.getElementById('email').textContent = data.email_due ? 'Có, vì có cảnh báo mới' : 'Không';
  if(data.updated_at){
    const d = new Date(data.updated_at);
    document.getElementById('updated').textContent =
      `${p2(d.getHours())}:${p2(d.getMinutes())} ${p2(d.getDate())}/${p2(d.getMonth() + 1)} · ${timeAgo(d)}`;
  }
  const failed = Object.entries(data.sources || {}).filter(([, s]) => !s.ok).map(([k]) => SOURCE_NAMES[k] || k);
  if(failed.length){
    const note = document.getElementById('sourceNote');
    note.textContent = `Lượt này không đọc được: ${failed.join(', ')}. Lượt sau sẽ thử lại.`;
    note.hidden = false;
  }
}

function showFindings(findings){
  const box = document.getElementById('findings');
  if(!findings.length){
    box.innerHTML = '<li class="empty">Không có cảnh báo nào cho 3 ngày tới.</li>';
    return;
  }
  box.innerHTML = findings.map((f) => {
    const sev = SEVERITY[f.severity] || SEVERITY[1];
    const link = f.url && /^https:\/\//.test(f.url) ? ` <a href="${esc(f.url)}" rel="noopener">Nguồn</a>` : '';
    return `<li class="finding" style="--sev:${sev.color}">
      <div class="finding-head"><span class="finding-kind">${esc(sev.name)} · ${esc(KIND_NAMES[f.kind] || f.kind)}</span>
      <span class="finding-title">${esc(f.title)}</span></div>
      <div class="finding-detail">${esc(f.detail)}${link}</div></li>`;
  }).join('');
}

function showMap(data){
  if(!window.L) return;
  const map = L.map('map', {scrollWheelZoom: false}).setView([16.0, 107.0], 5);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 12, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  (data.rivers || []).forEach((r) => {
    L.circleMarker([r.lat, r.lon], {radius: 4, color: '#1a73e8', weight: 1, fillOpacity: 0.7})
      .bindPopup(`<b>${esc(r.name)}</b><br>Hôm nay ${fmtInt(r.now)} m³/s, đỉnh dự báo ${fmtInt(r.peak)} m³/s` +
                 (r.level ? `<br><b>${esc(r.level)}</b>` : '')).addTo(map);
  });
  (data.findings || []).filter((f) => f.lat != null && f.lon != null).forEach((f) => {
    const sev = SEVERITY[f.severity] || SEVERITY[1];
    L.circleMarker([f.lat, f.lon], {radius: f.kind === 'storm' ? 11 : 8, color: sev.color, weight: 2, fillOpacity: 0.45})
      .bindPopup(`<b>${esc(f.title)}</b><br>${esc(f.detail)}`).addTo(map);
  });
}

function showRivers(data){
  const box = document.getElementById('rivers');
  const rivers = (data.rivers || []).slice().sort((a, b) => (b.severity || 0) - (a.severity || 0));
  if(!rivers.length){
    box.innerHTML = '<p class="empty">Chưa có số liệu sông.</p>';
    return;
  }
  box.innerHTML = rivers.map((r) => {
    const sev = SEVERITY[r.severity || 0];
    const level = r.level ? `<span class="river-level" style="color:${sev.color}">${esc(r.level)} (đỉnh ${esc(ddmm(r.peak_date))})</span>`
      : (r.thresholds ? 'Dưới mức lũ' : 'Chưa có mức lũ');
    const note = r.note ? ` · ${esc(r.note)}` : '';
    return `<article class="panel river"><h3>${esc(r.name)}</h3>
      <div class="river-sub">Hôm nay ${fmtInt(r.now)} m³/s · đỉnh 7 ngày ${fmtInt(r.peak)} m³/s · ${level}${note}</div>
      ${riverSvg(r, {today: data.today})}</article>`;
  }).join('');
}

function showWeather(data){
  const table = document.getElementById('weather');
  const cities = data.cities || [];
  if(!cities.length){
    table.innerHTML = '<tr><td class="empty">Chưa có dự báo.</td></tr>';
    return;
  }
  const dates = (cities[0].days || []).map((d) => d.date);
  const head = `<tr><th>Thành phố</th>${dates.map((d) => `<th>${d === data.today ? 'Hôm nay' : ddmm(d)}</th>`).join('')}</tr>`;
  const rows = cities.map((c) => `<tr><td>${esc(c.name)}</td>${(c.days || []).map((d) => {
    const sev = cellSeverity(data.findings, c.name, d.date);
    const bits = [`${d.tmax == null ? '—' : Math.round(d.tmax)}° / ${d.tmin == null ? '—' : Math.round(d.tmin)}°`];
    if(d.rain != null && d.rain >= 1) bits.push(`${Math.round(d.rain)} mm`);
    if(d.gust != null && d.gust >= 50) bits.push(`gió ${Math.round(d.gust)} km/h`);
    return `<td class="${sev >= 2 ? 'sev' + sev : ''}">${esc(bits.join(' · '))}</td>`;
  }).join('')}</tr>`).join('');
  table.innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
}

async function load(){
  let data = null;
  try{
    const res = await fetch('latest.json', {cache: 'no-store'});
    if(res.ok) data = await res.json();
  }catch(e){}
  if(!data){
    document.getElementById('state').textContent = 'Chưa có dữ liệu';
    document.getElementById('findings').innerHTML = '<li class="empty">Bot chưa chạy lần nào.</li>';
    showMap({});
    return;
  }
  showFacts(data);
  showFindings(data.findings || []);
  showRivers(data);
  showWeather(data);
  showMap(data);
}

load();
