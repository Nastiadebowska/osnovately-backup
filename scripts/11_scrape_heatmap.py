"""
11_scrape_heatmap — pull YouTube "most replayed" (replay-intensity) curves per video.

⚠️ This is the project's ONE scraper step (signed off explicitly). The official Data API
does NOT expose replay/retention data, so we read it off each public watch page. It's
ToS-grey and fragile (YouTube can change the page shape) — kept isolated here, write-once,
and behind a config/CLI step so the rest of the pipeline stays scraper-free.

Only LONG videos have a most-replayed curve (Shorts don't), so we scrape surface=='long'.

Output (write-once): data/<slug>/heatmap/<video_id>.json
  {video_id, available, span_s, markers:[{t,i}, ...]}  # t = segment start seconds, i = 0..1 intensity

Run:  python scripts/11_scrape_heatmap.py face-studio
"""

import os
import re
import sys
import time
import json
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir  # noqa: E402

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}

# Newer format: macroMarkersListEntity markers. Fallback: heatMarkerRenderer (player bar).
RE_MACRO = re.compile(r'\{"startMillis":"(\d+)","durationMillis":"(\d+)","intensityScoreNormalized":([0-9.]+)\}')
RE_HEAT = re.compile(r'"heatMarkerRenderer":\{"timeRangeStartMillis":(\d+),"markerDurationMillis":(\d+),'
                     r'"heatMarkerIntensityScoreNormalized":([0-9.]+)\}')


def parse_markers(html: str):
    m = RE_MACRO.findall(html) or RE_HEAT.findall(html)
    if not m:
        return None
    markers = [{"t": round(int(s) / 1000, 1), "i": round(float(i), 4)} for s, d, i in m]
    span = round(int(m[-1][0]) / 1000 + int(m[-1][1]) / 1000)
    return markers, span


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    cfg = load_client(slug)
    ids = cfg["youtube"]["video_ids"]
    vs = json.load(open(os.path.join(data_dir(slug, "derived"), "video_stats.json")))
    out_dir = data_dir(slug, "heatmap")

    targets = [v for v in ids if vs.get(v, {}).get("surface") == "long"]
    print(f"{len(targets)} long video(s) to scrape (Shorts skipped); write-once.\n")
    got = miss = skip = 0
    with requests.Session() as sess:
        for vid in targets:
            fp = os.path.join(out_dir, f"{vid}.json")
            if os.path.exists(fp):
                skip += 1
                continue
            try:
                html = sess.get(f"https://www.youtube.com/watch?v={vid}", headers=HEADERS, timeout=30).text
                parsed = parse_markers(html)
            except requests.RequestException as e:
                print(f"  ! {vid}: {type(e).__name__} — skipping this run")
                continue
            if parsed:
                markers, span = parsed
                rec = {"video_id": vid, "available": True, "span_s": span, "markers": markers}
                got += 1
                print(f"  + {vid}: {len(markers)} segments, span {span}s")
            else:
                rec = {"video_id": vid, "available": False, "span_s": 0, "markers": []}
                miss += 1
                print(f"  - {vid}: no most-replayed data")
            with open(fp, "w") as f:
                json.dump(rec, f, ensure_ascii=False)
            time.sleep(0.6)  # be polite
    print(f"\nDone. {got} with curve, {miss} without, {skip} already cached -> data/{slug}/heatmap/")


if __name__ == "__main__":
    main()
