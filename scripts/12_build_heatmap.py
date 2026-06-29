"""
12_build_heatmap — turn scraped replay curves into the heatmap site's data.

Reads data/<slug>/heatmap/*.json (from 11_scrape_heatmap) + video_stats.json, resamples
each video's replay curve onto a fixed 0..100% timeline (B buckets) so videos of different
lengths line up, and emits HEATMAP_DATA.json for the attached heatmap website.

Also computes:
  - per-video peak moment (timestamp + % position) and a deep-link to that moment
  - the channel "replay signature": average intensity per timeline bucket across all videos
  - peak-position distribution (do audiences replay intros, middles, or payoffs/CTAs?)

Run:  python scripts/12_build_heatmap.py face-studio
"""

import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, project_path  # noqa: E402

B = 100  # timeline buckets (0..100% of each video)


def resample(markers, span_s):
    """Average intensities into B buckets by % of duration. Returns list[B] of 0..1."""
    buckets = [[] for _ in range(B)]
    if span_s <= 0:
        return [0.0] * B
    for m in markers:
        b = min(B - 1, int((m["t"] / span_s) * B))
        buckets[b].append(m["i"])
    # forward-fill empties so the strip has no gaps
    out, last = [], 0.0
    for bs in buckets:
        v = sum(bs) / len(bs) if bs else last
        out.append(round(v, 4)); last = v
    return out


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    cfg = load_client(slug)
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}
    vs = json.load(open(os.path.join(data_dir(slug, "derived"), "video_stats.json")))
    hdir = data_dir(slug, "heatmap")

    videos = []
    for fn in os.listdir(hdir):
        if not fn.endswith(".json"):
            continue
        rec = json.load(open(os.path.join(hdir, fn)))
        if not rec.get("available") or not rec.get("markers"):
            continue
        vid, span = rec["video_id"], rec["span_s"]
        cells = resample(rec["markers"], span)
        peak_i = max(range(len(rec["markers"])), key=lambda k: rec["markers"][k]["i"])
        peak_t = rec["markers"][peak_i]["t"]
        st = vs.get(vid, {})
        videos.append({
            "video_id": vid,
            "title": titles.get(vid, "") or st.get("title", ""),
            "views": st.get("views", 0),
            "span_s": span,
            "cells": cells,
            "peak_t": round(peak_t),
            "peak_pct": round(peak_t / span, 3) if span else 0,
            "peak_label": f"{int(peak_t // 60)}:{int(peak_t % 60):02d}",
        })

    videos.sort(key=lambda v: v["views"], reverse=True)
    # channel replay signature: average intensity per bucket across videos
    signature = [round(sum(v["cells"][b] for v in videos) / len(videos), 4) for b in range(B)] if videos else []
    # peak-position distribution across thirds (intro / middle / payoff)
    thirds = {"intro": 0, "middle": 0, "payoff": 0}
    for v in videos:
        p = v["peak_pct"]
        thirds["intro" if p < 1/3 else "middle" if p < 2/3 else "payoff"] += 1

    out = {
        "slug": slug,
        "display_name": cfg.get("display_name", slug),
        "buckets": B,
        "n_videos": len(videos),
        "signature": signature,
        "peak_thirds": thirds,
        "videos": videos,
    }
    deriv = data_dir(slug, "derived")
    with open(os.path.join(deriv, "HEATMAP_DATA.json"), "w") as f:
        json.dump(out, f, ensure_ascii=False)
    print(f"{len(videos)} videos with replay curves -> derived/HEATMAP_DATA.json")
    print(f"  peak position: intro {thirds['intro']} | middle {thirds['middle']} | payoff {thirds['payoff']}")

    # Bake the data into the standalone heatmap site (single self-contained file).
    tpl = open(project_path("dashboard", "heatmap.html")).read()
    baked = tpl.replace("/*HEATMAP_DATA*/ null", json.dumps(out, ensure_ascii=False))
    out_html = project_path("dashboard", f"{slug}-heatmap.html")
    with open(out_html, "w") as f:
        f.write(baked)
    print(f"  baked -> {out_html}")


if __name__ == "__main__":
    main()
