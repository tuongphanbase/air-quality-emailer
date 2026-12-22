"""Run: python -m unittest discover tests

The AQI history file and the chart in the email.
"""
import contextlib
import io
import os
import smtplib
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import air_quality_emailer as bot  # noqa: E402

TODAY = "2026-12-22"


def reading(aqi, peak=None, source="Open-Meteo (CAMS)"):
    return {"aqi": aqi, "pm25": None, "pm10": None, "time": f"{TODAY}T06:15", "peak": peak,
            "peak_time": f"{TODAY}T08:00", "source": source, "station": None}


def location(days, base):
    """An Open-Meteo answer with `days` past days, today and a bit of tomorrow."""
    times, values = [], []
    first = date.fromisoformat(TODAY) - timedelta(days=days)
    for n in range(days + 2):
        for hour in range(24):
            times.append(f"{first + timedelta(days=n)}T{hour:02d}:00")
            # 3 in the night is the highest, but outside the hours that count.
            values.append({3: 400, 8: base + n, 9: None}.get(hour, base - 10))
    return {"hourly": {"time": times, "us_aqi": values}}


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        for name, value in (("DAY_START_HOUR", 6), ("DAY_END_HOUR", 21)):
            patch = mock.patch.object(bot, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def update(self, results=(), **get):
        with mock.patch.object(bot, "http_get_json", **get) as call, contextlib.redirect_stderr(io.StringIO()):
            history = bot.update_history(results, TODAY)
        self.assertEqual(history, bot.load_history())
        return history, call

    def test_first_run_fills_the_past_days(self):
        history, call = self.update(return_value=[location(92, 80), location(92, 50)])
        params = call.call_args[0][1]
        self.assertEqual((params["past_days"], params["forecast_days"]), (92, 1))
        self.assertEqual(len(history), 2 * 93)  # tomorrow is left out
        self.assertEqual(history[TODAY, "Hà Nội"], 80 + 92)
        self.assertEqual(history["2026-12-21", "TP.HCM"], 50 + 91)

    def test_later_values_replace_the_forecast_and_old_days_stay(self):
        with open(bot.HISTORY_FILE, "w", encoding="utf-8") as f:
            f.write("date,city,aqi\n2026-01-01,Hà Nội,77\n2026-12-21,Hà Nội,300\n")
        history, _ = self.update(return_value=[location(3, 80), location(3, 50)])
        self.assertEqual(history["2026-01-01", "Hà Nội"], 77)
        self.assertEqual(history["2026-12-21", "Hà Nội"], 82)

    def test_failed_request_keeps_this_mornings_reading(self):
        results = [(bot.CITIES[0], reading(150, 170), None), (bot.CITIES[1], reading(90, source="WAQI"), None)]
        history, _ = self.update(results, side_effect=ValueError("no past_days"))
        # A WAQI station is not comparable with the model, so it is not recorded.
        self.assertEqual(history, {(TODAY, "Hà Nội"): 170})

    def test_chart_reaches_the_email(self):
        results = [(bot.CITIES[0], reading(150, 170), None), (bot.CITIES[1], reading(60), None)]
        with mock.patch.object(bot, "fetch_readings", return_value=results), \
                mock.patch.object(bot, "http_get_json", return_value=[location(92, 80), location(92, 50)]), \
                mock.patch.object(bot, "AQI_THRESHOLD", 101), \
                mock.patch.object(bot, "resolve_now", return_value=bot.datetime.fromisoformat(f"{TODAY}T06:17+07:00")):
            bot.cmd_generate()
        with open("email/body.txt", encoding="utf-8") as f:
            self.assertIn("- Hà Nội: 172, từ 23/09", f.read())
        self.assertTrue(os.path.exists("docs/latest.json"))
        if not os.path.exists("email/chart.png"):
            self.skipTest("matplotlib is not installed")
        with mock.patch.object(bot, "GMAIL_ADDRESS", "a@example.com"), \
                mock.patch.object(bot, "GMAIL_APP_PASSWORD", "x"), \
                mock.patch.object(bot, "AIR_QUALITY_RECIPIENT", "b@example.com"), \
                mock.patch.object(smtplib, "SMTP_SSL") as smtp:
            bot.cmd_send()
        msg = smtp.return_value.__enter__.return_value.send_message.call_args[0][0]
        self.assertEqual(msg.get_content_type(), "multipart/related")
        self.assertTrue(msg["Subject"] and msg["To"])
        self.assertEqual([p["Content-ID"] for p in msg.walk() if p.get_content_type() == "image/png"], ["<aqichart>"])
        html = next(p for p in msg.walk() if p.get_content_type() == "text/html").get_payload(decode=True).decode()
        self.assertIn("cid:aqichart", html)


if __name__ == "__main__":
    unittest.main()
