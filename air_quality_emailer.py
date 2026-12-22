#!/usr/bin/env python3
"""
Air quality (AQI) in Hà Nội and TP.HCM -> Email, only on bad mornings

Every morning it reads the air quality index (US AQI scale) for Hà Nội and
Ho Chi Minh City. If either city is at or above the threshold (default 101,
"Kém" / unhealthy for sensitive groups), it emails the readings with a short
suggestion for each city (wear a mask, close the windows, ...). On a clean
morning nothing is sent.

Runs in two phases, like the sibling *-emailer repos:

    python air_quality_emailer.py generate
        -> reads the AQI, writes docs/latest.json (the status page),
           aqi_history.csv (the highest AQI of every day, for the chart)
           and, on a bad morning, the email to ./email/

    python air_quality_emailer.py send
        -> sends ./email/* via Gmail SMTP and writes latest.json
           (the "last email" line on emailer-dashboard)

    python air_quality_emailer.py preview
        -> writes preview.html / preview.txt from sample data, no network

DATA
----
Default: Open-Meteo's air-quality API (CAMS global model, no key needed).
It is a model at ~45 km resolution, so it gives the city-wide picture and
can differ from a single monitoring station.

Optional: set WAQI_TOKEN (free, https://aqicn.org/data-platform/token/) to
read the nearest real monitoring station from the World Air Quality Index
project instead. If WAQI fails for a city, that city falls back to
Open-Meteo.

ENVIRONMENT
-----------
    GMAIL_ADDRESS           sender Gmail address (required for send)
    GMAIL_APP_PASSWORD      Gmail App Password (required for send)
    AIR_QUALITY_RECIPIENT   where to send the email (required for send)
    WAQI_TOKEN              optional, use WAQI station data
    AQI_THRESHOLD           optional, email when a city's AQI >= this, default 101
    ALWAYS_SEND             optional, "true" = email every morning, default false
    DAY_START_HOUR          optional, start of the hours checked in today's
                            forecast, default 6
    DAY_END_HOUR            optional, end of those hours, default 21
    TIMEZONE                optional, default Asia/Ho_Chi_Minh
"""

import csv
import json
import os
import smtplib
import ssl
import sys
import time
from datetime import datetime, timezone
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape

import requests

import botchart

SCRIPT_VERSION = "1.0"
USER_AGENT = "air-quality-emailer/1.0 (personal morning alert)"

OPEN_METEO_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WAQI_URL = "https://api.waqi.info/feed/geo:{lat};{lon}/"

# (id, name, latitude, longitude): city centres.
CITIES = [
    ("hanoi", "Hà Nội", 21.0285, 105.8542),
    ("hcm", "TP.HCM", 10.7769, 106.7009),
]

EMAIL_DIR = "email"
STATUS_FILE = os.path.join("docs", "latest.json")  # read by docs/ and the dashboard's warning check
LAST_EMAIL_FILE = "latest.json"  # read by emailer-dashboard's "last email" line
HISTORY_FILE = "aqi_history.csv"  # date,city,aqi: the day's highest AQI (read by emailer-dashboard)
CHART_FILE = "chart.png"
CHART_DAYS = 90
PAST_DAYS = 92  # as far back as Open-Meteo's air-quality API goes


def _env(name, default=""):
    """A setting, treating an empty string (an unset repository variable in
    the workflow) the same as not set."""
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _int_env(name, default):
    try:
        return int(float(_env(name, str(default))))
    except ValueError:
        print(f"{name}={os.environ.get(name)!r} is not a number, using {default}", file=sys.stderr)
        return default


GMAIL_ADDRESS = _env("GMAIL_ADDRESS")
GMAIL_APP_PASSWORD = _env("GMAIL_APP_PASSWORD")
AIR_QUALITY_RECIPIENT = _env("AIR_QUALITY_RECIPIENT")
WAQI_TOKEN = _env("WAQI_TOKEN")
AQI_THRESHOLD = _int_env("AQI_THRESHOLD", 101)
ALWAYS_SEND = _env("ALWAYS_SEND", "false").lower() in ("1", "true", "yes")
DAY_START_HOUR = _int_env("DAY_START_HOUR", 6)
DAY_END_HOUR = _int_env("DAY_END_HOUR", 21)
TIMEZONE = _env("TIMEZONE", "Asia/Ho_Chi_Minh")


