"""Made-up answers in the shape each source really sends, for the tests and
for `python tools/sample_page.py`. No network.

The shapes follow the sources' documentation: Open-Meteo returns a list of
locations when given several coordinates, each with a "daily" table; GDACS's
event list is a GeoJSON FeatureCollection (the drought feature is copied from
a real answer of 29/12/2026); USGS's FDSN query is GeoJSON with "mag",
"place", "time" (milliseconds) and [lon, lat, depth]."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import thien_tai as bot

NOW = datetime(2026, 8, 24, 8, 23, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
TODAY = NOW.date().isoformat()


def days(start, n):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


def thresholds():
    """Flood levels for every river: Q2 = 2 x typical, Q5 = 3 x, Q20 = 4.5 x."""
    return {r["id"]: {"q2": 2.0 * r["typical"], "q5": 3.0 * r["typical"], "q20": 4.5 * r["typical"],
                      "median": 0.8 * r["typical"], "years": 10, "lat": r["lat"], "lon": r["lon"], "checked": True}
            for r in bot.RIVERS}


def flood_answer(flooding=("thu-bon-cau-lau",), rising=("huong-hue",)):
    """Open-Meteo Flood API answer for all rivers: 30 past days and 7 forecast
    days. Rivers in `flooding` peak at 3.3 x typical (over Q5), those in
    `rising` at 2.2 x (over Q2), the rest stay at their typical flow."""
    times = days((NOW.date() - timedelta(days=bot.FLOOD_PAST_DAYS)).isoformat(),
                 bot.FLOOD_PAST_DAYS + bot.FLOOD_FORECAST_DAYS)
    out = []
    for r in bot.RIVERS:
        base = r["typical"]
        peak = 3.3 if r["id"] in flooding else 2.2 if r["id"] in rising else 1.0
        q = []
        for i, t in enumerate(times):
            ahead = i - bot.FLOOD_PAST_DAYS
            factor = 1.0 if ahead < 0 else 1.0 + (peak - 1.0) * max(0.0, 1 - abs(ahead - 2) / 3)
            q.append(round(base * factor, 2))
        qmax = [None] * bot.FLOOD_PAST_DAYS + [round(v * 1.25, 2) for v in q[bot.FLOOD_PAST_DAYS:]]
        out.append({"latitude": r["lat"], "longitude": r["lon"], "daily_units": {"river_discharge": "m³/s"},
                    "daily": {"time": times, "river_discharge": q, "river_discharge_max": qmax}})
    return out


def weather_answer():
    """Open-Meteo forecast answer for all cities, 3 days. Huế gets 130 mm
    tomorrow, Đà Nẵng 165 mm, Lào Cai a cold day, Đà Lạt is cold but is
    highland, Vũng Tàu has strong gusts."""
    times = days(TODAY, bot.WEATHER_DAYS)
    out = []
    for c in bot.CITIES:
        daily = {"time": times, "temperature_2m_max": [31, 32, 31], "temperature_2m_min": [25, 25, 24],
                 "temperature_2m_mean": [28, 28.5, 27.6], "precipitation_sum": [2.1, 0, 5.4],
                 "wind_gusts_10m_max": [30, 28, 35]}
        if c["id"] == "hue":
            daily["precipitation_sum"] = [20, 130.4, 60]
        if c["id"] == "da-nang":
            daily["precipitation_sum"] = [12, 165.0, 40]
        if c["id"] == "lao-cai":
            daily["temperature_2m_mean"] = [14.2, 12.6, 16]
            daily["temperature_2m_min"] = [11, 10, 13]
        if c["id"] == "da-lat":
            daily["temperature_2m_mean"] = [12, 12, 12]
        if c["id"] == "vung-tau":
            daily["wind_gusts_10m_max"] = [40, 92, 50]
        if c["id"] == "tp-hcm":
            daily["temperature_2m_max"] = [37.2, 35.1, 34]
        out.append({"latitude": c["lat"], "longitude": c["lon"], "daily": daily})
    return out


def gdacs_answer():
    tc = {
        "type": "Feature", "bbox": [110.4, 17.5, 110.4, 17.5],
        "geometry": {"type": "Point", "coordinates": [110.4, 17.5]},
        "properties": {"eventtype": "TC", "eventid": 1001300, "episodeid": 12, "eventname": "KAJIKI-26",
                       "name": "Tropical Cyclone KAJIKI-26", "alertlevel": "Orange", "alertscore": 2,
                       "iscurrent": "true", "country": "Vietnam",
                       "fromdate": "2026-08-21T00:00:00", "todate": "2026-08-24T00:00:00",
                       "affectedcountries": [{"iso2": "VN", "iso3": "VNM", "countryname": "Vietnam"}],
                       "severitydata": {"severity": 148.0, "severitytext": "Maximum wind speed of 148 km/h",
                                        "severityunit": "km/h"},
                       "url": {"report": "https://www.gdacs.org/report.aspx?eventid=1001300&episodeid=12&eventtype=TC"}}}
    old_tc = {
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [114.0, 15.0]},
        "properties": {"eventtype": "TC", "eventid": 1001200, "eventname": "OLD-26", "alertlevel": "Green",
                       "iscurrent": "false", "todate": "2026-08-23T00:00:00", "affectedcountries": []}}
    far_tc = {
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [140.0, 20.0]},
        "properties": {"eventtype": "TC", "eventid": 1001301, "eventname": "FAR-26", "alertlevel": "Green",
                       "iscurrent": "true", "affectedcountries": [{"iso3": "JPN"}]}}
    drought = {  # copied from GDACS's list of 29/12/2026
        "type": "Feature", "bbox": [107.999, 13.746, 107.999, 13.746],
        "geometry": {"type": "Point", "coordinates": [107.999, 13.746]},
        "properties": {"eventtype": "DR", "eventid": 1018545, "episodeid": 25, "eventname": "South-East Asia-2026",
                       "name": "Drought in Brunei, Indonesia, Cambodia, Laos, Malaysia, Papua New Guinea, Philippines, Vietnam",
                       "alertlevel": "Orange", "alertscore": 2, "iscurrent": "false",
                       "country": "Brunei, Indonesia, Cambodia, Laos, Malaysia, Papua New Guinea, Philippines, Vietnam",
                       "fromdate": "2026-03-21T00:00:00", "todate": "2026-12-27T00:00:00",
                       "affectedcountries": [{"iso2": "KH", "iso3": "KHM", "countryname": "Cambodia"},
                                             {"iso2": "VN", "iso3": "VNM", "countryname": "Vietnam"}],
                       "severitydata": {"severity": 860054.0,
                                        "severitytext": "Medium impact for agricultural drought in 860054 km2",
                                        "severityunit": "km2"}}}
    return {"type": "FeatureCollection", "bbox": None, "features": [tc, old_tc, far_tc, drought]}


def usgs_answer():
    def q(qid, mag, lon, lat, depth, hours_ago, place):
        t = (NOW - timedelta(hours=hours_ago)).astimezone(timezone.utc)
        return {"type": "Feature", "id": qid,
                "properties": {"mag": mag, "place": place, "time": int(t.timestamp() * 1000),
                               "url": f"https://earthquake.usgs.gov/earthquakes/eventpage/{qid}"},
                "geometry": {"type": "Point", "coordinates": [lon, lat, depth]}}
    return {"type": "FeatureCollection", "features": [
        q("us7000kt01", 4.7, 108.05, 14.85, 10.0, 3, "28 km NNW of Kon Tum, Vietnam"),   # near Quảng Ngãi
        q("us7000kt02", 3.2, 104.0, 22.0, 15.0, 20, "Lào Cai area"),
        q("us7000kt03", 3.5, 101.0, 7.0, 10.0, 5, "Gulf of Thailand"),                    # far from every city
        q("us7000kt04", 5.0, 108.0, 14.8, 10.0, 60, "too old"),
    ]}
