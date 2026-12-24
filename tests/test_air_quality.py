"""Run: python -m unittest discover tests

Offline checks of parsing, the send decision and the email, using saved
answers from Open-Meteo and WAQI in tests/fixtures/.
"""
import json
from email.header import decode_header, make_header
import os
import smtplib
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, ROOT)

import air_quality_emailer as bot  # noqa: E402

TODAY = "2026-12-21"


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return json.load(f)


class Levels(unittest.TestCase):
    def test_breakpoints(self):
        cases = {0: "Tốt", 50: "Tốt", 51: "Trung bình", 100: "Trung bình", 101: "Kém",
                 150: "Kém", 151: "Xấu", 200: "Xấu", 201: "Rất xấu", 300: "Rất xấu",
                 301: "Nguy hại", 650: "Nguy hại"}
        for aqi, name in cases.items():
            self.assertEqual(bot.level_for(aqi)["name"], name, aqi)

    def test_every_bad_level_mentions_a_mask_or_staying_in(self):
        for aqi in (120, 170, 250, 400):
            advice = " ".join(bot.level_for(aqi)["advice"]).lower()
            self.assertTrue("khẩu trang" in advice or "trong nhà" in advice, aqi)


class OpenMeteo(unittest.TestCase):
    def setUp(self):
        self.hanoi, self.hcm = fixture("open_meteo_2026-12-21.json")

    def test_current_reading(self):
        r = bot.parse_open_meteo(self.hanoi, TODAY, 6, 21)
        self.assertEqual(r["aqi"], 165)
        self.assertAlmostEqual(r["pm25"], 88.4)
        self.assertEqual(r["source"], "Open-Meteo (CAMS)")

    def test_peak_is_today_daytime_from_now_on(self):
        # Hà Nội: 200 at 23:00 is outside 6-21h; the peak inside is 182 at 08:00.
        r = bot.parse_open_meteo(self.hanoi, TODAY, 6, 21)
        self.assertEqual((r["peak"], r["peak_time"]), (182, "2026-12-21T08:00"))
        # TP.HCM: 104 at 18:00, a missing hour (None) is skipped.
        r = bot.parse_open_meteo(self.hcm, TODAY, 6, 21)
        self.assertEqual((r["peak"], r["peak_time"]), (104, "2026-12-21T18:00"))

    def test_hours_before_now_are_ignored(self):
        loc = dict(self.hcm, current=dict(self.hcm["current"], time="2026-12-21T19:30"))
        r = bot.parse_open_meteo(loc, TODAY, 6, 21)
        self.assertEqual(r["peak"], 99)  # 19:00 onward: 99, 95, 90

    def test_other_days_are_ignored(self):
        r = bot.parse_open_meteo(self.hanoi, "2026-12-22", 6, 21)
        self.assertIsNone(r["peak"])

    def test_missing_current_is_an_error(self):
        with self.assertRaises(ValueError):
            bot.parse_open_meteo({"current": {"us_aqi": None}}, TODAY)

    def test_fetch_sends_one_request_for_both_cities(self):
        with mock.patch.object(bot, "http_get_json", return_value=[self.hanoi, self.hcm]) as get:
            out = bot.fetch_open_meteo(bot.CITIES, TODAY)
        self.assertEqual(get.call_count, 1)
        params = get.call_args[0][1]
        self.assertEqual(params["timezone"], "Asia/Ho_Chi_Minh")
        self.assertIn("us_aqi", params["current"])
        self.assertEqual(out["hanoi"]["aqi"], 165)
        self.assertEqual(out["hcm"]["aqi"], 62)

    def test_single_city_answer_is_an_object(self):
        with mock.patch.object(bot, "http_get_json", return_value=self.hcm):
            out = bot.fetch_open_meteo([bot.CITIES[1]], TODAY)
        self.assertEqual(out["hcm"]["aqi"], 62)