# --- AQI levels ------------------------------------------------------------
# US EPA breakpoints, with the same Vietnamese names Vietnam's own VN_AQI uses.
# (upper bound, name, colour, text colour, advice)
LEVELS = [
    (50, "Tốt", "#00e400", "#000000", [
        "Không khí trong lành, sinh hoạt bình thường.",
    ]),
    (100, "Trung bình", "#ffff00", "#000000", [
        "Người rất nhạy cảm với ô nhiễm nên hạn chế vận động mạnh ngoài trời lâu.",
    ]),
    (150, "Kém", "#ff7e00", "#000000", [
        "Trẻ nhỏ, người già, phụ nữ mang thai và người có bệnh tim phổi nên đeo khẩu trang khi ra ngoài và giảm vận động mạnh ngoài trời.",
        "Đi xe máy đường dài thì nên đeo khẩu trang.",
    ]),
    (200, "Xấu", "#ff0000", "#ffffff", [
        "Mọi người nên đeo khẩu trang lọc bụi mịn (N95/KN95) khi ra đường.",
        "Hạn chế tập thể dục ngoài trời; đóng cửa sổ, bật máy lọc không khí nếu có.",
    ]),
    (300, "Rất xấu", "#8f3f97", "#ffffff", [
        "Hạn chế ra ngoài; nếu phải ra đường, đeo khẩu trang N95/KN95.",
        "Đóng cửa, bật máy lọc không khí, không tập thể dục ngoài trời.",
    ]),
    (float("inf"), "Nguy hại", "#7e0023", "#ffffff", [
        "Ở trong nhà, đóng kín cửa và bật máy lọc không khí.",
        "Người có bệnh hô hấp hoặc tim mạch nên theo dõi sức khỏe và mang theo thuốc.",
    ]),
]


def level_for(aqi):
    """The LEVELS entry for an AQI value, as a dict."""
    for upper, name, color, text_color, advice in LEVELS:
        if aqi <= upper:
            return {"name": name, "color": color, "text_color": text_color, "advice": advice}
    raise AssertionError("unreachable")


# --- Fetching --------------------------------------------------------------

def http_get_json(url, params=None, timeout=20, attempts=2):
    """GET a JSON document, retrying once on a network error or 5xx."""
    last_error = None
    for attempt in range(attempts):
        try:
            resp = requests.get(url, params=params, timeout=timeout,
                                headers={"User-Agent": USER_AGENT})
            if resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as e:
            last_error = e
            if attempt + 1 < attempts:
                time.sleep(3)
    raise last_error


def _number(value):
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def parse_open_meteo(location, today, start_hour=None, end_hour=None):
    """One location's Open-Meteo answer -> reading dict (no city name yet).

    'today' is the local date as YYYY-MM-DD. The peak is the highest hourly
    us_aqi between start_hour and end_hour today, from the current hour on.
    """
    start_hour = DAY_START_HOUR if start_hour is None else start_hour
    end_hour = DAY_END_HOUR if end_hour is None else end_hour
    current = location.get("current") or {}
    aqi = _number(current.get("us_aqi"))
    if aqi is None:
        raise ValueError("Open-Meteo answer has no current us_aqi")
    now_hour = (current.get("time") or "")[:13]  # "YYYY-MM-DDTHH"

    peak, peak_time = None, None
    hourly = location.get("hourly") or {}
    for t, v in zip(hourly.get("time") or [], hourly.get("us_aqi") or []):
        v = _number(v)
        if v is None or not t.startswith(today):
            continue
        hour = int(t[11:13])
        if not (start_hour <= hour <= end_hour) or (now_hour and t[:13] < now_hour):
            continue
        if peak is None or v > peak:
            peak, peak_time = v, t
    return {
        "aqi": round(aqi),
        "pm25": _number(current.get("pm2_5")),
        "pm10": _number(current.get("pm10")),
        "time": current.get("time"),
        "peak": None if peak is None else round(peak),
        "peak_time": peak_time,
        "source": "Open-Meteo (CAMS)",
        "station": None,
    }


