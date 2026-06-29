"""
01b_collect_apify — pull YouTube comments via the Apify REST API into the raw store.

Why this exists (vs 01_collect.py):
  01_collect uses the free official YouTube Data API. This variant drives an Apify
  YouTube-comments actor through its REST `run-sync-get-dataset-items` endpoint instead.
  It is an OPTIONAL, paid path (Apify pay-per-result) for cases the official API can't
  cover (e.g. very large catalogues, or actors that also return reply threads). For a
  small channel the official collector is cheaper and fully sufficient.

Observability (per Nastia's tooling rule): this is a plain Python script that makes the
  Apify HTTP calls itself, so every request/response is visible here — not a UI I can't see.

Pseudonymous-always: Apify actors return the author username. We DROP it at ingestion and
  keep only text/likes/published_at/video_id/language — the same write-once schema as 01_collect.

Setup:
  1. Create an Apify account, get an API token, and add it to .env:  APIFY_TOKEN=apify_api_...
  2. Pick an actor in clients/<slug>/config.json -> "apify": { "actor": "...", "max_comments": N }
     Default actor: streamers~youtube-comments-scraper  (override per client as needed).
  3. video_ids must be set in the client config (Apify needs explicit video URLs).
  4. Run: python3 scripts/01b_collect_apify.py <slug>

Cost: pay-per-result, typically ~$0.90 / 1,000 comments (varies by actor). 141 comments ≈ $0.13.

Raw is write-once: this refuses to overwrite an existing raw/<video_id>.json. To re-pull,
  archive the old raw dir by hand first (move, don't delete — raw is the system of record).
"""

import os
import sys
import json
import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir  # noqa: E402

load_dotenv(override=True)

APIFY_TOKEN = os.getenv("APIFY_TOKEN")
APIFY_BASE = "https://api.apify.com/v2"
DEFAULT_ACTOR = "streamers~youtube-comments-scraper"


def check_config():
    if not APIFY_TOKEN:
        print("ERROR: Missing APIFY_TOKEN. Add it to .env:  APIFY_TOKEN=apify_api_...")
        print("       (Get one at https://console.apify.com/account/integrations — you paste it,")
        print("        not me; I never handle the credential.)")
        sys.exit(1)


def run_actor(actor: str, video_ids: list[str], max_comments: int) -> list[dict]:
    """POST input to the actor's run-sync-get-dataset-items endpoint, return dataset items.

    Synchronous: the call blocks until the run finishes, then returns the scraped rows
    in the response body. Token goes in the query string (Apify's documented pattern)."""
    url = f"{APIFY_BASE}/acts/{actor}/run-sync-get-dataset-items"
    payload = {
        "startUrls": [{"url": f"https://www.youtube.com/watch?v={vid}"} for vid in video_ids],
        "maxComments": max_comments,
    }
    print(f"Calling Apify actor '{actor}' for {len(video_ids)} video(s), maxComments={max_comments} ...")
    resp = requests.post(url, params={"token": APIFY_TOKEN}, json=payload, timeout=600)
    resp.raise_for_status()
    items = resp.json()
    print(f"  actor returned {len(items)} rows")
    return items


# Actor output field names vary. Try the common spellings; keep it defensive so a new
# actor doesn't silently produce empty text/likes. We print one raw row on first run so
# the mapping can be confirmed against reality (verify, don't assume).
_TEXT_KEYS = ("text", "comment", "commentText", "textOriginal", "content")
_LIKE_KEYS = ("likeCount", "likes", "voteCount", "votes", "likesCount")
_DATE_KEYS = ("publishedAt", "date", "publishedTimeText", "time", "publishDate")
_VID_KEYS = ("videoId", "video_id", "videoid")


def _first(d: dict, keys, default):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def to_raw_record(item: dict, fallback_vid: str) -> dict:
    """Map one Apify row to the write-once schema. Author is intentionally dropped."""
    likes = _first(item, _LIKE_KEYS, 0)
    try:
        likes = int(likes)
    except (TypeError, ValueError):
        likes = 0
    return {
        "text": _first(item, _TEXT_KEYS, ""),
        "likes": likes,
        "published_at": _first(item, _DATE_KEYS, ""),
        "video_id": _first(item, _VID_KEYS, fallback_vid),
        "language": "",
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 scripts/01b_collect_apify.py <slug>")
        sys.exit(1)
    slug = sys.argv[1]
    check_config()

    cfg = load_client(slug)
    yt = cfg["youtube"]
    video_ids = list(yt.get("video_ids", []))
    if not video_ids:
        print("ERROR: Apify path needs explicit video_ids in the client config.")
        sys.exit(1)

    apify_cfg = cfg.get("apify", {})
    actor = apify_cfg.get("actor", DEFAULT_ACTOR)
    max_comments = apify_cfg.get("max_comments", cfg.get("collect", {}).get("max_comments_full", 30000))

    items = run_actor(actor, video_ids, max_comments)
    if items:
        print("\n  First raw row (to confirm field mapping):")
        print("  " + json.dumps(items[0], ensure_ascii=False)[:400])
        print()

    # Group by video_id, dropping author, into the write-once per-video files.
    raw = data_dir(slug, "raw")
    by_vid: dict[str, list[dict]] = {}
    for it in items:
        rec = to_raw_record(it, fallback_vid=video_ids[0] if len(video_ids) == 1 else "")
        by_vid.setdefault(rec["video_id"] or "unknown", []).append(rec)

    total = 0
    for vid, recs in by_vid.items():
        out_path = os.path.join(raw, f"{vid}.json")
        if os.path.exists(out_path):
            print(f"  = {vid}: raw exists — write-once, skipping (archive it by hand to re-pull)")
            total += len(json.load(open(out_path)))
            continue
        with open(out_path, "w") as f:
            json.dump(recs, f, ensure_ascii=False, indent=2)
        print(f"  + {vid}: wrote {len(recs)} comments -> {out_path}")
        total += len(recs)

    print(f"\nDone. {total} comments in data/{slug}/raw/ (author dropped at ingestion).")
    print("Next: I classify them here on your subscription, then rebuild the dashboard.")


if __name__ == "__main__":
    main()