class Waqi(unittest.TestCase):
    def test_reading_and_peak(self):
        r = bot.parse_waqi(fixture("waqi_hanoi_2026-12-21.json"), TODAY)
        self.assertEqual(r["aqi"], 158)
        self.assertEqual(r["peak"], 178)
        self.assertEqual(r["station"], "Hanoi US Embassy, Vietnam")

    def test_errors(self):
        with self.assertRaises(ValueError):
            bot.parse_waqi({"status": "error", "data": "Invalid key"}, TODAY)
        with self.assertRaises(ValueError):
            bot.parse_waqi({"status": "ok", "data": {"aqi": "-"}}, TODAY)

    def test_falls_back_to_open_meteo_per_city(self):
        hanoi, hcm = fixture("open_meteo_2026-12-21.json")
        waqi = fixture("waqi_hanoi_2026-12-21.json")

        def fake_get(url, params=None, **kw):
            if "waqi" in url:
                if "105.8542" in url:
                    return waqi
                raise bot.requests.ConnectionError("down")
            self.assertEqual(params["latitude"], "10.7769")  # only TP.HCM is left
            return hcm

        with mock.patch.object(bot, "WAQI_TOKEN", "t"), mock.patch.object(bot, "http_get_json", side_effect=fake_get):
            results = bot.fetch_readings(TODAY)
        self.assertEqual(results[0][1]["source"], "WAQI")
        self.assertEqual(results[1][1]["source"], "Open-Meteo (CAMS)")

    def test_everything_down(self):
        with mock.patch.object(bot, "WAQI_TOKEN", ""), \
                mock.patch.object(bot, "http_get_json", side_effect=bot.requests.ConnectionError("down")):
            results = bot.fetch_readings(TODAY)
        self.assertTrue(all(r is None and "Open-Meteo" in err for _, r, err in results))


def reading(aqi, peak=None):
    return {"aqi": aqi, "pm25": 10.0, "pm10": 20.0, "time": "2026-12-21T06:15", "peak": peak,
            "peak_time": "2026-12-21T08:00" if peak else None, "source": "Open-Meteo (CAMS)", "station": None}


class Decision(unittest.TestCase):
    def test_threshold_uses_current_or_peak(self):
        self.assertFalse(bot.is_bad(reading(100), 101))
        self.assertTrue(bot.is_bad(reading(101), 101))
        self.assertTrue(bot.is_bad(reading(80, peak=120), 101))
        self.assertFalse(bot.is_bad(None, 101))

    def run_generate(self, results, always=False):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.object(bot, "fetch_readings", return_value=results), \
                        mock.patch.object(bot, "fetch_daily_peaks", return_value={}), \
                        mock.patch.object(bot, "ALWAYS_SEND", always), \
                        mock.patch.object(bot, "AQI_THRESHOLD", 101):
                    bot.cmd_generate()
                with open("email/meta.json") as f:
                    meta = json.load(f)
                with open("docs/latest.json", encoding="utf-8") as f:
                    status = json.load(f)
                subject = open("email/subject.txt", encoding="utf-8").read() if meta["send"] else None
                return meta, status, subject
            finally:
                os.chdir(cwd)

    def test_clean_morning_sends_nothing(self):
        meta, status, _ = self.run_generate([(bot.CITIES[0], reading(70, 90), None),
                                             (bot.CITIES[1], reading(40, 55), None)])
        self.assertFalse(meta["send"])
        self.assertEqual(status["status"], "ok")
        self.assertFalse(status["email_due"])

    def test_bad_morning_sends(self):
        meta, status, subject = self.run_generate([(bot.CITIES[0], reading(165, 182), None),
                                                   (bot.CITIES[1], reading(62, 90), None)])
        self.assertTrue(meta["send"])
        self.assertTrue(status["cities"][0]["bad"])
        self.assertIn("Hà Nội AQI 182 (Xấu)", subject)
        self.assertNotIn("TP.HCM", subject)

    def test_always_send(self):
        meta, _, subject = self.run_generate([(bot.CITIES[0], reading(40), None),
                                              (bot.CITIES[1], reading(45), None)], always=True)
        self.assertTrue(meta["send"])
        self.assertTrue(subject.startswith("AQI hôm nay"))

    def test_source_failure_is_reported_not_sent(self):
        meta, status, _ = self.run_generate([(c, None, "Open-Meteo: down") for c in bot.CITIES])
        self.assertFalse(meta["send"])
        self.assertEqual(status["status"], "source failed")

    def test_the_day_is_done_only_when_the_air_was_read(self):
        with mock.patch.object(bot.botkit, "mark_daily_done") as done:
            self.run_generate([(bot.CITIES[0], reading(70, 90), None), (bot.CITIES[1], reading(40, 55), None)])
        self.assertTrue(done.called)  # clean air: today's check is done
        with mock.patch.object(bot.botkit, "mark_daily_done") as done:
            self.run_generate([(c, None, "Open-Meteo: down") for c in bot.CITIES])
            self.run_generate([(bot.CITIES[0], reading(170), None), (bot.CITIES[1], reading(40), None)])
        self.assertFalse(done.called)  # a failed read is retried; an email is marked once sent

    def test_one_city_failing_still_sends_the_other(self):
        meta, status, _ = self.run_generate([(bot.CITIES[0], reading(170), None),
                                             (bot.CITIES[1], None, "Open-Meteo: down")])
        self.assertTrue(meta["send"])
        self.assertIn("error", status["cities"][1])