def fetch_open_meteo(cities, today):
    """{city_id: reading} for every city, in one request."""
    params = {
        "latitude": ",".join(str(c[2]) for c in cities),
        "longitude": ",".join(str(c[3]) for c in cities),
        "current": "us_aqi,pm2_5,pm10",
        "hourly": "us_aqi",
        "timezone": TIMEZONE,
        "forecast_days": 1,
    }
    data = http_get_json(OPEN_METEO_URL, params)
    locations = data if isinstance(data, list) else [data]
    if len(locations) != len(cities):
        raise ValueError(f"Open-Meteo returned {len(locations)} locations for {len(cities)} cities")
    return {c[0]: parse_open_meteo(loc, today) for c, loc in zip(cities, locations)}


def parse_waqi(payload, today):
    """A WAQI feed answer -> reading dict. WAQI's 'aqi' is on the US scale."""
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        detail = payload.get("data") if isinstance(payload, dict) else payload
        raise ValueError(f"WAQI error: {detail}")
    data = payload.get("data") or {}
    aqi = _number(data.get("aqi"))  # "-" when the station has no reading
    if aqi is None:
        raise ValueError("WAQI station has no current AQI")
    iaqi = data.get("iaqi") or {}
    peak = None
    for day in ((data.get("forecast") or {}).get("daily") or {}).get("pm25") or []:
        if day.get("day") == today:
            peak = _number(day.get("max"))
    return {
        "aqi": round(aqi),
        "pm25": None,  # WAQI gives the PM2.5 sub-index, not µg/m³
        "pm10": None,
        "time": (data.get("time") or {}).get("s"),
        "peak": None if peak is None else round(peak),
        "peak_time": f"{today}T" if peak is not None else None,
        "source": "WAQI",
        "station": (data.get("city") or {}).get("name"),
    }


def fetch_waqi(city, today):
    _, _, lat, lon = city
    return parse_waqi(http_get_json(WAQI_URL.format(lat=lat, lon=lon), {"token": WAQI_TOKEN}), today)


def fetch_readings(today):
    """[(city, reading or None, error or None)] for every city.

    WAQI first when WAQI_TOKEN is set, Open-Meteo for whatever is left."""
    readings, errors = {}, {}
    if WAQI_TOKEN:
        for city in CITIES:
            try:
                readings[city[0]] = fetch_waqi(city, today)
            except Exception as e:  # one city's failure must not stop the others
                errors[city[0]] = f"WAQI: {e}"
                print(f"  WAQI failed for {city[1]}: {e}", file=sys.stderr)
    left = [c for c in CITIES if c[0] not in readings]
    if left:
        try:
            readings.update(fetch_open_meteo(left, today))
        except Exception as e:
            print(f"  Open-Meteo failed: {e}", file=sys.stderr)
            for c in left:
                errors[c[0]] = "; ".join(filter(None, [errors.get(c[0]), f"Open-Meteo: {e}"]))
    return [(c, readings.get(c[0]), None if c[0] in readings else errors.get(c[0])) for c in CITIES]


# --- History ---------------------------------------------------------------

def parse_daily_peaks(location, last_day, start_hour=None, end_hour=None):
    """{"YYYY-MM-DD": highest hourly us_aqi between start_hour and end_hour} up
    to last_day, from one location's Open-Meteo answer."""
    start_hour = DAY_START_HOUR if start_hour is None else start_hour
    end_hour = DAY_END_HOUR if end_hour is None else end_hour
    peaks = {}
    hourly = location.get("hourly") or {}
    for t, v in zip(hourly.get("time") or [], hourly.get("us_aqi") or []):
        v = _number(v)
        if v is None or t[:10] > last_day or not start_hour <= int(t[11:13]) <= end_hour:
            continue
        peaks[t[:10]] = max(round(v), peaks.get(t[:10], 0))
    return peaks


