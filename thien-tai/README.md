# Cảnh báo thiên tai (Việt Nam)

> For now this bot lives in the `thien-tai/` folder of air-quality-emailer,
> with its own workflows (`.github/workflows/thien-tai.yml` and
> `thien-tai-tests.yml`, which run inside this folder). Its page is published
> with the air-quality page, at `/air-quality-emailer/thien-tai/`. When it gets
> its own repo (thien-tai-emailer), move the folder's contents to the root,
> move the two workflows and drop their `working-directory`, change `PAGE_URL`
> in `thien_tai.py` and the digest path in emailer-dashboard's config.json.

Every three hours (from 5:23 Vietnam time) this reads free forecast and alert
sources for Việt Nam and

- saves the **"Thiên tai" section of the morning summary** (`docs/digest.json`),
  which emailer-dashboard's Daily Summary puts in its one email at 7:00;
- sends **its own email only for an urgent alert** that has not been emailed in
  the last 5 days (a storm near the coast, a big river flood, very heavy rain,
  strong gusts, a strong earthquake nearby);
- updates the **status page** with a map, river charts and a 3-day table:
  https://tuongphanbase.github.io/air-quality-emailer/thien-tai/

> Đây là cảnh báo tham khảo từ mô hình và nguồn quốc tế, không thay tin chính
> thức. Hãy theo dõi tin của Trung tâm Dự báo khí tượng thủy văn quốc gia
> (https://nchmf.gov.vn/) và chính quyền địa phương.

The email and the page say this too.

## What it watches

| Kind | Source | Levels |
|---|---|---|
| Lũ sông (19 rivers, `places.json`) | [Open-Meteo Flood API](https://open-meteo.com/en/docs/flood-api) (GloFAS v4, Copernicus): 30 past days and a 7-day forecast, read once a day | Forecast peak over the model's own 2-year flood = **Lũ** (warning), 5-year = **Lũ lớn**, 20-year = **Lũ đặc biệt lớn** (urgent from `RIVER_URGENT_RP`, default 5 years) |
| Mưa lớn, nắng nóng, rét, gió giật (30 cities) | [Open-Meteo forecast](https://open-meteo.com/en/docs), 3 days | Mưa to ≥ 50 mm/day, mưa rất to ≥ 100 mm (urgent from `RAIN_URGENT_MM`, 150); nắng nóng ≥ 35°C, gay gắt ≥ 37, đặc biệt gay gắt ≥ 39; rét đậm when the day's mean ≤ 15°C, rét hại ≤ 13 (not for Đà Lạt); gió giật cấp 8 ≥ 62 km/h, cấp 10 ≥ 89 (urgent) |
| Bão, áp thấp nhiệt đới | [GDACS](https://www.gdacs.org/) event list (UN / European Commission) | Any current storm over Biển Đông (lat 0-25, lon 100-125) or listing Việt Nam; urgent when within `STORM_URGENT_KM` (600 km) of a watched city, or Orange/Red for Việt Nam |
| Lũ lụt, hạn hán | GDACS | Floods listing Việt Nam (urgent at Orange/Red); current droughts as a note |
| Động đất | [USGS](https://earthquake.usgs.gov/fdsnws/event/1/) | M ≥ 3 in the last 48 h within 300 km of a watched city (800 km from M 5.5); urgent for M ≥ 4.5 within 150 km or M ≥ 6 within 500 km |

The rain, heat and cold names follow the Vietnamese forecast centre's usage
(mưa to 50-100 mm, rét đậm / rét hại by the daily mean temperature, nắng nóng
from 35°C). Cold and heat go in the morning summary only; add `cold,heat` to
`URGENT_KINDS` to get them by email too.

### River flood levels

Official flood alerts in Việt Nam (báo động I, II, III) are water levels at
gauging stations, which no free API publishes. So the bot compares the model's
forecast discharge with the model's own history: on its first run it reads ten
years (2015-2024) of GloFAS daily discharge for each point (one request per
river), fits a Gumbel distribution to the yearly peaks and keeps the 2-, 5- and
20-year floods in `river_thresholds.json`. Comparing the model with itself
avoids most of its bias, but these are **not** the official levels.

Open-Meteo returns the biggest river within about 5 km of a point. If a
point's median flow is far under the river's usual flow (`typical` in
`places.json`), the bot tries 0.1° north and east and keeps the best, and marks
the point `"checked": false` when none looks right. To move a point, edit
`places.json`, delete the river's entry in `river_thresholds.json` (or run
`python thien_tai.py thresholds` for all of them), and the next run recomputes.

Sông Đà at Hòa Bình and Sông Đồng Nai at Biên Hòa are below big dams, so their
flow is what the reservoirs release; the page and the email say so.

### Calls to outside servers

Per run: one weather request (all cities at once), one GDACS, one USGS. The
flood request runs once a day (cached in `state/flood.json`). The first run also
makes the 19 history requests above. GDACS has no Việt Nam-only filter, so the
bot reads its latest-events list and filters it.

nchmf.gov.vn is not read: there is no documented feed, and the bot does not try
to get around sites that block bots. The email links it as the official source.

## Setup

Secrets (Settings -> Secrets and variables -> Actions -> New repository secret):

- `GMAIL_ADDRESS`: the Gmail account that sends
- `GMAIL_APP_PASSWORD`: a Gmail App Password (https://myaccount.google.com/apppasswords)
- `THIEN_TAI_RECIPIENT`: where urgent alerts go. While the bot lives in
  air-quality-emailer, the workflow falls back to that repo's
  `AIR_QUALITY_RECIPIENT` when this one is not set.

Without them, every run still saves the morning summary section and the status
page, and only skips the urgent email (with a warning).

Status page: Settings -> Pages -> Source: **GitHub Actions** (already on for air-quality-emailer; its Deploy Pages workflow copies `thien-tai/docs` into the site).

Optional repository variables (Settings -> Secrets and variables -> Actions -> Variables):

- `URGENT_KINDS`: which kinds get their own email, default `storm,flood,river,rain,wind,quake`
- `RAIN_URGENT_MM`: default `150`
- `RIVER_URGENT_RP`: `2`, `5` (default) or `20`
- `STORM_URGENT_KM`: default `600`

## Files written by each run

- `docs/digest.json`: the morning summary section (`botkit.save_digest`)
- `docs/latest.json`: everything the status page shows (`status` is `ok` or `source failed`)
- `state/flood.json`: today's river series, so the flood API is read once a day
- `state/alerted.json`: which urgent alerts were emailed, and when
- `river_thresholds.json`: the rivers' flood levels (written once)
- `latest.json`: the last urgent email (subject, text, time), for the dashboard's "last email" line

`botkit.py` is shared with the other bots; the original is in
emailer-dashboard (`python tools/sync_botkit.py ..`, which lists `air-quality-emailer/thien-tai`).
Don't edit this copy by hand: `tests/test_botkit.py` fails when it differs.

## Running locally

```
pip install -r requirements.txt
python thien_tai.py preview        # sample urgent email, no network
python tools/sample_page.py        # the status page with made-up data, in preview/
python thien_tai.py generate       # real data
python -m unittest discover tests
node --test tests/page.test.cjs
```

Data: Open-Meteo (CC BY 4.0), GloFAS / Copernicus Emergency Management Service,
GDACS, USGS (public domain). Map tiles © OpenStreetMap contributors.