class Email(unittest.TestCase):
    def test_html_and_text(self):
        results = bot.SAMPLE_RESULTS
        html = bot.build_html(results, "06:15 21/12/2026", 101)
        text = bot.build_plain_text(results, "06:15 21/12/2026", 101)
        for body in (html, text):
            self.assertIn("Hà Nội", body)
            self.assertIn("TP.HCM", body)
            self.assertIn("N95", body)
            self.assertIn("101", body)
        self.assertIn("#ff0000", html)  # Hà Nội 168 = Xấu, red
        self.assertIn("lúc 08h", text)
        # Sent whenever the run happens, so no "morning" in the heading.
        self.assertNotIn("sáng nay", html)
        self.assertNotIn("không khí sáng", text)
        self.assertIn("Chất lượng không khí hôm nay", html)

    def test_city_that_failed_is_shown(self):
        html = bot.build_html([(bot.CITIES[0], None, "Open-Meteo: <down>")], "t", 101)
        self.assertIn("Không đọc được dữ liệu", html)
        self.assertIn("&lt;down&gt;", html)

    def test_send_skips_without_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("email")
                with open("email/meta.json", "w") as f:
                    json.dump({"send": False}, f)
                with mock.patch.object(bot, "GMAIL_ADDRESS", "a@example.com"), \
                        mock.patch.object(bot, "GMAIL_APP_PASSWORD", "x"), \
                        mock.patch.object(bot, "AIR_QUALITY_RECIPIENT", "b@example.com"), \
                        mock.patch.object(smtplib, "SMTP_SSL") as smtp:
                    bot.cmd_send()
                smtp.assert_not_called()
                self.assertFalse(os.path.exists("latest.json"))
            finally:
                os.chdir(cwd)

    def test_send_writes_last_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("email")
                bot._write_email("Không khí xấu", "<p>x</p>", "chi tiết", {"send": True})
                with mock.patch.object(bot, "GMAIL_ADDRESS", "a@example.com"), \
                        mock.patch.object(bot, "GMAIL_APP_PASSWORD", "x"), \
                        mock.patch.object(bot, "AIR_QUALITY_RECIPIENT", "b@example.com"), \
                        mock.patch.object(smtplib, "SMTP_SSL") as smtp:
                    bot.cmd_send()
                server = smtp.return_value.__enter__.return_value
                msg = server.send_message.call_args[0][0]
                self.assertEqual(msg["To"], "b@example.com")
                # The sender shows a name, like "Giá xăng dầu" in fuel-price-emailer.
                sender = str(make_header(decode_header(msg["From"])))
                self.assertEqual(sender, "Chất lượng không khí <a@example.com>")
                with open("latest.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["subject"], "Không khí xấu")
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
