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
load();
