"""Run: python -m unittest discover tests

The status page's "Những ngày qua" charts read aqi_history.csv, which the
bot keeps at the repo root; the Pages workflow has to put it next to the page.
"""
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class HistoryOnThePage(unittest.TestCase):
    def test_pages_workflow_copies_the_history_before_uploading(self):
        wf = read(".github", "workflows", "pages.yml")
        copy = wf.index("cp aqi_history.csv docs/aqi_history.csv")
        self.assertLess(copy, wf.index("upload-pages-artifact"))

    def test_page_reads_the_same_file_and_columns_the_bot_writes(self):
        import air_quality_emailer as bot
        self.assertEqual(bot.HISTORY_FILE, "aqi_history.csv")
        self.assertIn("fetch('aqi_history.csv'", read("docs", "app.js"))
        self.assertTrue(read("aqi_history.csv").startswith("date,city,aqi"))
        self.assertIn('id="historyCharts"', read("docs", "index.html"))
        # The page shows as many days as the email's chart.
        self.assertIn(f"const CHART_DAYS = {bot.CHART_DAYS};", read("docs", "app.js"))


if __name__ == "__main__":
    unittest.main()
