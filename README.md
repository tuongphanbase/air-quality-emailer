# Air Quality (Hà Nội, TP.HCM) -> Email on bad mornings

Every morning at about 6:15 (Vietnam time) this reads the air quality index
for Hà Nội and Ho Chi Minh City. If either city's AQI, now or in today's
forecast (6h to 21h), is at or above **101** ("Kém", unhealthy for sensitive
groups), it emails the readings with a short suggestion per city: who should
wear a mask, whether to close the windows, skip outdoor exercise, and so on.
On a clean morning nothing is sent.

Below the readings is a chart of each city's highest AQI per day over the last
90 days. The bot asks Open-Meteo for the past days on every run (it keeps about
three months), so the chart is full from the first email. It is an inline PNG
from `botchart.py` (shared with the other bots, original in
`emailer-dashboard`), since Gmail removes SVG.

Runs on GitHub Actions, like the other `*-emailer` repos. Status page:
https://tuongphanbase.github.io/air-quality-emailer/

## Data

- **Default: [Open-Meteo air-quality API](https://open-meteo.com/en/docs/air-quality-api)**,
  no key needed. One request covers both cities. Its `us_aqi` is the US EPA
  index, the highest of PM2.5, PM10, NO2, O3, SO2 and CO. The numbers come
  from the CAMS global model (Copernicus) at ~45 km resolution, so they
  describe the city as a whole and can differ from a single station's
  reading. Attribution: CAMS ENSEMBLE / Open-Meteo.
- **Optional: [WAQI](https://aqicn.org/data-platform/token/)**, real
  monitoring stations (e.g. the US Embassy station in Hà Nội). Free, but
  needs a token: add it as the `WAQI_TOKEN` secret and the bot reads the
  station nearest each city centre first. A city whose station fails falls
  back to Open-Meteo.

## Levels (US AQI, with Vietnam's VN_AQI names)

| AQI | Level | Suggestion in the email |
|---|---|---|
| 0-50 | Tốt | none |
| 51-100 | Trung bình | very sensitive people limit long outdoor exercise |
| 101-150 | Kém | children, older people, pregnant women, heart or lung patients wear a mask outside |
| 151-200 | Xấu | everyone wears an N95/KN95 mask outside, close windows, skip outdoor exercise |
| 201-300 | Rất xấu | stay in if possible, air purifier on |
| 301+ | Nguy hại | stay indoors, windows shut |

## Setup

Secrets (Settings -> Secrets and variables -> Actions -> New repository secret):

- `GMAIL_ADDRESS`: the Gmail account that sends
- `GMAIL_APP_PASSWORD`: a Gmail App Password (https://myaccount.google.com/apppasswords)
- `AIR_QUALITY_RECIPIENT`: where the alert goes
- `WAQI_TOKEN`: optional, see above

Until the three Gmail secrets are set, each run still reads the AQI and
updates the status page, and only skips sending (with a warning).

Status page: Settings -> Pages -> Source: **GitHub Actions**.

Optional repository variables (Settings -> Secrets and variables ->
Actions -> Variables):

- `AQI_THRESHOLD`: email when AQI >= this (default `101`; `151` = only "Xấu" and worse)
- `ALWAYS_SEND`: `true` to get the email every morning, good air or not
- `DAY_START_HOUR` / `DAY_END_HOUR`: hours of today's forecast that count (default 6 and 21)

## Files written by each run

- `docs/latest.json`: this morning's readings, read by the status page and by
  emailer-dashboard's warning check (`status` is `ok` or `source failed`)
- `aqi_history.csv`: the highest AQI of each day (6h to 21h) per city, also on
  mornings without an email. Always from Open-Meteo, even with a WAQI token, so
  the days can be compared. Read by emailer-dashboard's morning summary and
  by the status page's "Những ngày qua" charts (the Pages workflow copies it
  into `docs/` on every deploy, the last 90 days as in the email)
- `latest.json`: the last email sent (subject, text, time), for the
  dashboard's "last email" line

## Running locally

```
pip install -r requirements.txt
python air_quality_emailer.py preview      # sample email, no network
python air_quality_emailer.py generate     # real readings
export GMAIL_ADDRESS=... GMAIL_APP_PASSWORD=... AIR_QUALITY_RECIPIENT=...
python air_quality_emailer.py send
python -m unittest discover tests
```
