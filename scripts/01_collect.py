"""
01_collect — pull YouTube comments into the raw, write-once store.

Setup:
  1. Fill YOUTUBE_API_KEY in .env
  2. Put video_ids (and/or a channel_handle) in clients/<slug>/config.json
  3. Run: python scripts/01_collect.py <slug>            (e.g. coin-bureau)

What it does:
  - For each configured video, pages through commentThreads.list (top-level comments).
  - Pseudonymises at ingestion: keeps text/likes/timestamp/video_id, drops the author.
  - Writes data/<slug>/raw/<video_id>.json — WRITE-ONCE. Refuses to overwrite an existing
    raw file (raw is the system of record). Delete it by hand if you truly want to refetch.

Quota: commentThreads.list = 1 unit/call, 100 comments/call, 10,000 units/day free.
"""

import os
import sys
import time
import json
import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, pseudonymise  # noqa: E402

load_dotenv(override=True)  # project .env wins over any shadowing shell env var

# ── Config ───────────────────────────────────────────────────────────────────

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")
YT_BASE = "https://www.googleapis.com/youtube/v3"


def check_config():
    if not YOUTUBE_API_KEY:
        print("ERROR: Missing YOUTUBE_API_KEY. Copy .env.example to .env and fill it in.")
        sys.exit(1)


# ── YouTube API ──────────────────────────────────────────────────────────────

def yt_get(path: str, params: dict) -> dict:
    params = {**params, "key": YOUTUBE_API_KEY}
    resp = requests.get(f"{YT_BASE}/{path}", params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def resolve_channel_id(handle: str) -> str:
    """Resolve an @handle to a channelId via channels.list?forHandle (1 unit, EXACT).

    NOTE: do NOT use search.list here. search is fuzzy keyword matching — querying
    'face_studio' once returned a tiny unrelated 'Face Studio' channel, not the real one.
    channels.list with forHandle does an exact handle lookup (and is 100x cheaper)."""
    handle = handle.lstrip("@")
    data = yt_get("channels", {"part": "id", "forHandle": handle})
    items = data.get("items", [])
    if not items:
        print(f"ERROR: could not resolve channel handle '@{handle}' via forHandle.")
        sys.exit(1)
    cid = items[0]["id"]
    print(f"  resolved @{handle} -> {cid}")
    return cid


def recent_video_ids(channel_id: str, n: int) -> list[str]:
    """Up to n uploads for a channel, newest first, via the uploads playlist.

    Pages through playlistItems (1 unit/page, 50/page) so n can exceed 50 — pass a
    large n to pull the full catalogue. Avoids search.list, which is 100 units and
    403s on channel-scoped queries."""
    ch = yt_get("channels", {"part": "contentDetails", "id": channel_id})
    items = ch.get("items", [])
    if not items:
        print(f"ERROR: channel {channel_id} not found.")
        sys.exit(1)
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    out: list[str] = []
    page_token = None
    while len(out) < n:
        params = {"part": "contentDetails", "playlistId": uploads,
                  "maxResults": min(n - len(out), 50)}
        if page_token:
            params["pageToken"] = page_token
        pl = yt_get("playlistItems", params)
        out.extend(it["contentDetails"]["videoId"] for it in pl.get("items", []))
        page_token = pl.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.1)  # be polite to the API
    return out[:n]


def fetch_video_stats(video_ids: list[str]) -> dict:
    """view/like/comment counts + title per video, via videos.list (1 unit/call).

    Engagement rate needs a denominator (views) the comment endpoint doesn't give us.
    likeCount can be hidden by a creator — absent means we store 0 and note it.
    Stats are a mutable snapshot, so this is written to derived/ (regenerable), not raw.
    videos.list caps at 50 ids/call, so batch in chunks of 50 (a 124-id channel 400s otherwise).
    """
    if not video_ids:
        return {}
    stats = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        data = yt_get("videos", {"part": "statistics,snippet", "id": ",".join(chunk)})
        for it in data.get("items", []):
            s = it.get("statistics", {})
            stats[it["id"]] = {
                "title": it.get("snippet", {}).get("title", ""),
                "views": int(s.get("viewCount", 0)),
                "likes": int(s["likeCount"]) if "likeCount" in s else None,  # None = hidden
                "comments": int(s.get("commentCount", 0)),
            }
        time.sleep(0.05)
    return stats


def fetch_comments(video_id: str, max_comments: int, order: str) -> list[dict]:
    """Page through top-level comments for one video, pseudonymising each."""
    out: list[dict] = []
    page_token = None
    while len(out) < max_comments:
        params = {
            "part": "snippet", "videoId": video_id,
            "maxResults": 100, "order": order, "textFormat": "plainText",
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            data = yt_get("commentThreads", params)
        except requests.HTTPError as e:
            # comments disabled / not found -> skip this video, keep going
            print(f"  ! {video_id}: {e.response.status_code} {e.response.reason} — skipping")
            return out
        for item in data.get("items", []):
            snippet = item["snippet"]["topLevelComment"]["snippet"]
            out.append(pseudonymise(snippet, video_id))
            if len(out) >= max_comments:
                break
        page_token = data.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.1)  # be polite to the API
    return out


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/01_collect.py <slug> [--preflight]")
        sys.exit(1)
    slug = sys.argv[1]
    preflight = "--preflight" in sys.argv
    check_config()

    cfg = load_client(slug)
    yt = cfg["youtube"]
    collect = cfg["collect"]
    cap = collect["max_comments_preflight"] if preflight else collect["max_comments_full"]
    order = collect.get("order", "relevance")

    # Decide which videos to pull.
    video_ids = list(yt.get("video_ids", []))
    if not video_ids:
        channel_id = yt.get("channel_id") or resolve_channel_id(yt["channel_handle"])
        # collect.max_videos controls how many recent uploads to pull (paged; can exceed 50).
        max_videos = collect.get("max_videos", 5)
        print(f"No video_ids configured — pulling up to {max_videos} recent uploads for {channel_id}")
        video_ids = recent_video_ids(channel_id, max_videos)
    print(f"Collecting up to {cap} comments across {len(video_ids)} video(s), order={order}\n")

    raw = data_dir(slug, "raw")
    total = 0
    for vid in video_ids:
        out_path = os.path.join(raw, f"{vid}.json")
        if os.path.exists(out_path):
            existing = json.load(open(out_path))
            print(f"  = {vid}: raw exists ({len(existing)} comments) — write-once, skipping")
            total += len(existing)
            continue
        comments = fetch_comments(vid, cap, order)
        with open(out_path, "w") as f:
            json.dump(comments, f, ensure_ascii=False, indent=2)
        print(f"  + {vid}: wrote {len(comments)} comments -> {out_path}")
        total += len(comments)

    print(f"\nDone. {total} comments in data/{slug}/raw/ (author identity dropped at ingestion).")

    # Video statistics (views/likes/comments) — a mutable snapshot, refreshed each run.
    # Used by 04_build_data to compute the audience engagement rate.
    try:
        stats = fetch_video_stats(video_ids)
        if stats:
            stats_path = os.path.join(data_dir(slug, "derived"), "video_stats.json")
            with open(stats_path, "w") as f:
                json.dump(stats, f, ensure_ascii=False, indent=2)
            tv = sum(v["views"] for v in stats.values())
            print(f"  + video stats for {len(stats)} video(s) -> {stats_path} ({tv:,} total views)")
    except requests.HTTPError as e:
        print(f"  ! could not fetch video stats: {e} — engagement KPI will be skipped")


if __name__ == "__main__":
    main()