def fetch_daily_peaks(today):
    """{city name: {day: peak}} for the last PAST_DAYS days and today. A request
    of its own, so a problem with it can't stop this morning's readings."""
    params = {
        "latitude": ",".join(str(c[2]) for c in CITIES),
        "longitude": ",".join(str(c[3]) for c in CITIES),
        "hourly": "us_aqi",
        "timezone": TIMEZONE,
        "past_days": PAST_DAYS,
        "forecast_days": 1,
    }
    data = http_get_json(OPEN_METEO_URL, params)
    locations = data if isinstance(data, list) else [data]
    if len(locations) != len(CITIES):
        raise ValueError(f"Open-Meteo returned {len(locations)} locations for {len(CITIES)} cities")
    return {c[1]: parse_daily_peaks(loc, today) for c, loc in zip(CITIES, locations)}


def load_history():
    """{(day, city name): aqi} from HISTORY_FILE."""
    history = {}
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                aqi = _number(row.get("aqi"))
                if row.get("date") and row.get("city") and aqi is not None:
                    history[row["date"], row["city"]] = round(aqi)
    return history


def update_history(results, today):
    """Bring HISTORY_FILE up to date and return it.

    Open-Meteo gives the last PAST_DAYS days every time, so the first run
    already has three months, a day without a run leaves no gap, and yesterday's
    forecast is replaced by the model's later value. If that request fails,
    today's row comes from this morning's reading instead. Always Open-Meteo,
    never WAQI: a station and the city model differ, and mixing them would
    look like a change in the air.
    """
    history = load_history()
    try:
        for name, peaks in fetch_daily_peaks(today).items():
            history.update({(day, name): aqi for day, aqi in peaks.items()})
    except Exception as e:  # the chart must never stop the alert
        print(f"  Could not read the past days' AQI ({e}); keeping the saved ones", file=sys.stderr)
        for city, r, _ in results:
            if r and r["source"].startswith("Open-Meteo"):
                history[today, city[1]] = worst(r)
    if history:
        with open(HISTORY_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["date", "city", "aqi"])
            writer.writerows([day, name, aqi] for (day, name), aqi in sorted(history.items()))
    return history


def history_chart(history, today):
    """botchart.email_chart()'s {"png", "html", "text"}: one small chart per city."""
    panels = [botchart.panel(c[1], [(day, aqi) for (day, name), aqi in sorted(history.items()) if name == c[1]],
                             days=CHART_DAYS, today=today, good="down", change=False)
              for c in CITIES]
    return botchart.email_chart("aqichart", panels, note=(
        "AQI cao nhất mỗi ngày theo Open-Meteo, hôm nay là dự báo. Trên 100 là kém, trên 150 là xấu."))


# --- Deciding --------------------------------------------------------------

def worst(reading):
    """The higher of the current reading and today's forecast peak."""
    return max(v for v in (reading["aqi"], reading.get("peak")) if v is not None)


def is_bad(reading, threshold=None):
    threshold = AQI_THRESHOLD if threshold is None else threshold
    return reading is not None and worst(reading) >= threshold


# --- Email -----------------------------------------------------------------

def _fmt_time(value):
    """'2026-12-21T06:15' or '2026-12-21 06:00:00' -> '06:15 21/12'."""
    if not value:
        return ""
    try:
        d = datetime.fromisoformat(value.replace(" ", "T")[:16])
        return d.strftime("%H:%M %d/%m")
    except ValueError:
        return value


def _peak_text(reading):
    if reading.get("peak") is None:
        return ""
    lvl = level_for(reading["peak"])
    when = reading.get("peak_time") or ""
    hour = f" lúc {when[11:13]}h" if len(when) >= 13 else ""
    return f"Cao nhất hôm nay{hour}: {reading['peak']} ({lvl['name']})"


