"""Run: python -m unittest discover tests  (no network)."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

import sample
import thien_tai as bot

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def evaluate(**kw):
    args = dict(flood=sample.flood_answer(), weather=sample.weather_answer(),
                gdacs=sample.gdacs_answer(), quakes=sample.usgs_answer())
    args.update(kw)
    flood = [loc["daily"] for loc in args["flood"]] if args["flood"] is not None else None
    weather = [loc["daily"] for loc in args["weather"]] if args["weather"] is not None else None
    return bot.evaluate(sample.NOW, sample.thresholds(), flood, weather, args["gdacs"], args["quakes"])


def by_key(findings):
    return {f["key"]: f for f in findings}


class Places(unittest.TestCase):
    def test_ids_are_unique_and_points_are_in_vietnam(self):
        for items in (bot.RIVERS, bot.CITIES):
            ids = [p["id"] for p in items]
            self.assertEqual(len(ids), len(set(ids)))
            for p in items:
                self.assertTrue(8 <= p["lat"] <= 23.5 and 102 <= p["lon"] <= 110, p)
        for r in bot.RIVERS:
            self.assertGreater(r["typical"], 0)


class FloodLevels(unittest.TestCase):
    def test_gumbel_levels_grow_with_the_return_period(self):
        levels = bot.gumbel_levels([1000, 1500, 1200, 2000, 1800, 1300, 2500, 1700, 1600, 1400])
        self.assertLess(levels[2], levels[5])
        self.assertLess(levels[5], levels[20])
        # The 2-year flood is a little under the mean of the yearly peaks (1600).
        self.assertTrue(1450 < levels[2] < 1600, levels)

    def test_too_few_years_gives_nothing(self):
        self.assertEqual(bot.gumbel_levels([1, 2, 3]), {})

    def test_thresholds_from_a_history(self):
        times, q = [], []
        for year in range(2015, 2025):
            for d in sample.days(f"{year}-01-01", 365):
                times.append(d)
                q.append(3000 + (year - 2015) * 100 if d.endswith("-08-15") else 500)
        t = bot.thresholds_from_history({"time": times, "river_discharge": q})
        self.assertEqual(t["years"], 10)
        self.assertEqual(t["median"], 500)
        self.assertEqual(t["annual_max"]["2015"], 3000)
        self.assertTrue(t["q2"] < t["q5"] < t["q20"])

    def test_build_moves_the_point_when_it_misses_the_big_river(self):
        river = {"id": "x", "lat": 20.0, "lon": 105.0, "typical": 1000}
        calls = []

        def fetch(lat, lon):
            calls.append((lat, lon))
            flow = 50 if (lat, lon) == (20.0, 105.0) else 900   # a side stream at the first point
            times = [f"{y}-06-01" for y in range(2015, 2025)]
            return {"time": times, "river_discharge": [flow + y for y in range(10)]}

        out = bot.build_thresholds([river], {}, fetch=fetch, pause=0)
        self.assertEqual(len(calls), 2)
        self.assertEqual((out["x"]["lat"], out["x"]["lon"]), (20.1, 105.0))
        self.assertTrue(out["x"]["checked"])

    def test_build_stops_at_a_refused_request_and_keeps_what_it_has(self):
        rivers = [{"id": "a", "lat": 1, "lon": 1, "typical": 1}, {"id": "b", "lat": 2, "lon": 2, "typical": 1}]

        def fetch(lat, lon):
            raise RuntimeError("HTTP 429")

        out = bot.build_thresholds(rivers, {"a": {"q2": 1}}, fetch=fetch, pause=0)
        self.assertEqual(out, {"a": {"q2": 1}})


class Rivers(unittest.TestCase):
    def setUp(self):
        self.result = evaluate()
        self.rivers = {r["id"]: r for r in self.result["rivers"]}

    def test_levels(self):
        thu_bon = self.rivers["thu-bon-cau-lau"]
        self.assertEqual((thu_bon["level"], thu_bon["rp"], thu_bon["severity"]), ("Lũ lớn", 5, 3))
        self.assertEqual(thu_bon["peak_date"], (sample.NOW.date() + timedelta(days=2)).isoformat())
        self.assertEqual((self.rivers["huong-hue"]["level"], self.rivers["huong-hue"]["severity"]), ("Lũ", 2))
        self.assertIsNone(self.rivers["hong-ha-noi"]["level"])
        self.assertEqual(self.rivers["hong-ha-noi"]["now"], 2600)

    def test_finding_text(self):
        f = by_key(self.result["findings"])["river:thu-bon-cau-lau:5"]
        self.assertEqual(f["title"], "Lũ lớn trên Sông Thu Bồn tại Câu Lâu (Quảng Nam)")
        self.assertIn("ngày 26/08", f["detail"])
        self.assertIn("1.800 m³/s", f["detail"])   # Q5 = 3 x 600, Vietnamese thousands dot

    def test_urgent_level_follows_the_setting(self):
        with mock.patch.object(bot, "RIVER_URGENT_RP", 2):
            rivers = {r["id"]: r for r in evaluate()["rivers"]}
        self.assertEqual(rivers["huong-hue"]["severity"], 3)
        with mock.patch.object(bot, "RIVER_URGENT_RP", 20):
            rivers = {r["id"]: r for r in evaluate()["rivers"]}
        self.assertEqual(rivers["thu-bon-cau-lau"]["severity"], 2)

    def test_no_thresholds_means_no_level_but_a_series(self):
        result = bot.evaluate(sample.NOW, {}, [l["daily"] for l in sample.flood_answer()], None, None, None)
        self.assertTrue(all(r["level"] is None and r["q"] for r in result["rivers"]))
        self.assertEqual(result["findings"], [])


class Weather(unittest.TestCase):
    def setUp(self):
        self.findings = by_key(evaluate()["findings"])
        self.tomorrow = (sample.NOW.date() + timedelta(days=1)).isoformat()

    def test_rain(self):
        hue = self.findings[f"rain:hue:{self.tomorrow}:2"]
        self.assertEqual(hue["title"], "Mưa rất to ở Huế ngày mai")
        self.assertIn(f"rain:da-nang:{self.tomorrow}:3", self.findings)   # 165 mm >= RAIN_URGENT_MM
        self.assertIn(f"rain:hue:{(sample.NOW.date() + timedelta(days=2)).isoformat()}:2", self.findings)  # 60 mm, mưa to

    def test_cold_heat_wind(self):
        self.assertEqual(self.findings[f"cold:lao-cai:{sample.TODAY}:2"]["title"], "Rét đậm ở Lào Cai hôm nay")
        self.assertEqual(self.findings[f"cold:lao-cai:{self.tomorrow}:3"]["name"], "Rét hại")
        self.assertFalse(any(k.startswith("cold:da-lat") for k in self.findings))   # highland
        self.assertEqual(self.findings[f"heat:tp-hcm:{sample.TODAY}:2"]["name"], "Nắng nóng gay gắt")
        self.assertEqual(self.findings[f"heat:tp-hcm:{self.tomorrow}:1"]["name"], "Nắng nóng")
        self.assertEqual(self.findings[f"wind:vung-tau:{self.tomorrow}:3"]["name"], "Gió giật cấp 10 trở lên")

    def test_grouped_lines(self):
        lines = bot.grouped_weather_lines(list(self.findings.values()), sample.TODAY)
        self.assertIn("Mưa rất to ngày mai: Đà Nẵng 165 mm, Huế 130 mm", lines)
        self.assertIn("Rét hại ngày mai: Lào Cai 12,6°C", lines)


class StormsAndQuakes(unittest.TestCase):
    def setUp(self):
        self.result = evaluate()
        self.findings = by_key(self.result["findings"])

    def test_storm_near_the_coast_is_urgent(self):
        f = self.findings["storm:1001300:3"]
        self.assertIn("KAJIKI-26", f["title"])
        self.assertIn("Cách Đà Nẵng khoảng 284 km", f["detail"])
        self.assertEqual([s["name"] for s in self.result["storms"]], ["KAJIKI-26"])  # old and far storms left out

    def test_gdacs_text_in_vietnamese(self):
        self.assertEqual(bot.storm_text("Maximum wind speed of 148 km/h"), "Gió mạnh nhất 148 km/h")
        self.assertEqual(bot.storm_text("Medium impact for agricultural drought in 860054 km2"),
                         "Hạn nông nghiệp mức trung bình trên 860.054 km²")
        self.assertEqual(bot.storm_text("Something new"), "Something new")

    def test_quake_magnitude_has_a_decimal_comma(self):
        self.assertTrue(self.findings["quake:us7000kt01"]["title"].startswith("Động đất 4,7 độ richter"))

    def test_old_drought_is_left_out(self):
        self.assertFalse(any(k.startswith("drought:") for k in self.findings))

    def test_quakes(self):
        self.assertEqual(self.findings["quake:us7000kt01"]["severity"], 3)
        self.assertEqual(self.findings["quake:us7000kt02"]["severity"], 1)
        self.assertNotIn("quake:us7000kt03", self.findings)   # far from Việt Nam
        self.assertNotIn("quake:us7000kt04", self.findings)   # older than 48 hours

    def test_order_puts_the_most_urgent_first(self):
        kinds = [(f["severity"], f["kind"]) for f in self.result["findings"][:3]]
        self.assertEqual(kinds, [(3, "storm"), (3, "river"), (3, "rain")])


class Digest(unittest.TestCase):
    def test_section(self):
        result = evaluate()
        sources = {name: {"ok": True} for name in bot.SOURCE_NAMES}
        section = bot.digest_section(result["findings"], result["rivers"], sample.TODAY, sources)
        lines = section["blocks"][0]["lines"]
        self.assertTrue(all(line.startswith("- ") for line in lines))
        self.assertTrue(lines[0].startswith("- Bão/áp thấp nhiệt đới KAJIKI-26"))
        table = section["blocks"][1]
        self.assertEqual(table["type"], "table")
        self.assertEqual([r[0] for r in table["rows"]], ["Sông Hương tại Huế", "Sông Thu Bồn tại Câu Lâu (Quảng Nam)"])
        self.assertEqual(section["link"][1], bot.PAGE_URL)
        self.assertIn("không thay tin chính thức", section["note"])

    def test_quiet_day_and_failed_source(self):
        sources = {"flood": {"ok": True}, "weather": {"ok": False}, "gdacs": {"ok": True}, "usgs": {"ok": True}}
        result = bot.evaluate(sample.NOW, sample.thresholds(), [l["daily"] for l in sample.flood_answer((), ())], None,
                              {"features": []}, {"features": []})
        section = bot.digest_section(result["findings"], result["rivers"], sample.TODAY, sources)
        texts = [line for b in section["blocks"] for line in b["lines"]]
        self.assertEqual(texts[0], "Không có cảnh báo nào cho 3 ngày tới.")
        self.assertIn("19 sông lớn đều dưới mức lũ trong 7 ngày tới.", texts)
        self.assertIn("Lượt này không đọc được: dự báo thời tiết (Open-Meteo).", texts)

    def test_blocks_are_ones_the_morning_email_draws(self):
        result = evaluate()
        section = bot.digest_section(result["findings"], result["rivers"], sample.TODAY,
                                     {n: {"ok": True} for n in bot.SOURCE_NAMES})
        for b in section["blocks"]:
            self.assertIn(b["type"], ("lines", "table"))
            if b["type"] == "table":
                self.assertTrue(all(c["kind"] in ("text", "num", "change", "link") for c in b["columns"]))
                self.assertTrue(all(len(r) == len(b["columns"]) for r in b["rows"]))


class UrgentEmail(unittest.TestCase):
    def test_new_urgent_skips_other_kinds_and_recent_ones(self):
        findings = evaluate()["findings"]
        urgent = bot.new_urgent(findings, {}, sample.NOW)
        kinds = {f["kind"] for f in urgent}
        self.assertEqual(kinds, {"storm", "river", "rain", "wind", "quake"})   # rét hại is not emailed by default
        alerted = bot.remember_alerts([f["key"] for f in urgent], {}, sample.NOW)
        self.assertEqual(bot.new_urgent(findings, alerted, sample.NOW + timedelta(days=1)), [])
        self.assertEqual(len(bot.new_urgent(findings, alerted, sample.NOW + timedelta(days=6))), len(urgent))
        with mock.patch.object(bot, "URGENT_KINDS", {"cold"}):
            self.assertEqual({f["kind"] for f in bot.new_urgent(findings, {}, sample.NOW)}, {"cold"})

    def test_old_alerts_are_forgotten(self):
        old = (sample.NOW - timedelta(days=20)).isoformat()
        kept = bot.remember_alerts(["new"], {"old": old, "bad": "x"}, sample.NOW)
        self.assertEqual(list(kept), ["new"])

    def test_email_text(self):
        findings = evaluate()["findings"]
        urgent = bot.new_urgent(findings, {}, sample.NOW)
        subject = bot.build_subject(urgent, sample.NOW)
        self.assertTrue(subject.startswith("Cảnh báo thiên tai: Bão/áp thấp nhiệt đới KAJIKI-26; Lũ lớn"))
        self.assertTrue(subject.endswith("- 24/08/2026"))
        html = bot.build_html(urgent, [], "08:23 24/08/2026")
        text = bot.build_plain_text(urgent, [], "08:23 24/08/2026")
        for body in (html, text):
            self.assertIn("không thay tin chính thức", body)
            self.assertIn(bot.PAGE_URL, body)
            self.assertIn("nchmf.gov.vn", body)


class Generate(unittest.TestCase):
    """The whole generate step with the network replaced by the samples."""

    def setUp(self):
        self.old = os.getcwd()
        self.tmp = tempfile.mkdtemp()
        os.chdir(self.tmp)
        bot.save_thresholds(sample.thresholds())

    def tearDown(self):
        os.chdir(self.old)
        shutil.rmtree(self.tmp)

    def run_generate(self, **fail):
        def flood(thresholds, rivers=None):
            if fail.get("flood"):
                raise RuntimeError("down")
            return [l["daily"] for l in sample.flood_answer()]

        def weather(cities=None):
            if fail.get("weather"):
                raise RuntimeError("down")
            return [l["daily"] for l in sample.weather_answer()]

        def gdacs():
            if fail.get("gdacs"):
                raise RuntimeError("down")
            return sample.gdacs_answer()

        def quakes(now):
            if fail.get("usgs"):
                raise RuntimeError("down")
            return sample.usgs_answer()

        with mock.patch.object(bot, "fetch_flood", flood), mock.patch.object(bot, "fetch_weather", weather), \
                mock.patch.object(bot, "fetch_gdacs", gdacs), mock.patch.object(bot, "fetch_quakes", quakes), \
                mock.patch.object(bot, "resolve_now", lambda: sample.NOW), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            bot.cmd_generate()

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def test_files(self):
        self.run_generate()
        status = self.read("docs/latest.json")
        self.assertEqual(status["status"], "ok")
        self.assertTrue(status["email_due"])
        self.assertEqual(len(status["rivers"]), len(bot.RIVERS))
        self.assertEqual(len(status["cities"]), len(bot.CITIES))
        self.assertIn("blocks", self.read("docs/digest.json"))
        meta = self.read("email/meta.json")
        self.assertTrue(meta["send"])
        self.assertIn("storm:1001300:3", meta["keys"])
        with open("email/subject.txt", encoding="utf-8") as f:
            self.assertIn("KAJIKI-26", f.read())
        self.assertEqual(self.read("state/flood.json")["date"], sample.TODAY)

    def test_flood_is_read_once_a_day(self):
        self.run_generate()
        self.run_generate(flood=True)   # would fail, but today's copy is used
        status = self.read("docs/latest.json")
        self.assertTrue(status["sources"]["flood"].get("cached"))
        self.assertTrue(status["rivers"])

    def test_everything_failing(self):
        self.run_generate(flood=True, weather=True, gdacs=True, usgs=True)
        status = self.read("docs/latest.json")
        self.assertEqual(status["status"], "source failed")
        self.assertFalse(self.read("email/meta.json")["send"])
        self.assertFalse(os.path.exists("docs/digest.json"))   # yesterday's section is not overwritten by nothing

    def test_alerts_already_sent_are_not_sent_again(self):
        self.run_generate()
        keys = self.read("email/meta.json")["keys"]
        bot.botkit.save_json(bot.ALERTED_FILE, bot.remember_alerts(keys, {}, sample.NOW))
        self.run_generate()
        self.assertFalse(self.read("email/meta.json")["send"])


class Workflow(unittest.TestCase):
    def read(self, *parts):
        # The bot sits in the thien-tai/ folder of air-quality-emailer for now,
        # so its workflows are in that repo's .github/ one level up.
        for base in (ROOT, os.path.dirname(ROOT)):
            path = os.path.join(base, *parts)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    return f.read()
        raise FileNotFoundError(os.path.join(*parts))

    def test_runs_every_three_hours_from_five_in_the_morning(self):
        wf = self.read(".github", "workflows", "thien-tai.yml")
        self.assertIn('cron: "23 22,1,4,7,10,13,16,19 * * *"', wf)   # 22:23 UTC = 5:23 in Việt Nam
        self.assertIn("python thien_tai.py generate", wf)
        self.assertIn("THIEN_TAI_RECIPIENT", wf)
        for path in ("docs/latest.json", "docs/digest.json", "state/alerted.json", "state/flood.json",
                     "river_thresholds.json", "latest.json"):
            self.assertIn(path, wf)

    def test_page_reads_the_status_file(self):
        self.assertIn("fetch('latest.json'", self.read("docs", "app.js"))
        self.assertIn('id="map"', self.read("docs", "index.html"))


if __name__ == "__main__":
    unittest.main()
