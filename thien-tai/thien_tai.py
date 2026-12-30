#!/usr/bin/env python3
"""
Cảnh báo thiên tai ở Việt Nam -> phần "Thiên tai" trong email tổng hợp buổi
sáng, và một email riêng khi có cảnh báo gấp.

Mỗi lượt chạy (vài lần một ngày) đọc:
  - lưu lượng các sông lớn và dự báo 7 ngày (Open-Meteo Flood API, mô hình
    GloFAS), so với mức lũ 2, 5 và 20 năm tính từ 10 năm số liệu của chính
    mô hình đó (river_thresholds.json);
  - dự báo mưa, nhiệt độ, gió giật 3 ngày ở 30 thành phố (Open-Meteo), xếp
    theo cách gọi của ngành khí tượng Việt Nam: mưa to, mưa rất to, nắng nóng,
    nắng nóng gay gắt, rét đậm, rét hại, gió giật cấp 8, cấp 10;
  - bão, áp thấp nhiệt đới, lũ và hạn hán mà GDACS (hệ thống cảnh báo thiên tai
    toàn cầu của Liên Hợp Quốc và Ủy ban châu Âu) ghi cho Biển Đông và Việt Nam;
  - động đất quanh Việt Nam (USGS).

Rồi lưu:
    docs/digest.json     phần "Thiên tai" của email sáng (emailer-dashboard)
    docs/latest.json     mọi số liệu cho trang trạng thái (bản đồ, biểu đồ)
    email/               email cảnh báo gấp, chỉ khi có điều mới cần báo ngay

Đây là cảnh báo tham khảo từ mô hình và nguồn quốc tế, không thay tin chính
thức của Trung tâm Dự báo khí tượng thủy văn quốc gia.

    python thien_tai.py generate     # đọc nguồn, ghi các tệp trên
    python thien_tai.py send         # gửi email/ qua Gmail, nhớ đã báo gì
    python thien_tai.py thresholds   # tính lại mức lũ của các sông
    python thien_tai.py preview      # preview.html / preview.txt từ dữ liệu mẫu, không gọi mạng

ENVIRONMENT
    GMAIL_ADDRESS, GMAIL_APP_PASSWORD, THIEN_TAI_RECIPIENT   cần cho send
    URGENT_KINDS      loại nào gửi email riêng khi tới mức gấp, mặc định
                      "storm,flood,river,rain,wind,quake" (thêm cold,heat nếu muốn)
    RAIN_URGENT_MM    mưa một ngày từ mức này là gấp, mặc định 150
    RIVER_URGENT_RP   lũ từ mức bao nhiêu năm là gấp, mặc định 5 (2, 5 hoặc 20)
    STORM_URGENT_KM   bão cách điểm gần nhất của Việt Nam từ mức này trở vào là gấp, mặc định 600
    TIMEZONE          mặc định Asia/Ho_Chi_Minh
"""

import json
import math
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import formataddr
from html import escape

import botkit

SCRIPT_VERSION = "1.0"
USER_AGENT = "thien-tai-emailer/1.0 (personal alert bot; github.com/tuongphanbase/air-quality-emailer)"
# For now the bot lives in the thien-tai/ folder of air-quality-emailer and its
# page is published under that repo's Pages; change this when it gets its own repo.
PAGE_URL = "https://tuongphanbase.github.io/air-quality-emailer/thien-tai/"
OFFICIAL_URL = "https://nchmf.gov.vn/"

FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GDACS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/latest"
USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"

HERE = os.path.dirname(os.path.abspath(__file__))
PLACES_FILE = os.path.join(HERE, "places.json")
THRESHOLDS_FILE = "river_thresholds.json"
FLOOD_CACHE = os.path.join("state", "flood.json")   # GloFAS updates once a day: read it once a day
ALERTED_FILE = os.path.join("state", "alerted.json")
STATUS_FILE = os.path.join("docs", "latest.json")
LAST_EMAIL_FILE = "latest.json"
EMAIL_DIR = "email"
SENDER_NAME = "Cảnh báo thiên tai"

FLOOD_PAST_DAYS = 30
FLOOD_FORECAST_DAYS = 7
WEATHER_DAYS = 3                 # today and the next two days
THRESHOLD_YEARS = (2015, 2024)   # the years the flood levels are computed from
THRESHOLD_PAUSE = 2              # seconds between two rivers when computing levels
QUAKE_HOURS = 48
ALERT_TTL_DAYS = 5               # the same alert is not emailed again for this long
ALERT_KEEP_DAYS = 14

# Biển Đông and the land around it: a storm in here is news for Việt Nam.
SEA_BOX = {"lat": (0.0, 25.0), "lon": (100.0, 125.0)}
QUAKE_BOX = {"lat": (6.0, 25.0), "lon": (100.0, 112.0)}


def _env(name, default=""):
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _num_env(name, default):
    try:
        return float(_env(name, str(default)))
    except ValueError:
        print(f"{name}={os.environ.get(name)!r} is not a number, using {default}", file=sys.stderr)
        return default