def build_subject(results, now):
    bad = [(c, r) for c, r, _ in results if is_bad(r)]
    date = now.strftime("%d/%m/%Y")
    if not bad:
        parts = [f"{c[1]} {r['aqi']}" for c, r, _ in results if r]
        return f"AQI sáng nay: {', '.join(parts) or 'không đọc được'} - {date}"
    parts = [f"{c[1]} AQI {worst(r)} ({level_for(worst(r))['name']})" for c, r in bad]
    return f"Không khí xấu: {', '.join(parts)} - {date}"


def build_plain_text(results, timestamp, threshold=None, chart=None):
    threshold = AQI_THRESHOLD if threshold is None else threshold
    lines = [f"Chất lượng không khí sáng {timestamp}", ""]
    for city, r, err in results:
        if r is None:
            lines += [f"{city[1]}: không đọc được dữ liệu ({err})", ""]
            continue
        lvl = level_for(worst(r))
        lines.append(f"{city[1]}: AQI {r['aqi']} ({level_for(r['aqi'])['name']})")
        extra = [x for x in (
            f"PM2.5 {r['pm25']:.0f} µg/m³" if r.get("pm25") is not None else "",
            _peak_text(r),
        ) if x]
        if extra:
            lines.append("  " + " · ".join(extra))
        for tip in lvl["advice"]:
            lines.append(f"  - {tip}")
        lines.append("")
    if chart:
        lines += ["AQI cao nhất mỗi ngày:"] + chart["text"] + [""]
    lines += [
        f"Email này chỉ gửi khi AQI (thang US) của một thành phố từ {threshold} trở lên.",
        "Nguồn: " + ", ".join(sorted({r['source'] for _, r, _ in results if r})) +
        ". Open-Meteo dùng dữ liệu CAMS (Copernicus).",
    ]
    return "\n".join(lines)


def render_city_html(city, r, err):
    if r is None:
        return (f'<div style="border:1px solid #ddd;border-radius:10px;padding:14px 16px;margin:0 0 12px;">'
                f'<div style="font-size:16px;font-weight:600;">{escape(city[1])}</div>'
                f'<div style="color:#a00;font-size:13px;margin-top:4px;">Không đọc được dữ liệu: {escape(err or "")}</div></div>')
    now_lvl = level_for(r["aqi"])
    lvl = level_for(worst(r))
    facts = []
    if r.get("pm25") is not None:
        facts.append(f"PM2.5 {r['pm25']:.0f} µg/m³")
    if r.get("pm10") is not None:
        facts.append(f"PM10 {r['pm10']:.0f} µg/m³")
    if _peak_text(r):
        facts.append(_peak_text(r))
    where = f" · trạm {r['station']}" if r.get("station") else ""
    advice = "".join(f'<li style="margin:0 0 4px;">{escape(t)}</li>' for t in lvl["advice"])
    return f"""
<div style="border:1px solid #ddd;border-radius:10px;padding:14px 16px;margin:0 0 12px;">
  <table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;"><tr>
    <td style="vertical-align:middle;">
      <div style="font-size:17px;font-weight:600;">{escape(city[1])}</div>
      <div style="font-size:13px;color:#555;margin-top:2px;">{escape(_fmt_time(r.get('time')))}{escape(where)}</div>
    </td>
    <td style="text-align:right;vertical-align:middle;">
      <span style="display:inline-block;background:{now_lvl['color']};color:{now_lvl['text_color']};border-radius:8px;padding:6px 12px;font-size:22px;font-weight:700;">{r['aqi']}</span>
      <div style="font-size:13px;margin-top:4px;">{escape(now_lvl['name'])}</div>
    </td>
  </tr></table>
  <div style="font-size:13px;color:#333;margin-top:8px;">{escape(' · '.join(facts))}</div>
  <ul style="margin:10px 0 0;padding-left:20px;font-size:14px;line-height:1.45;">{advice}</ul>
</div>"""


