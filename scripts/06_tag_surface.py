"""
06_tag_surface — label each video as a long-form video or a Short, by duration.

Step 4 of the depth upgrade (Appendix C §5). YouTube's API has NO `isShort` flag, so we infer
surface from duration: a Short is <= 180 seconds (the limit was raised from 60s to 3min in Oct
2024). One videos.list?part=contentDetails call (1 quota unit) returns ISO-8601 durations for all
videos at once. We merge `duration_seconds` + `surface` into the existing derived/video_stats.json
(non-destructive — keeps title/views/likes/comments). 04_build_data reads it for the surface facet.

Community posts are NOT covered here — the official API can't return them (Stage-2 scraper only).

Usage: python3 scripts/06_tag_surface.py <slug>     (default slug: face-studio)
"""

import os
import re
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, load_script  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(override=True)

_c1 = load_script("01_collect")  # reuse yt_get + YOUTUBE_API_KEY check

SHORT_MAX_SECONDS = 180  # <=3min = Short (YouTube raised the cap from 60s in Oct 2024)

_ISO = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def iso8601_to_seconds(dur: str) -> int:
    """'PT1H2M3S' -> 3723. Returns 0 for anything unparseable."""
    m = _ISO.fullmatch(dur or "")
    if not m:
        return 0
    h, mi, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + s


def fetch_durations(video_ids: list[str]) -> dict[str, int]:
    """video_id -> duration in seconds. Batches of 50 (videos.list id cap)."""
    out: dict[str, int] = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        data = _c1.yt_get("videos", {"part": "contentDetails", "id": ",".join(chunk)})
        for it in data.get("items", []):
            out[it["id"]] = iso8601_to_seconds(it.get("contentDetails", {}).get("duration", ""))
    return out


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    _c1.check_config()
    cfg = load_client(slug)

    video_ids = [v for v in cfg.get("youtube", {}).get("video_ids", [])]
    if not video_ids:
        print(f"No video_ids in clients/{slug}/config.json")
        sys.exit(1)

    durations = fetch_durations(video_ids)

    stats_path = os.path.join(data_dir(slug, "derived"), "video_stats.json")
    stats = json.load(open(stats_path)) if os.path.exists(stats_path) else {}

    long_n = short_n = 0
    for vid in video_ids:
        secs = durations.get(vid, 0)
        surface = "short" if 0 < secs <= SHORT_MAX_SECONDS else "long"
        rec = stats.setdefault(vid, {})
        rec["duration_seconds"] = secs
        rec["surface"] = surface
        long_n += surface == "long"
        short_n += surface == "short"

    with open(stats_path, "w") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)

    print(f"Tagged {len(video_ids)} videos -> {stats_path}")
    print(f"  long:  {long_n}")
    print(f"  short: {short_n}")
    # Spot-check print: shortest few, so a human can eyeball the boundary.
    ordered = sorted(((durations.get(v, 0), v) for v in video_ids))
    print("\n  shortest 6 (duration / surface / title):")
    for secs, vid in ordered[:6]:
        surf = stats[vid]["surface"]
        title = stats.get(vid, {}).get("title", "")[:48]
        print(f"    {secs:>4}s  {surf:<5}  {title}")


if __name__ == "__main__":
    main()