GMAIL_ADDRESS = _env("GMAIL_ADDRESS")
GMAIL_APP_PASSWORD = _env("GMAIL_APP_PASSWORD")
THIEN_TAI_RECIPIENT = _env("THIEN_TAI_RECIPIENT")
URGENT_KINDS = {k.strip() for k in _env("URGENT_KINDS", "storm,flood,river,rain,wind,quake").split(",") if k.strip()}
RAIN_URGENT_MM = _num_env("RAIN_URGENT_MM", 150)
RIVER_URGENT_RP = int(_num_env("RIVER_URGENT_RP", 5))
STORM_URGENT_KM = _num_env("STORM_URGENT_KM", 600)
TIMEZONE = _env("TIMEZONE", "Asia/Ho_Chi_Minh")

# Severity of a finding: 1 = worth knowing, 2 = warning, 3 = urgent (may get its own email).
SEVERITY_NAMES = {1: "Theo dõi", 2: "Cảnh báo", 3: "Nguy hiểm"}

# Vietnam's own names for these levels (Quyết định 18/2021/QĐ-TTg on natural
# disaster forecasting; the 24-hour rain names used by the national forecast centre).
RAIN_LEVELS = [(50, 2, "Mưa to"), (100, 2, "Mưa rất to")]          # mm in one day
HEAT_LEVELS = [(35, 1, "Nắng nóng"), (37, 2, "Nắng nóng gay gắt"), (39, 3, "Nắng nóng đặc biệt gay gắt")]
COLD_LEVELS = [(15, 2, "Rét đậm"), (13, 3, "Rét hại")]              # daily mean °C, at or below
WIND_LEVELS = [(62, 2, "Gió giật cấp 8"), (75, 2, "Gió giật cấp 9"), (89, 3, "Gió giật cấp 10 trở lên")]  # km/h
RIVER_LEVELS = [(2, 2, "Lũ"), (5, 3, "Lũ lớn"), (20, 3, "Lũ đặc biệt lớn")]   # return period (years); severity set by RIVER_URGENT_RP


def load_places(path=PLACES_FILE):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["rivers"], data["cities"]


RIVERS, CITIES = load_places()


# --- Small helpers -------------------------------------------------------------

def http_json(url, params=None, timeout=40, attempts=2):
    return botkit.http_get(url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                           timeout=timeout, attempts=attempts).json()