def build_html(results, timestamp, threshold=None, chart=None):
    threshold = AQI_THRESHOLD if threshold is None else threshold
    cards = "".join(render_city_html(c, r, e) for c, r, e in results)
    chart_html = (f'<h2 style="font-size:15px;margin:16px 0 8px;">Những ngày qua</h2>{chart["html"]}'
                  if chart else "")
    sources = ", ".join(sorted({r["source"] for _, r, _ in results if r})) or "không có"
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f4f4f4;">
<div style="max-width:560px;margin:0 auto;padding:16px;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#111;">
  <div style="background:#fff;border-radius:12px;padding:18px;">
    <h1 style="font-size:19px;margin:0 0 4px;">Chất lượng không khí sáng nay</h1>
    <div style="font-size:13px;color:#555;margin:0 0 14px;">{escape(timestamp)}</div>
    {cards}
    {chart_html}
    <div style="font-size:12px;color:#666;line-height:1.5;margin-top:8px;">
      Email này chỉ gửi khi AQI (thang US) của Hà Nội hoặc TP.HCM, lúc này hoặc trong dự báo hôm nay,
      từ {threshold} trở lên. Nguồn: {escape(sources)}. Open-Meteo dùng dữ liệu CAMS (Copernicus),
      là mô hình theo vùng nên có thể khác số của một trạm đo.
    </div>
  </div>
