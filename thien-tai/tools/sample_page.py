#!/usr/bin/env python3
"""Build preview/ : the status page with made-up data (tests/sample.py), to
look at the page without running the bot. No network.

    python tools/sample_page.py
    python -m http.server -d preview 8000    # then open http://localhost:8000/

The page links ../emailer-dashboard/theme.css, so colours only look right
once deployed; preview/ is ignored by git."""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import sample  # noqa: E402
import thien_tai as bot  # noqa: E402


def main():
    out = os.path.join(ROOT, "preview")
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "docs"), out)
    result = bot.evaluate(sample.NOW, sample.thresholds(), [l["daily"] for l in sample.flood_answer()],
                          [l["daily"] for l in sample.weather_answer()], sample.gdacs_answer(), sample.usgs_answer())
    sources = {name: {"ok": True} for name in bot.SOURCE_NAMES}
    bot.write_status(result, sources, True, sample.NOW, path=os.path.join(out, "latest.json"))
    print(f"Wrote {out}/ ({len(result['findings'])} findings)")


if __name__ == "__main__":
    main()
