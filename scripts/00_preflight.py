"""
00_preflight — Stage-0 go / no-go on ~100 real comments.

Setup:
  1. Fill YOUTUBE_API_KEY and ANTHROPIC_API_KEY in .env
  2. Put 1-2 recent video_ids in clients/<slug>/config.json
  3. Run: python scripts/00_preflight.py <slug>

What it does (the gate before the full build):
  - Pulls ~100 comments (order=relevance) WITHOUT touching the write-once raw store —
    this is a throwaway diagnostic sample, kept in memory.
  - Classifies them (results land in the shared content-hash cache, so they're reused
    by the later full run — the API spend isn't wasted).
  - Prints a decision summary: sentiment split, tag distribution, top-priority comments,
    and any 'other' notes (= taxonomy slots the draft is missing).

The human reads the summary and answers ONE question:
  Does this sample surface something non-obvious and decision-relevant for the client?
  YES -> proceed to the full build (Stage 1).
  NO  -> fix prompts/<version>.md (bump the version) and re-run, or stop and rethink.
"""

import os
import sys
from collections import Counter
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, load_script  # noqa: E402

# override=True: the project .env is the source of truth, even if the shell exports
# an empty/stale ANTHROPIC_API_KEY that would otherwise shadow it.
load_dotenv(override=True)


def pull_sample(slug: str, cfg: dict) -> list[dict]:
    """Collect the pre-flight sample in memory (does not persist to raw/)."""
    collect = load_script("01_collect")
    collect.check_config()
    yt = cfg["youtube"]
    cap = cfg["collect"]["max_comments_preflight"]
    order = cfg["collect"].get("order", "relevance")

    video_ids = list(yt.get("video_ids", []))
    if not video_ids:
        channel_id = yt.get("channel_id") or collect.resolve_channel_id(yt["channel_handle"])
        video_ids = collect.recent_video_ids(channel_id, 2)
    print(f"Pulling up to {cap} comments across {len(video_ids)} video(s), order={order}\n")

    records: list[dict] = []
    for vid in video_ids:
        remaining = cap - len(records)
        if remaining <= 0:
            break
        got = collect.fetch_comments(vid, remaining, order)
        print(f"  + {vid}: {len(got)} comments")
        records.extend(got)
    return records


def summarise(classified: list[dict]):
    ok = [r for r in classified if r.get("classification")]
    print("\n" + "=" * 64)
    print(f"PRE-FLIGHT SUMMARY — {len(ok)}/{len(classified)} classified")
    print("=" * 64)

    if not ok:
        print("No classifications came back. Check the cache for _error entries.")
        return

    sent = Counter(r["classification"].get("sentiment") for r in ok)
    print("\nSentiment:")
    for k, v in sent.most_common():
        print(f"  {k:10} {v:4}  ({100*v/len(ok):.0f}%)")

    tags = Counter(t for r in ok for t in r["classification"].get("tags", []))
    print("\nTags (by frequency):")
    for k, v in tags.most_common():
        print(f"  {k:32} {v:4}  ({100*v/len(ok):.0f}%)")

    prio = Counter(r["classification"].get("priority") for r in ok)
    print("\nPriority:")
    for k in ("high", "medium", "low"):
        print(f"  {k:8} {prio.get(k, 0)}")

    notes = [r["classification"].get("other_note") for r in ok
             if "other" in r["classification"].get("tags", []) and r["classification"].get("other_note")]
    if notes:
        print("\n'other' notes (candidate missing taxonomy slots):")
        for n in notes[:20]:
            print(f"  - {n}")

    print("\nTop high-priority comments (a feel for decision-grade signal):")
    highs = [r for r in ok if r["classification"].get("priority") == "high"]
    highs.sort(key=lambda r: r.get("likes", 0), reverse=True)
    for r in highs[:12]:
        txt = r["text"].replace("\n", " ")
        if len(txt) > 110:
            txt = txt[:107] + "..."
        tags = ",".join(r["classification"].get("tags", []))
        print(f"  [{r.get('likes',0):>4}♥ {r['classification'].get('sentiment'):8}] {txt}  <{tags}>")

    print("\n" + "=" * 64)
    print("GO / NO-GO: does this surface something non-obvious & decision-relevant?")
    print("  YES -> Stage 1 (full build).   NO -> fix taxonomy + re-run, or rethink.")
    print("=" * 64)


def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/00_preflight.py <slug>")
        sys.exit(1)
    slug = sys.argv[1]
    cfg = load_client(slug)

    classify = load_script("02_classify")
    classify.check_config()

    records = pull_sample(slug, cfg)
    if not records:
        print("No comments pulled. Check video_ids / API key / comments-enabled.")
        sys.exit(1)

    print(f"\nClassifying {len(records)} sample comments...")
    classified = classify.classify_records(
        records,
        cfg["classify"]["prompt_version"],
        cfg["classify"]["model_id"],
        slug,
    )
    summarise(classified)


if __name__ == "__main__":
    main()