</div>
</body></html>"""


# --- Status files ------------------------------------------------------------

def write_status(results, status, will_send, now):
    os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
    cities = []
    for city, r, err in results:
        entry = {"id": city[0], "name": city[1]}
        if r is None:
            entry["error"] = err
        else:
            entry.update({k: r.get(k) for k in ("aqi", "pm25", "pm10", "time", "peak", "peak_time", "source", "station")})
            entry["level"] = level_for(r["aqi"])["name"]
            entry["bad"] = is_bad(r)
        cities.append(entry)
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "repo": "air-quality-emailer",
            "status": status,
            "email_due": will_send,
            "threshold": AQI_THRESHOLD,
            "cities": cities,
            "updated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        }, f, ensure_ascii=False, indent=2)


def resolve_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(TIMEZONE))
    except Exception:
        return datetime.now().astimezone()


# --- Commands --------------------------------------------------------------

def _clear_email_dir():
    os.makedirs(EMAIL_DIR, exist_ok=True)
    for name in os.listdir(EMAIL_DIR):
        os.remove(os.path.join(EMAIL_DIR, name))


def _write_email(subject, html_body, text_body, meta):
    for name, content in (("subject.txt", subject), ("body.html", html_body), ("body.txt", text_body)):
        with open(os.path.join(EMAIL_DIR, name), "w", encoding="utf-8") as f:
            f.write(content)
    with open(os.path.join(EMAIL_DIR, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)


def cmd_generate():
    print(f"air_quality_emailer.py version {SCRIPT_VERSION}, threshold {AQI_THRESHOLD}")
    _clear_email_dir()
    now = resolve_now()
    results = fetch_readings(now.strftime("%Y-%m-%d"))
    for city, r, err in results:
        if r:
            print(f"  {city[1]}: AQI {r['aqi']}, peak today {r.get('peak')}, source {r['source']}")
        else:
            print(f"  {city[1]}: no reading ({err})", file=sys.stderr)

    if not any(r for _, r, _ in results):
        write_status(results, "source failed", False, now)
        with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
            json.dump({"send": False}, f)
        print("No city could be read this run - not sending.", file=sys.stderr)
        return

    send = ALWAYS_SEND or any(is_bad(r) for _, r, _ in results)
    write_status(results, "ok", send, now)
    history = update_history(results, now.strftime("%Y-%m-%d"))
    if not send:
        with open(os.path.join(EMAIL_DIR, "meta.json"), "w") as f:
            json.dump({"send": False}, f)
        print("Air is fine in every city - no email this morning.")
        return

    timestamp = now.strftime("%H:%M %d/%m/%Y")
    subject = build_subject(results, now)
    chart = history_chart(history, now.strftime("%Y-%m-%d"))
    _write_email(subject, build_html(results, timestamp, chart=chart),
                 build_plain_text(results, timestamp, chart=chart), {"send": True})
    if chart["png"]:
        with open(os.path.join(EMAIL_DIR, CHART_FILE), "wb") as f:
            f.write(chart["png"])
    print(f"Generated email: {subject}")


def cmd_send():
    missing = [n for n, v in (("GMAIL_ADDRESS", GMAIL_ADDRESS), ("GMAIL_APP_PASSWORD", GMAIL_APP_PASSWORD),
                              ("AIR_QUALITY_RECIPIENT", AIR_QUALITY_RECIPIENT)) if not v]
    if missing:
        print(f"Missing required environment variables: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)
    meta_path = os.path.join(EMAIL_DIR, "meta.json")
    if not os.path.exists(meta_path):
        print("No meta.json found - run 'generate' first.", file=sys.stderr)
        sys.exit(1)
    with open(meta_path, encoding="utf-8") as f:
        if not json.load(f).get("send"):
            print("Nothing to send this run.")
            return
    with open(os.path.join(EMAIL_DIR, "subject.txt"), encoding="utf-8") as f:
        subject = f.read()
    with open(os.path.join(EMAIL_DIR, "body.html"), encoding="utf-8") as f:
        html_body = f.read()
    with open(os.path.join(EMAIL_DIR, "body.txt"), encoding="utf-8") as f:
        text_body = f.read()

    body = MIMEMultipart("alternative")
    body.attach(MIMEText(text_body, "plain", "utf-8"))
    body.attach(MIMEText(html_body, "html", "utf-8"))
    msg = body
    chart_path = os.path.join(EMAIL_DIR, CHART_FILE)  # EMAIL_DIR is emptied by every generate
    if os.path.exists(chart_path):
        # "related" lets <img src="cid:aqichart"> find the image.
        msg = MIMEMultipart("related")
        msg.attach(body)
        with open(chart_path, "rb") as f:
            image = MIMEImage(f.read(), "png")
        image.add_header("Content-ID", "<aqichart>")
        image.add_header("Content-Disposition", "inline", filename="bieu-do.png")
        msg.attach(image)
    msg["Subject"] = subject
    msg["From"] = GMAIL_ADDRESS
    msg["To"] = AIR_QUALITY_RECIPIENT
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as server:
        server.login(GMAIL_ADDRESS, GMAIL_APP_PASSWORD)
        server.send_message(msg)
    print("Sent!")

    with open(LAST_EMAIL_FILE, "w", encoding="utf-8") as f:
        json.dump({"subject": subject, "preview": text_body[:1500],
                   "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                  f, ensure_ascii=False, indent=2)


SAMPLE_RESULTS = [
    (CITIES[0], {"aqi": 168, "pm25": 89.0, "pm10": 120.0, "time": "2026-12-21T06:15", "peak": 182,
                 "peak_time": "2026-12-21T08:00", "source": "Open-Meteo (CAMS)", "station": None}, None),
    (CITIES[1], {"aqi": 92, "pm25": 31.0, "pm10": 45.0, "time": "2026-12-21T06:15", "peak": 104,
                 "peak_time": "2026-12-21T19:00", "source": "Open-Meteo (CAMS)", "station": None}, None),
]


def cmd_preview():
    """preview.html / preview.txt from sample data, with no network calls."""
    timestamp = "06:15 21/12/2026"
    with open("preview.html", "w", encoding="utf-8") as f:
        f.write(build_html(SAMPLE_RESULTS, timestamp))
    with open("preview.txt", "w", encoding="utf-8") as f:
        f.write(build_subject(SAMPLE_RESULTS, datetime(2026, 12, 21, 6, 15)) + "\n\n" +
                build_plain_text(SAMPLE_RESULTS, timestamp))
    print("Wrote preview.html and preview.txt")


def main():
    commands = {"generate": cmd_generate, "send": cmd_send, "preview": cmd_preview}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print("Usage: python air_quality_emailer.py [generate|send|preview]", file=sys.stderr)
        sys.exit(2)
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()