def _num(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def distance_km(lat1, lon1, lat2, lon2):
    """Great-circle distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def nearest_city(lat, lon, cities=None):
    """(city, km) of the watched city nearest to a point."""
    best = min(cities or CITIES, key=lambda c: distance_km(lat, lon, c["lat"], c["lon"]))
    return best, distance_km(lat, lon, best["lat"], best["lon"])


def in_box(lat, lon, box):
    return box["lat"][0] <= lat <= box["lat"][1] and box["lon"][0] <= lon <= box["lon"][1]


def ddmm(day):
    """'2026-12-31' -> '31/12'."""
    try:
        return datetime.strptime(str(day)[:10], "%Y-%m-%d").strftime("%d/%m")
    except ValueError:
        return str(day)


def day_name(day, today):
    """'hôm nay', 'ngày mai' or 'ngày 31/12'."""
    offset = (date.fromisoformat(day) - date.fromisoformat(today)).days
    return {0: "hôm nay", 1: "ngày mai"}.get(offset, f"ngày {ddmm(day)}")


def fmt_int(value):
    return "—" if value is None else f"{round(value):,}".replace(",", ".")


def _locations(data, expected):
    locations = data if isinstance(data, list) else [data]
    if len(locations) != expected:
        raise ValueError(f"Open-Meteo returned {len(locations)} locations for {expected}")
    return locations


# --- River flood levels (computed once, kept in river_thresholds.json) -----------

def gumbel_levels(annual_max, periods=(2, 5, 20)):
    """{T: discharge} for return periods T, a Gumbel fit by moments to the
    yearly highest discharges."""
    values = [v for v in annual_max if v is not None]
    if len(values) < 5:
        return {}
    mean = sum(values) / len(values)
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
    out = {}
    for t in periods:
        k = -(math.sqrt(6) / math.pi) * (0.5772 + math.log(math.log(t / (t - 1))))
        out[t] = round(max(mean + k * std, 0.0), 1)
    return out


def thresholds_from_history(daily):
    """Flood levels from one point's GloFAS history.

    daily: {"time": [...], "river_discharge": [...]}. Returns {"q2", "q5",
    "q20", "median", "years", "annual_max"} or None when the series is too short."""
    by_year, values = {}, []
    for t, v in zip(daily.get("time") or [], daily.get("river_discharge") or []):
        v = _num(v)
        if v is None:
            continue
        values.append(v)
        year = t[:4]
        by_year[year] = max(v, by_year.get(year, 0.0))
    levels = gumbel_levels(list(by_year.values()))
    if not levels:
        return None
    values.sort()
    return {"q2": levels[2], "q5": levels[5], "q20": levels[20],
            "median": round(values[len(values) // 2], 1), "years": len(by_year),
            "annual_max": {y: round(v, 1) for y, v in sorted(by_year.items())}}


def fetch_history(lat, lon, years=THRESHOLD_YEARS):
    data = http_json(FLOOD_URL, {"latitude": lat, "longitude": lon, "daily": "river_discharge",
                                 "start_date": f"{years[0]}-01-01", "end_date": f"{years[1]}-12-31"}, timeout=90)
    return (data[0] if isinstance(data, list) else data).get("daily") or {}


def build_thresholds(rivers=None, existing=None, fetch=fetch_history, pause=THRESHOLD_PAUSE):
    """Fill in the flood levels of the rivers that have none yet. One request
    per river (ten years of daily values), and an extra try 0.1° away when the
    point does not look like it is on the big river. Stops at the first refused
    request, so the next run carries on from there."""
    rivers = RIVERS if rivers is None else rivers
    out = dict(existing or {})
    for i, r in enumerate(rivers):
        if out.get(r["id"]):
            continue
        tries = [(r["lat"], r["lon"]), (r["lat"] + 0.1, r["lon"]), (r["lat"], r["lon"] + 0.1)]
        best = None
        for n, (lat, lon) in enumerate(tries):
            if pause and (i or n):
                time.sleep(pause)
            try:
                found = thresholds_from_history(fetch(lat, lon))
            except Exception as e:
                print(f"  Flood history for {r['id']} failed: {e}", file=sys.stderr)
                return out
            if found:
                found.update({"lat": lat, "lon": lon})
                if not best or found["median"] > best["median"]:
                    best = found
            # A median far under the river's usual flow means the cell is a side stream.
            if best and best["median"] >= 0.15 * r.get("typical", 0):
                break
        if best:
            best["checked"] = best["median"] >= 0.15 * r.get("typical", 0)
            out[r["id"]] = best
            print(f"  {r['id']}: Q2 {best['q2']}, Q5 {best['q5']}, Q20 {best['q20']} m3/s"
                  + ("" if best["checked"] else " (median far under the usual flow)"))
    return out


def load_thresholds(path=THRESHOLDS_FILE):
    return botkit.load_json(path, default={}) or {}


def save_thresholds(data, path=THRESHOLDS_FILE):
    botkit.save_json(path, data, sort_keys=True, trailing_newline=True)


# --- Reading the sources -----------------------------------------------------------

def river_point(r, thresholds):
    t = thresholds.get(r["id"]) or {}
    return t.get("lat", r["lat"]), t.get("lon", r["lon"])


def fetch_flood(thresholds, rivers=None):
    rivers = RIVERS if rivers is None else rivers
    points = [river_point(r, thresholds) for r in rivers]
    data = http_json(FLOOD_URL, {
        "latitude": ",".join(str(p[0]) for p in points),
        "longitude": ",".join(str(p[1]) for p in points),
        "daily": "river_discharge,river_discharge_max",
        "past_days": FLOOD_PAST_DAYS, "forecast_days": FLOOD_FORECAST_DAYS,
    }, timeout=60)
    return [loc.get("daily") or {} for loc in _locations(data, len(rivers))]


def fetch_weather(cities=None):
    cities = CITIES if cities is None else cities
    data = http_json(FORECAST_URL, {
        "latitude": ",".join(str(c["lat"]) for c in cities),
        "longitude": ",".join(str(c["lon"]) for c in cities),
        "daily": "temperature_2m_max,temperature_2m_min,temperature_2m_mean,precipitation_sum,wind_gusts_10m_max",
        "timezone": TIMEZONE, "forecast_days": WEATHER_DAYS, "wind_speed_unit": "kmh",
    })
    return [loc.get("daily") or {} for loc in _locations(data, len(cities))]


def fetch_gdacs():
    return http_json(GDACS_URL)


def fetch_quakes(now):
    start = (now.astimezone(timezone.utc) - timedelta(hours=QUAKE_HOURS)).strftime("%Y-%m-%dT%H:%M:%S")
    return http_json(USGS_URL, {"format": "geojson", "starttime": start, "minmagnitude": 3,
                                "minlatitude": QUAKE_BOX["lat"][0], "maxlatitude": QUAKE_BOX["lat"][1],
                                "minlongitude": QUAKE_BOX["lon"][0], "maxlongitude": QUAKE_BOX["lon"][1],
                                "orderby": "time"})


# --- Turning data into findings --------------------------------------------------
#
# A finding: {"kind", "severity", "key", "title", "detail", "place", "lat", "lon", "date"}.
# "key" names the event at that level, so the same news is emailed once.

def _level(value, levels, below=False):
    """The last (threshold, severity, name) that value reaches."""
    hit = None
    for threshold, severity, name in levels:
        if value is not None and (value <= threshold if below else value >= threshold):
            hit = (threshold, severity, name)
    return hit


def river_entry(r, daily, thresholds, today):
    """One river for the page and the findings: the series, its levels and the
    highest forecast value from today on."""
    times = list(daily.get("time") or [])
    q = [_num(v) for v in daily.get("river_discharge") or []]
    qmax = [_num(v) for v in daily.get("river_discharge_max") or []]
    t = thresholds.get(r["id"]) or {}
    entry = {"id": r["id"], "river": r["river"], "place": r["place"], "name": f"{r['river']} tại {r['place']}",
             "lat": t.get("lat", r["lat"]), "lon": t.get("lon", r["lon"]), "note": r.get("note"),
             "dates": times, "q": q, "qmax": qmax + [None] * (len(times) - len(qmax)),
             "thresholds": {k: t.get(k) for k in ("q2", "q5", "q20", "median")} if t else None,
             "checked": t.get("checked") if t else None, "now": None, "peak": None, "peak_date": None,
             "level": None, "severity": 0, "rp": None}
    future = [(d, v) for d, v in zip(times, q) if d >= today and v is not None]
    past = [v for d, v in zip(times, q) if d <= today and v is not None]
    entry["now"] = round(past[-1], 1) if past else None
    if future:
        peak_date, peak = max(future, key=lambda x: x[1])
        entry["peak"], entry["peak_date"] = round(peak, 1), peak_date
        for rp, _, name in RIVER_LEVELS:
            if t.get(f"q{rp}") and peak >= t[f"q{rp}"]:
                # How urgent a level is depends on RIVER_URGENT_RP, not on the table.
                entry.update(level=name, rp=rp, severity=3 if rp >= RIVER_URGENT_RP else 2)
    return entry


def river_findings(rivers, today):
    out = []
    for e in rivers:
        if not e["level"]:
            continue
        when = day_name(e["peak_date"], today)
        level_q = e["thresholds"][f"q{e['rp']}"]
        out.append({
            "kind": "river", "severity": e["severity"], "key": f"river:{e['id']}:{e['rp']}",
            "title": f"{e['level']} trên {e['name']}",
            "detail": (f"Dự báo đỉnh {fmt_int(e['peak'])} m³/s {when}, "
                       f"vượt mức lũ {e['rp']} năm một lần ({fmt_int(level_q)} m³/s) của mô hình.")
                      + (f" Lưu ý: {e['note']}." if e.get("note") else ""),
            "place": e["place"], "lat": e["lat"], "lon": e["lon"], "date": e["peak_date"]})
    return out


def city_entry(c, daily):
    days = []
    for i, d in enumerate(daily.get("time") or []):
        def val(name):
            values = daily.get(name) or []
            return _num(values[i]) if i < len(values) else None
        days.append({"date": d, "tmax": val("temperature_2m_max"), "tmin": val("temperature_2m_min"),
                     "tmean": val("temperature_2m_mean"), "rain": val("precipitation_sum"),
                     "gust": val("wind_gusts_10m_max")})
    return {"id": c["id"], "name": c["name"], "lat": c["lat"], "lon": c["lon"], "cold": c.get("cold", True), "days": days}


def weather_findings(cities, today):
    out = []
    for c in cities:
        for d in c["days"]:
            if d["date"] < today:
                continue
            checks = [
                ("rain", d["rain"], RAIN_LEVELS, False, "mm", "Lượng mưa dự báo {v:.0f} mm trong ngày."),
                ("heat", d["tmax"], HEAT_LEVELS, False, "°C", "Nhiệt độ cao nhất dự báo {v:.0f}°C."),
                ("wind", d["gust"], WIND_LEVELS, False, "km/h", "Gió giật dự báo {v:.0f} km/h."),
            ]
            if c.get("cold", True):
                checks.append(("cold", d["tmean"], COLD_LEVELS, True, "°C",
                               "Nhiệt độ trung bình ngày dự báo {v:.1f}°C, thấp nhất {lo}°C."))
            for kind, value, levels, below, _, text in checks:
                hit = _level(value, levels, below)
                if not hit:
                    continue
                _, severity, name = hit
                if kind == "rain" and value >= RAIN_URGENT_MM:
                    severity = 3
                lo = "—" if d["tmin"] is None else f"{d['tmin']:.0f}"
                out.append({"kind": kind, "severity": severity, "key": f"{kind}:{c['id']}:{d['date']}:{severity}",
                            "title": f"{name} ở {c['name']} {day_name(d['date'], today)}",
                            "detail": text.format(v=value, lo=lo), "name": name, "value": value,
                            "place": c["name"], "lat": c["lat"], "lon": c["lon"], "date": d["date"]})
    return out


def storm_text(text):
    """GDACS's English severity line in Vietnamese where it has a known shape."""
    m = re.match(r"^Maximum wind speed of (\d+) km/h$", text.strip())
    if m:
        return f"Gió mạnh nhất {m.group(1)} km/h"
    m = re.match(r"^Medium impact for agricultural drought in (\d+) km2$", text.strip())
    if m:
        return f"Hạn nông nghiệp mức trung bình trên {fmt_int(float(m.group(1)))} km²"
    return text.strip()


def _gdacs_current(p, today):
    if str(p.get("iscurrent", "")).lower() == "true":
        return True
    to = str(p.get("todate") or "")[:10]
    return bool(to) and to >= (date.fromisoformat(today) - timedelta(days=2)).isoformat()


def gdacs_findings(payload, today):
    """Storms over Biển Đông, and floods or droughts GDACS lists for Việt Nam."""
    out, storms = [], []
    for f in (payload or {}).get("features") or []:
        p = f.get("properties") or {}
        coords = (f.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2 or not isinstance(coords[0], (int, float)):
            continue
        lon, lat = float(coords[0]), float(coords[1])
        kind = p.get("eventtype")
        alert = p.get("alertlevel") or "Green"
        vn = any((c or {}).get("iso3") == "VNM" for c in p.get("affectedcountries") or []) or "Vietnam" in str(p.get("country") or "")
        if not _gdacs_current(p, today) or (kind == "TC" and str(p.get("iscurrent", "")).lower() != "true"):
            continue
        name = p.get("eventname") or p.get("name") or ""
        link = ((p.get("url") or {}).get("report")) or None
        severity_text = storm_text(((p.get("severitydata") or {}).get("severitytext")) or "")
        if kind == "TC" and (vn or in_box(lat, lon, SEA_BOX)):
            city, km = nearest_city(lat, lon)
            severity = 3 if km <= STORM_URGENT_KM or (vn and alert in ("Orange", "Red")) else 2
            storm = {"id": p.get("eventid"), "name": name, "lat": lat, "lon": lon, "alert": alert,
                     "km": round(km), "near": city["name"], "text": severity_text, "url": link}
            storms.append(storm)
            out.append({"kind": "storm", "severity": severity, "key": f"storm:{p.get('eventid')}:{severity}",
                        "title": f"Bão/áp thấp nhiệt đới {name}".strip(),
                        "detail": f"Cách {city['name']} khoảng {round(km)} km (GDACS mức {alert})."
                                  + (f" {severity_text}." if severity_text else ""),
                        "place": "Biển Đông", "lat": lat, "lon": lon, "date": today, "url": link})
        elif kind == "FL" and vn:
            severity = 3 if alert in ("Orange", "Red") else 2
            out.append({"kind": "flood", "severity": severity, "key": f"flood:{p.get('eventid')}:{alert}",
                        "title": "Lũ lụt GDACS ghi nhận ở Việt Nam",
                        "detail": f"{p.get('name') or ''} (mức {alert}).".strip(),
                        "place": "Việt Nam", "lat": lat, "lon": lon, "date": today, "url": link})
        elif kind == "DR" and vn and str(p.get("iscurrent", "")).lower() == "true":
            out.append({"kind": "drought", "severity": 1, "key": f"drought:{p.get('eventid')}",
                        "title": "Hạn hán GDACS ghi nhận có Việt Nam",
                        "detail": f"{severity_text or p.get('name') or ''}".strip(),
                        "place": "Việt Nam", "lat": lat, "lon": lon, "date": today, "url": link})
    return out, storms


def quake_findings(payload, now):
    out, quakes = [], []
    cutoff = now.astimezone(timezone.utc) - timedelta(hours=QUAKE_HOURS)
    for f in (payload or {}).get("features") or []:
        p = f.get("properties") or {}
        coords = (f.get("geometry") or {}).get("coordinates") or []
        mag = _num(p.get("mag"))
        if len(coords) < 2 or mag is None or p.get("time") is None:
            continue
        when = datetime.fromtimestamp(p["time"] / 1000, timezone.utc)
        if when < cutoff:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        city, km = nearest_city(lat, lon)
        if km > (800 if mag >= 5.5 else 300):
            continue
        severity = (3 if (mag >= 4.5 and km <= 150) or (mag >= 6 and km <= 500)
                    else 2 if mag >= 4 and km <= 200 else 1)
        local = when.astimezone(now.tzinfo)
        quake = {"id": f.get("id"), "mag": mag, "lat": lat, "lon": lon, "depth": _num(coords[2]) if len(coords) > 2 else None,
                 "place": p.get("place"), "time": local.isoformat(timespec="minutes"), "km": round(km),
                 "near": city["name"], "url": p.get("url")}
        quakes.append(quake)
        out.append({"kind": "quake", "severity": severity, "key": f"quake:{f.get('id')}",
                    "title": f"Động đất {str(round(mag, 1)).replace('.', ',')} độ richter, cách {city['name']} khoảng {round(km)} km",
                    "detail": f"Lúc {local.strftime('%H:%M %d/%m')}" + (f", sâu {quake['depth']:.0f} km" if quake["depth"] is not None else "")
                              + (f" ({p.get('place')})" if p.get("place") else "") + ".",
                    "place": city["name"], "lat": lat, "lon": lon, "date": local.date().isoformat(), "url": p.get("url")})
    return out, quakes


KIND_ORDER = ["storm", "river", "flood", "rain", "wind", "quake", "cold", "heat", "drought"]


def sort_findings(findings):
    return sorted(findings, key=lambda f: (-f["severity"], KIND_ORDER.index(f["kind"]) if f["kind"] in KIND_ORDER else 99,
                                           f.get("date") or "", f.get("place") or ""))


# --- The morning summary section (docs/digest.json) ---------------------------------

def _value_text(kind, value):
    """165 -> '165 mm', 12.6 -> '12,6°C' (cold keeps a decimal: the levels are 15 and 13)."""
    if kind == "cold":
        return f"{value:.1f}".replace(".", ",") + "°C"
    return {"rain": f"{value:.0f} mm", "heat": f"{value:.0f}°C", "wind": f"{value:.0f} km/h"}[kind]


def grouped_weather_lines(findings, today):
    """One line per kind of weather and day: 'Mưa rất to ngày mai: Đà Nẵng 165 mm, Huế 130 mm'."""
    groups = {}
    for f in findings:
        if f["kind"] in ("rain", "heat", "cold", "wind"):
            groups.setdefault((f["name"], f["date"]), []).append(f)
    lines = []
    for (name, day), items in sorted(groups.items(), key=lambda g: (-max(i["severity"] for i in g[1]), g[0][1], g[0][0])):
        items.sort(key=lambda i: -i["severity"])
        values = ", ".join(f"{i['place']} {_value_text(i['kind'], i['value'])}" for i in items[:8])
        more = f" và {len(items) - 8} nơi khác" if len(items) > 8 else ""
        lines.append(f"{name} {day_name(day, today)}: {values}{more}")
    return lines


def digest_section(findings, rivers, today, sources):
    """blocks / text / note for botkit.save_digest()."""
    other = [f for f in findings if f["kind"] not in ("rain", "heat", "cold", "wind")]
    lines = [f"{f['title']}. {f['detail']}" for f in other] + grouped_weather_lines(findings, today)
    failed = [name for name, s in sources.items() if not s.get("ok")]
    blocks = []
    if lines:
        blocks.append({"type": "lines", "lines": [f"- {line}" for line in lines]})
    else:
        blocks.append({"type": "lines", "lines": ["Không có cảnh báo nào cho 3 ngày tới."]})
    high = [r for r in rivers if r["level"]]
    if high:
        blocks.append({"type": "table", "caption": "Sông đang lên mức lũ (dự báo 7 ngày)",
                       "columns": [{"label": "Sông", "kind": "text"}, {"label": "Hôm nay (m³/s)", "kind": "num"},
                                   {"label": "Đỉnh dự báo", "kind": "num"}, {"label": "Mức", "kind": "text"}],
                       "rows": [[r["name"], None if r["now"] is None else round(r["now"]), round(r["peak"]),
                                 f"{r['level']} ({ddmm(r['peak_date'])})"] for r in high]})
    elif any(r["thresholds"] for r in rivers):
        blocks.append({"type": "lines", "lines": [f"{sum(1 for r in rivers if r['thresholds'])} sông lớn đều dưới mức lũ trong 7 ngày tới."]})
    if failed:
        blocks.append({"type": "lines", "lines": ["Lượt này không đọc được: " + ", ".join(SOURCE_NAMES[n] for n in failed) + "."]})
    text = [f"- {line}" for line in lines] or ["Không có cảnh báo nào cho 3 ngày tới."]
    note = "Cảnh báo tham khảo từ mô hình và nguồn quốc tế, không thay tin chính thức của Trung tâm Dự báo KTTV quốc gia."
    return {"blocks": blocks, "text": text, "note": note, "link": ["Bản đồ và biểu đồ", PAGE_URL]}


SOURCE_NAMES = {"flood": "lưu lượng sông (Open-Meteo)", "weather": "dự báo thời tiết (Open-Meteo)",
                "gdacs": "bão và lũ (GDACS)", "usgs": "động đất (USGS)"}


# --- The urgent email -----------------------------------------------------------------

def load_alerted(path=ALERTED_FILE):
    return botkit.load_json(path, default={}) or {}


def new_urgent(findings, alerted, now, kinds=None):
    """Urgent findings of the kinds that get an email and that were not emailed
    in the last ALERT_TTL_DAYS days."""
    kinds = URGENT_KINDS if kinds is None else kinds
    cutoff = now - timedelta(days=ALERT_TTL_DAYS)
    out = []
    for f in findings:
        if f["severity"] < 3 or f["kind"] not in kinds:
            continue
        sent = alerted.get(f["key"])
        try:
            if sent and datetime.fromisoformat(sent) >= cutoff:
                continue
        except ValueError:
            pass
        out.append(f)
    return out


def remember_alerts(keys, alerted, now):
    out = {k: v for k, v in alerted.items() if _recent(v, now, ALERT_KEEP_DAYS)}
    stamp = now.isoformat(timespec="seconds")
    out.update({k: stamp for k in keys})
    return out


def _recent(stamp, now, days):
    try:
        return datetime.fromisoformat(stamp) >= now - timedelta(days=days)
    except (TypeError, ValueError):
        return False


DISCLAIMER = ("Đây là cảnh báo tham khảo từ mô hình (Open-Meteo, GloFAS) và nguồn quốc tế (GDACS, USGS), "
              "không thay tin chính thức. Hãy theo dõi tin của Trung tâm Dự báo khí tượng thủy văn quốc gia "
              f"({OFFICIAL_URL}) và chính quyền địa phương.")


def build_subject(urgent, now):
    titles = [f["title"] for f in urgent[:2]]
    more = f" và {len(urgent) - 2} cảnh báo khác" if len(urgent) > 2 else ""
    return f"Cảnh báo thiên tai: {'; '.join(titles)}{more} - {now.strftime('%d/%m/%Y')}"


def build_plain_text(urgent, others, timestamp):
    lines = [f"Cảnh báo thiên tai lúc {timestamp}", ""]
    for f in urgent:
        lines += [f"! {f['title']}", f"  {f['detail']}"] + ([f"  {f['url']}"] if f.get("url") else []) + [""]
    if others:
        lines.append("Các cảnh báo khác đang có:")
        lines += [f"- {f['title']}" for f in others[:15]] + [""]
    lines += [f"Bản đồ và biểu đồ: {PAGE_URL}", "", DISCLAIMER]
    return "\n".join(lines)


SEVERITY_COLORS = {3: ("#b3261e", "#fdecea"), 2: ("#b26a00", "#fff4e0"), 1: ("#555555", "#f2f2f2")}


def build_html(urgent, others, timestamp):
    cards = []
    for f in urgent:
        fg, bg = SEVERITY_COLORS[3]
        link = (f'<div style="margin-top:6px;font-size:13px;"><a href="{escape(f["url"])}" style="color:{fg};">Chi tiết từ nguồn</a></div>'
                if f.get("url") else "")
        cards.append(f'<div style="border-left:4px solid {fg};background:{bg};border-radius:8px;padding:12px 14px;margin:0 0 10px;">'
                     f'<div style="font-size:16px;font-weight:700;color:{fg};">{escape(f["title"])}</div>'
                     f'<div style="font-size:14px;line-height:1.5;margin-top:4px;color:#111;">{escape(f["detail"])}</div>{link}</div>')
    rest = ""
    if others:
        items = "".join(f'<li style="margin:0 0 3px;">{escape(f["title"])}</li>' for f in others[:15])
        rest = (f'<h2 style="font-size:15px;margin:16px 0 6px;">Các cảnh báo khác đang có</h2>'
                f'<ul style="margin:0;padding-left:20px;font-size:14px;line-height:1.45;">{items}</ul>')
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f4f4f4;">
<div style="max-width:560px;margin:0 auto;padding:16px;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#111;">
  <div style="background:#fff;border-radius:12px;padding:18px;">
    <h1 style="font-size:19px;margin:0 0 4px;">Cảnh báo thiên tai</h1>
    <div style="font-size:13px;color:#555;margin:0 0 14px;">{escape(timestamp)}</div>
    {''.join(cards)}
    {rest}
    <p style="margin:16px 0 0;font-size:14px;"><a href="{PAGE_URL}" style="color:#1a56db;">Xem bản đồ và biểu đồ</a></p>
    <div style="font-size:12px;color:#666;line-height:1.5;margin-top:10px;">{escape(DISCLAIMER)}</div>
  </div>
</div>
</body></html>"""


# --- Commands -----------------------------------------------------------------------

def resolve_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(TIMEZONE))
    except Exception:
        return datetime.now().astimezone()


def _clear_email_dir():
    os.makedirs(EMAIL_DIR, exist_ok=True)
    for name in os.listdir(EMAIL_DIR):
        os.remove(os.path.join(EMAIL_DIR, name))


def _write_email(subject, html_body, text_body, meta):
    os.makedirs(EMAIL_DIR, exist_ok=True)
    for name, content in (("subject.txt", subject), ("body.html", html_body), ("body.txt", text_body)):
        with open(os.path.join(EMAIL_DIR, name), "w", encoding="utf-8") as f:
            f.write(content)
    botkit.save_json(os.path.join(EMAIL_DIR, "meta.json"), meta)


def _try(name, sources, fn, *args):
    try:
        result = fn(*args)
        sources[name] = {"ok": True}
        return result
    except Exception as e:  # one source's failure must not stop the others
        print(f"  {name} failed: {e}", file=sys.stderr)
        sources[name] = {"ok": False, "error": str(e)[:300]}
        return None


def read_flood(thresholds, now, sources, fetch=None):
    """Today's river series: from state/flood.json when already read today
    (GloFAS changes once a day), else from Open-Meteo."""
    today = now.strftime("%Y-%m-%d")
    cache = botkit.load_json(FLOOD_CACHE, default={}) or {}
    ids = [r["id"] for r in RIVERS]
    if cache.get("date") == today and cache.get("ids") == ids:
        sources["flood"] = {"ok": True, "cached": True}
        return cache["daily"]
    daily = _try("flood", sources, fetch or fetch_flood, thresholds)
    if daily is not None:
        botkit.save_json(FLOOD_CACHE, {"date": today, "ids": ids, "daily": daily})
        return daily
    if cache.get("ids") == ids and cache.get("daily"):
        sources["flood"]["stale"] = cache.get("date")
        return cache["daily"]  # yesterday's forecast still covers today
    return None


def evaluate(now, thresholds, flood, weather, gdacs, quakes):
    """Everything the page, the summary and the email need, from the raw answers
    (any of which may be None when its source failed)."""
    today = now.strftime("%Y-%m-%d")
    rivers = [river_entry(r, d, thresholds, today) for r, d in zip(RIVERS, flood)] if flood else []
    cities = [city_entry(c, d) for c, d in zip(CITIES, weather)] if weather else []
    findings = river_findings(rivers, today) + weather_findings(cities, today)
    storms, quake_list = [], []
    if gdacs is not None:
        found, storms = gdacs_findings(gdacs, today)
        findings += found
    if quakes is not None:
        found, quake_list = quake_findings(quakes, now)
        findings += found
    return {"rivers": rivers, "cities": cities, "storms": storms, "quakes": quake_list,
            "findings": sort_findings(findings)}


def write_status(result, sources, email_due, now, path=STATUS_FILE):
    ok = any(s.get("ok") for s in sources.values())
    botkit.save_json(path, {
        "repo": "air-quality-emailer/thien-tai",
        "status": "ok" if ok else "source failed",
        "email_due": email_due,
        "sources": sources,
        "settings": {"urgent_kinds": sorted(URGENT_KINDS), "rain_urgent_mm": RAIN_URGENT_MM,
                     "river_urgent_rp": RIVER_URGENT_RP, "storm_urgent_km": STORM_URGENT_KM},
        "updated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "today": now.strftime("%Y-%m-%d"),
        **result,
    }, trailing_newline=True)


def cmd_generate():
    print(f"thien_tai.py version {SCRIPT_VERSION}")
    _clear_email_dir()
    now = resolve_now()
    today = now.strftime("%Y-%m-%d")

    thresholds = load_thresholds()
    if any(not thresholds.get(r["id"]) for r in RIVERS):
        print("Computing the flood levels of rivers that have none yet...")
        try:
            built = build_thresholds(existing=thresholds)
        except Exception as e:
            print(f"  Could not compute flood levels: {e}", file=sys.stderr)
            built = thresholds
        if built != thresholds:
            thresholds = built
            save_thresholds(thresholds)

    sources = {}
    flood = read_flood(thresholds, now, sources)
    weather = _try("weather", sources, fetch_weather)
    gdacs = _try("gdacs", sources, fetch_gdacs)
    quakes = _try("usgs", sources, fetch_quakes, now)

    result = evaluate(now, thresholds, flood, weather, gdacs, quakes)
    findings = result["findings"]
    print(f"  {len(findings)} findings, {sum(1 for f in findings if f['severity'] == 3)} urgent")

    if any(s.get("ok") for s in sources.values()):
        botkit.save_digest(**digest_section(findings, result["rivers"], today, sources))

    urgent = new_urgent(findings, load_alerted(), now)
    write_status(result, sources, bool(urgent), now)
    if not urgent:
        botkit.save_json(os.path.join(EMAIL_DIR, "meta.json"), {"send": False})
        print("Nothing new that is urgent - no email.")
        return
    keys = {f["key"] for f in urgent}
    others = [f for f in findings if f["key"] not in keys and f["severity"] >= 2]
    timestamp = now.strftime("%H:%M %d/%m/%Y")
    subject = build_subject(urgent, now)
    _write_email(subject, build_html(urgent, others, timestamp), build_plain_text(urgent, others, timestamp),
                 {"send": True, "keys": sorted(keys)})
    print(f"Generated email: {subject}")


def cmd_send():
    botkit.require_env("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "THIEN_TAI_RECIPIENT")
    meta = botkit.load_json(os.path.join(EMAIL_DIR, "meta.json"), default=None)
    if meta is None:
        print("No meta.json found - run 'generate' first.", file=sys.stderr)
        sys.exit(1)
    if not meta.get("send"):
        print("Nothing to send this run.")
        return
    draft = botkit.read_draft(EMAIL_DIR)
    msg = botkit.build_email(draft["subject"], formataddr((SENDER_NAME, GMAIL_ADDRESS)), THIEN_TAI_RECIPIENT,
                             draft["text"], draft["html"], charset="utf-8")
    botkit.send_email(msg, GMAIL_ADDRESS, GMAIL_APP_PASSWORD)
    print("Sent!")
    now = resolve_now()
    botkit.save_json(ALERTED_FILE, remember_alerts(meta.get("keys") or [], load_alerted(), now), sort_keys=True)
    botkit.save_json(LAST_EMAIL_FILE, {"subject": draft["subject"], "preview": draft["text"][:1500],
                                       "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def cmd_thresholds():
    """Compute every river's flood levels again (e.g. after moving a point)."""
    save_thresholds(build_thresholds(existing={}))
    print(f"Wrote {THRESHOLDS_FILE}")


def sample_findings():
    return sort_findings([
        {"kind": "storm", "severity": 3, "key": "storm:1:3", "title": "Bão/áp thấp nhiệt đới KAJIKI-26",
         "detail": "Cách Đà Nẵng khoảng 284 km (GDACS mức Orange). Gió mạnh nhất 148 km/h.",
         "place": "Biển Đông", "lat": 17.5, "lon": 110.4, "date": "2026-08-24", "url": None},
        {"kind": "river", "severity": 3, "key": "river:thu-bon-cau-lau:5", "title": "Lũ lớn trên Sông Thu Bồn tại Câu Lâu (Quảng Nam)",
         "detail": "Dự báo đỉnh 5.400 m³/s ngày 26/08, vượt mức lũ 5 năm một lần (4.900 m³/s) của mô hình.",
         "place": "Câu Lâu (Quảng Nam)", "lat": 15.86, "lon": 108.28, "date": "2026-08-26"},
        {"kind": "rain", "severity": 2, "key": "rain:hue:2026-08-25:2", "title": "Mưa rất to ở Huế ngày mai",
         "detail": "Lượng mưa dự báo 130 mm trong ngày.", "name": "Mưa rất to", "value": 130,
         "place": "Huế", "lat": 16.46, "lon": 107.59, "date": "2026-08-25"},
    ])


def cmd_preview():
    findings = sample_findings()
    urgent = [f for f in findings if f["severity"] == 3]
    others = [f for f in findings if f["severity"] < 3]
    timestamp = "08:23 24/08/2026"
    with open("preview.html", "w", encoding="utf-8") as f:
        f.write(build_html(urgent, others, timestamp))
    with open("preview.txt", "w", encoding="utf-8") as f:
        f.write(build_subject(urgent, datetime(2026, 8, 24, 8, 23)) + "\n\n" + build_plain_text(urgent, others, timestamp))
    print("Wrote preview.html and preview.txt")


def main():
    commands = {"generate": cmd_generate, "send": cmd_send, "thresholds": cmd_thresholds, "preview": cmd_preview}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print("Usage: python thien_tai.py [generate|send|thresholds|preview]", file=sys.stderr)
        sys.exit(2)
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()
