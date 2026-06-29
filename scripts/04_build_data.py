"""
04_build_data — aggregate classified comments into the dashboard's DATA.json,
then bake it into dashboard/index.html as a self-contained deliverable.

Setup:
  Run after 02_classify (needs data/<slug>/derived/classified.json).
  Run: python scripts/04_build_data.py <slug>

What it does:
  - Reads classified.json (one record per comment: text, likes, published_at,
    video_id, classification{creator_sentiment, subject_sentiment, tags, priority,
    other_note}).
  - Rolls it up into the analysis the dashboard expects: headline KPIs, a TWO-AXIS
    sentiment split (how the audience feels about the CREATOR vs about the channel's
    SUBJECT), tag rollup, priority split, per-video and per-presenter breakdowns,
    sentiment-over-time, an "audience asks" panel, trust/credibility signals, and an
    explorer array of the actual comments (pseudonymous) for drill-down.
  - Writes data/<slug>/derived/DATA.json AND bakes it into dashboard/index.html
    (replacing the /*DATA_PLACEHOLDER*/ token) so the HTML is a standalone file.

Two-axis sentiment: a viewer can love the host while feeling terrible about the channel's
subject (the economy for Money Bureau; their own ageing/looks for a beauty channel). We
never merge those — creator_sentiment and subject_sentiment are reported separately. The
subject axis uses universal moods (negative/neutral/positive/not-expressed); the config
supplies its human label (subject_axis_label) and the ask/trust tag lists, so the same
script serves every client.
"""

import os
import sys
import json
import hashlib
from collections import Counter, defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, project_path  # noqa: E402

# Default tag lists, overridable per-client via config (dashboard.ask_tags / dashboard.trust_tags).
# "Audience ask" = a question or request the creator can act on.
DEFAULT_ASK_TAGS = ["question_or_request", "format_or_production_feedback", "disagreement_or_pushback"]
# "Trust" = how the audience reads the creator's credibility.
DEFAULT_TRUST_TAGS = ["trust_or_credibility", "ai_content_suspicion", "rebrand_or_crypto_past"]

CREATOR_MOODS = ("positive", "neutral", "negative", "mixed")
# Universal subject-axis moods, shared across every client (meaning supplied by the prompt).
SUBJECT_MOODS = ("negative", "neutral", "positive", "not-expressed")


def pct(n: int, d: int) -> float:
    return round(100 * n / d, 1) if d else 0.0


def clip(text: str, n: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def cs(r: dict) -> str:
    """creator_sentiment, tolerant of older single-axis records."""
    c = r["classification"]
    return c.get("creator_sentiment", c.get("sentiment", "neutral"))


def ss(r: dict) -> str:
    """subject_sentiment, tolerant of older records (single-axis, or the pre-rename
    `economy_sentiment` with its `-doom`/`-hopeful` mood spellings)."""
    c = r["classification"]
    v = c.get("subject_sentiment", c.get("economy_sentiment", "not-expressed"))
    return {"negative-doom": "negative", "positive-hopeful": "positive"}.get(v, v)


def text_key(text: str) -> str:
    """Join key into subgroups.json — must match 05_subclassify.text_key (sha256 of text)."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def has_tag(r: dict, tag: str) -> bool:
    return tag in (r["classification"].get("tags") or [])


def subgroup_rollup(rows: list, tag: str, sub_map: dict, field: str) -> list:
    """Count pass-2 subtypes among rows carrying `tag`. Returns sorted [{key,count,pct}]."""
    c = Counter()
    for r in rows:
        if has_tag(r, tag):
            st = sub_map.get(text_key(r["text"]), {}).get(field)
            if st:
                c[st] += 1
    m = sum(c.values())
    return [{"key": k, "count": v, "pct": pct(v, m)} for k, v in c.most_common()]


def tag_panel(rows: list, tag_list: list) -> list:
    """Counts for a named set of tags over rows (used for monetization/ask/trust panels)."""
    c = Counter(t for r in rows for t in (r["classification"].get("tags") or []) if t in tag_list)
    m = len(rows)
    return [{"tag": t, "count": c.get(t, 0), "pct": pct(c.get(t, 0), m)}
            for t in tag_list if c.get(t, 0)]


def creator_block(rows: list) -> list:
    c = Counter(cs(r) for r in rows)
    m = len(rows)
    return [{"label": k, "count": c.get(k, 0), "pct": pct(c.get(k, 0), m)} for k in CREATOR_MOODS]


def subject_block(rows: list) -> list:
    c = Counter(ss(r) for r in rows)
    m = len(rows)
    return [{"label": k, "count": c.get(k, 0), "pct": pct(c.get(k, 0), m)} for k in SUBJECT_MOODS]


def build(slug: str, cfg: dict) -> dict:
    path = os.path.join(data_dir(slug, "derived"), "classified.json")
    if not os.path.exists(path):
        print(f"ERROR: {path} not found. Run 02_classify first.")
        sys.exit(1)
    rows = json.load(open(path))
    ok = [r for r in rows if r.get("classification")]

    # Config-driven axis-2 label + ask/trust tag lists (so one script serves every client).
    dash = cfg.get("dashboard", {})
    subject_axis_label = dash.get("subject_axis_label", "Feelings about the subject")
    # Optional Russian label for the subject axis; the dashboard's EN/RU switcher uses it.
    subject_axis_label_ru = dash.get("subject_axis_label_ru", "")
    ask_tags = dash.get("ask_tags") or DEFAULT_ASK_TAGS
    trust_tags = dash.get("trust_tags") or DEFAULT_TRUST_TAGS
    monetization_tags = dash.get("monetization_tags") or []
    q_tag = dash.get("question_subtype_tag")   # which pass-1 tag carries question_subtype
    b_tag = dash.get("body_subtype_tag")        # which pass-1 tag carries body_subtype

    # Pass-2 subtypes (optional — present only if 05_subclassify has run).
    sub_path = os.path.join(data_dir(slug, "derived"), "subgroups.json")
    sub_map = json.load(open(sub_path)) if os.path.exists(sub_path) else {}

    # ── Video statistics + engagement (optional — present if 01_collect fetched them) ─
    stats_path = os.path.join(data_dir(slug, "derived"), "video_stats.json")
    vstats = json.load(open(stats_path)) if os.path.exists(stats_path) else {}
    total_views = sum(v.get("views", 0) for v in vstats.values())
    total_vlikes = sum((v.get("likes") or 0) for v in vstats.values())
    total_vcomments = sum(v.get("comments", 0) for v in vstats.values())
    likes_hidden = any(v.get("likes") is None for v in vstats.values())
    # "% of viewers who liked or commented" — the standard engagement-rate proxy.
    # (Not unique people: a viewer can both like and comment; likes/comments aren't
    # de-duplicated. Reported as a rate, labelled as such on the dashboard.)
    engagement_pct = pct(total_vlikes + total_vcomments, total_views) if total_views else 0.0

    # ── Headline ─────────────────────────────────────────────────────────────
    creator = Counter(cs(r) for r in ok)
    subj = Counter(ss(r) for r in ok)
    prio = Counter(r["classification"]["priority"] for r in ok)
    tags = Counter(t for r in ok for t in r["classification"].get("tags", []))
    dates = sorted(r["published_at"][:10] for r in ok if r.get("published_at"))
    n = len(ok)

    # "Of the people who said anything about the subject, how many were negative vs positive?"
    subject_expressed = n - subj.get("not-expressed", 0)

    summary = {
        "display_name": cfg["display_name"],
        "niche": cfg.get("niche", ""),
        # Default UI language for the dashboard; the EN/RU switcher initialises to this.
        "language_hint": cfg.get("language_hint", "en"),
        "subject_axis_label": subject_axis_label,
        "subject_axis_label_ru": subject_axis_label_ru,
        "total_comments": n,
        "total_collected": len(rows),
        "videos": len(set(r["video_id"] for r in ok)),
        "date_range": [dates[0], dates[-1]] if dates else [None, None],
        # Creator axis
        "creator_positivity_pct": pct(creator.get("positive", 0), n),
        "creator_negativity_pct": pct(creator.get("negative", 0), n),
        # Subject axis (negative/positive as a share of those who expressed a view on the subject)
        "subject_expressed": subject_expressed,
        "subject_negative_pct": pct(subj.get("negative", 0), subject_expressed),
        "subject_positive_pct": pct(subj.get("positive", 0), subject_expressed),
        # Engagement (present only if video stats were fetched)
        "total_views": total_views,
        "total_video_likes": total_vlikes,
        "total_video_comments": total_vcomments,
        "engagement_pct": engagement_pct,
        "likes_hidden": likes_hidden,
        "generated_at": datetime.utcnow().strftime("%Y-%m-%d"),
    }

    # ── Two-axis sentiment + priority + tags ────────────────────────────────
    creator_sentiment = creator_block(ok)
    subject_sentiment = subject_block(ok)
    priority = [{"label": k, "count": prio.get(k, 0), "pct": pct(prio.get(k, 0), n)}
                for k in ("high", "medium", "low")]
    tag_rollup = [{"tag": t, "count": c, "pct": pct(c, n)} for t, c in tags.most_common()]

    # ── Per-video ────────────────────────────────────────────────────────────
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}
    by_vid = defaultdict(list)
    for r in ok:
        by_vid[r["video_id"]].append(r)
    per_video = []
    for vid, rs in by_vid.items():
        vc = Counter(cs(r) for r in rs)
        vsj = Counter(ss(r) for r in rs)
        vsj_expressed = len(rs) - vsj.get("not-expressed", 0)
        st = vstats.get(vid, {})
        vviews = st.get("views", 0)
        veng = pct((st.get("likes") or 0) + st.get("comments", 0), vviews) if vviews else None
        per_video.append({
            "video_id": vid,
            "title": titles.get(vid, "") or st.get("title", ""),
            "surface": st.get("surface", "long"),  # long | short (06_tag_surface)
            "comments": len(rs),
            "views": vviews,
            "engagement_pct": veng,
            "creator_positivity_pct": pct(vc.get("positive", 0), len(rs)),
            "creator_negativity_pct": pct(vc.get("negative", 0), len(rs)),
            "subject_negative_pct": pct(vsj.get("negative", 0), vsj_expressed),
        })
    per_video.sort(key=lambda v: v["comments"], reverse=True)

    # ── Per-character (presenter) ────────────────────────────────────────────
    # Map each comment to the on-camera presenter of its video (from config).
    presenters = {k: v for k, v in cfg.get("presenters", {}).items() if not k.startswith("_")}
    by_char = defaultdict(list)
    for r in ok:
        name = presenters.get(r["video_id"])
        if name:
            by_char[name].append(r)
    per_character = []
    for name, rs in by_char.items():
        vc = Counter(cs(r) for r in rs)
        ctags = Counter(t for r in rs for t in r["classification"].get("tags", []))
        m = len(rs)
        per_character.append({
            "name": name,
            "videos": sorted(set(r["video_id"] for r in rs)),
            "comments": m,
            "creator_positivity_pct": pct(vc.get("positive", 0), m),
            "creator_negativity_pct": pct(vc.get("negative", 0), m),
            "creator_sentiment": creator_block(rs),
            "subject_sentiment": subject_block(rs),
            "top_tags": [{"tag": t, "count": c, "pct": pct(c, m)} for t, c in ctags.most_common(6)],
        })
    per_character.sort(key=lambda c: c["comments"], reverse=True)

    # ── Sentiment over time (by day) ────────────────────────────────────────
    by_day = defaultdict(list)
    for r in ok:
        day = r.get("published_at", "")[:10]
        if day:
            by_day[day].append(r)
    sentiment_over_time = []
    for day in sorted(by_day):
        rs = by_day[day]
        vc = Counter(cs(r) for r in rs)
        vsj = Counter(ss(r) for r in rs)
        tot = len(rs)
        sentiment_over_time.append({
            "date": day, "total": tot,
            "creator_positive": vc.get("positive", 0), "creator_negative": vc.get("negative", 0),
            "subject_negative": vsj.get("negative", 0), "subject_positive": vsj.get("positive", 0),
            "net_pct": pct(vc.get("positive", 0) - vc.get("negative", 0) + tot, 2 * tot) if tot else 50.0,
        })

    # ── Audience asks (candidate hero) ──────────────────────────────────────
    asks = [{"tag": t, "count": tags.get(t, 0), "pct": pct(tags.get(t, 0), n)}
            for t in ask_tags if tags.get(t, 0)]
    asks.sort(key=lambda a: a["count"], reverse=True)

    # ── Trust / credibility signals ─────────────────────────────────────────
    trust = [{"tag": t, "count": tags.get(t, 0), "pct": pct(tags.get(t, 0), n)}
             for t in trust_tags if tags.get(t, 0)]

    # ── Pass-2 sub-groups (questions / body concerns) ───────────────────────
    # Empty lists when 05_subclassify hasn't run — dashboard renders these panels
    # conditionally on presence.
    question_subgroups = subgroup_rollup(ok, q_tag, sub_map, "question_subtype") if q_tag else []
    body_subgroups = subgroup_rollup(ok, b_tag, sub_map, "body_subtype") if b_tag else []

    # ── Monetization & paid product panel ───────────────────────────────────
    monetization = tag_panel(ok, monetization_tags) if monetization_tags else []

    # ── Confidence distribution (v2+; absent on older records) ──────────────
    conf = Counter(r["classification"].get("confidence") for r in ok
                   if r["classification"].get("confidence"))
    confidence = ([{"label": k, "count": conf.get(k, 0), "pct": pct(conf.get(k, 0), n)}
                   for k in ("high", "medium", "low")] if conf else [])
    low_confidence = conf.get("low", 0)
    summary["low_confidence"] = low_confidence
    summary["low_confidence_pct"] = pct(low_confidence, n)

    # ── By surface (long video vs Short) ────────────────────────────────────
    # surface comes from video_stats.json (06_tag_surface). Absent => treat as 'long'.
    surface_of = {vid: vstats.get(vid, {}).get("surface", "long") for vid in by_vid}
    by_surface = defaultdict(list)
    for r in ok:
        by_surface[surface_of.get(r["video_id"], "long")].append(r)
    surface_block = []
    for surf in ("long", "short"):
        rs = by_surface.get(surf, [])
        if not rs:
            continue
        m = len(rs)
        stags = Counter(t for r in rs for t in r["classification"].get("tags", []))
        surface_block.append({
            "surface": surf,
            "comments": m,
            "videos": len(set(r["video_id"] for r in rs)),
            "creator_positivity_pct": pct(Counter(cs(r) for r in rs).get("positive", 0), m),
            "creator_sentiment": creator_block(rs),
            "subject_sentiment": subject_block(rs),
            "top_tags": [{"tag": t, "count": c, "pct": pct(c, m)} for t, c in stags.most_common(8)],
            "question_subgroups": subgroup_rollup(rs, q_tag, sub_map, "question_subtype") if q_tag else [],
            "body_subgroups": subgroup_rollup(rs, b_tag, sub_map, "body_subtype") if b_tag else [],
        })

    # ── 'Other' notes (taxonomy gaps surfaced) ──────────────────────────────
    other_notes = [r["classification"].get("other_note") for r in ok
                   if "other" in r["classification"].get("tags", []) and r["classification"].get("other_note")]

    # ── Explorer: the actual comments, pseudonymous, for drill-down ─────────
    explorer = []
    for r in ok:
        sub = sub_map.get(text_key(r["text"]), {})
        explorer.append({
            "text": clip(r["text"]),
            "likes": r.get("likes", 0),
            "date": r.get("published_at", "")[:10],
            "video_id": r["video_id"],
            "presenter": presenters.get(r["video_id"], ""),
            "surface": surface_of.get(r["video_id"], "long"),
            "creator_sentiment": cs(r),
            "subject_sentiment": ss(r),
            "priority": r["classification"]["priority"],
            "confidence": r["classification"].get("confidence", ""),
            "tags": r["classification"].get("tags", []),
            "question_subtype": sub.get("question_subtype", ""),
            "body_subtype": sub.get("body_subtype", ""),
        })
    explorer.sort(key=lambda e: ({"high": 0, "medium": 1, "low": 2}[e["priority"]], -e["likes"]))

    # ════════════════════════════════════════════════════════════════════════
    # PRD blocks (clients/<slug>/PRD.md) — defence dashboard for раз-два-три.
    # Tone & themes EXCLUDE noise (spam / off-topic); noise still counts toward
    # total volume. We surface "collected N" vs "meaningful M".
    # ════════════════════════════════════════════════════════════════════════
    NOISE = {"promotion_or_spam", "off_topic_or_politics"}
    meaningful = [r for r in ok if not (NOISE & set(r["classification"].get("tags") or []))]
    m_n = len(meaningful)
    summary["meaningful_comments"] = m_n
    summary["noise_comments"] = len(ok) - m_n

    # Block 1 — feeling toward the CHANNEL, among those who expressed a leaning
    # (positive / negative / mixed; neutral is excluded from the headline %).
    cm = Counter(cs(r) for r in meaningful)
    expressed = cm.get("positive", 0) + cm.get("negative", 0) + cm.get("mixed", 0)
    channel_love = {
        "warm_pct": pct(cm.get("positive", 0), expressed),
        "cold_pct": pct(cm.get("negative", 0), expressed),
        "warm": cm.get("positive", 0), "cold": cm.get("negative", 0),
        "mixed": cm.get("mixed", 0), "neutral": cm.get("neutral", 0),
        "expressed": expressed, "base": m_n,
        "warm_per_critical": round(cm.get("positive", 0) / cm["negative"], 1) if cm.get("negative") else None,
        # full four-way split over meaningful comments — for the "i" methodology popover
        "breakdown": [{"label": k, "count": cm.get(k, 0), "pct": pct(cm.get(k, 0), m_n)} for k in CREATOR_MOODS],
    }

    # Block 1 dynamics — % warm by month (does the love grow, not burn out?).
    by_month = defaultdict(list)
    for r in meaningful:
        mo = (r.get("published_at") or "")[:7]
        if mo:
            by_month[mo].append(r)
    warmth_over_time = []
    for mo in sorted(by_month):
        rs = by_month[mo]
        c = Counter(cs(r) for r in rs)
        exp = c.get("positive", 0) + c.get("negative", 0) + c.get("mixed", 0)
        warmth_over_time.append({"month": mo, "comments": len(rs),
                                 "expressed": exp, "warm_pct": pct(c.get("positive", 0), exp)})

    # Block 1 proof — warm comments verbatim, most-liked first, with source.
    warm_feed = sorted(
        [{"text": clip(r["text"]), "likes": r.get("likes", 0),
          "date": (r.get("published_at") or "")[:10], "video_id": r["video_id"]}
         for r in meaningful if cs(r) == "positive"],
        key=lambda e: -e["likes"])[:40]

    # Block 3 — audience = our ICP: share of meaningful comments where the viewer reads
    # as an entrepreneur/marketer (ANY audience_icp_tag, no double count), with the
    # Яндекс/Директ/реклама/поиск monetization tags as a sharper sub-signal inside it.
    icp_tags = dash.get("audience_icp_tags") or []
    icp_set, mon_set = set(icp_tags), set(monetization_tags)
    icp_hits = [r for r in meaningful if set(r["classification"].get("tags") or []) & icp_set]
    mon_hits = [r for r in meaningful if set(r["classification"].get("tags") or []) & mon_set]
    icp_counts = Counter(t for r in meaningful for t in (r["classification"].get("tags") or []) if t in icp_set)
    audience_icp = {
        "pct": pct(len(icp_hits), m_n), "count": len(icp_hits), "base": m_n,
        "by_tag": [{"tag": t, "count": icp_counts.get(t, 0), "pct": pct(icp_counts.get(t, 0), m_n)}
                   for t in icp_tags if icp_counts.get(t, 0)],
        "monetization_pct": pct(len(mon_hits), m_n), "monetization_count": len(mon_hits),
    }

    # Block 2a — heroes/stories that land: rank videos by warmth toward the featured
    # hero (subject axis, among those who expressed) and comment volume.
    heroes = []
    for vid, rs in by_vid.items():
        msub = [r for r in rs if not (NOISE & set(r["classification"].get("tags") or []))]
        vsj = Counter(ss(r) for r in msub)
        exp = vsj.get("positive", 0) + vsj.get("negative", 0)
        st = vstats.get(vid, {})
        heroes.append({
            "video_id": vid, "title": titles.get(vid, "") or st.get("title", ""),
            "comments": len(rs), "subject_expressed": exp,
            "subject_warm_pct": pct(vsj.get("positive", 0), exp),
        })
    heroes = [h for h in heroes if h["subject_expressed"] >= 3]
    heroes.sort(key=lambda h: (h["subject_warm_pct"], h["comments"]), reverse=True)

    return {
        "summary": summary,
        "channel_love": channel_love,
        "warmth_over_time": warmth_over_time,
        "warm_feed": warm_feed,
        "audience_icp": audience_icp,
        "heroes": heroes,
        "creator_sentiment": creator_sentiment,
        "subject_sentiment": subject_sentiment,
        "priority": priority,
        "tag_rollup": tag_rollup,
        "per_video": per_video,
        "per_character": per_character,
        "sentiment_over_time": sentiment_over_time,
        "audience_asks": asks,
        "trust_signals": trust,
        "question_subgroups": question_subgroups,
        "body_subgroups": body_subgroups,
        "monetization": monetization,
        "confidence": confidence,
        "by_surface": surface_block,
        "other_notes": other_notes,
        "explorer": explorer,
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/04_build_data.py <slug>")
        sys.exit(1)
    slug = sys.argv[1]
    cfg = load_client(slug)

    data = build(slug, cfg)

    out_path = os.path.join(data_dir(slug, "derived"), "DATA.json")
    with open(out_path, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"Wrote {out_path}  ({data['summary']['total_comments']} comments aggregated)")

    # Bake into the dashboard for a self-contained deliverable.
    tpl = project_path("dashboard", "index.html")
    if os.path.exists(tpl):
        html = open(tpl).read()
        # Template ships as `const DATA = /*DATA_PLACEHOLDER*/ null;` so the unbaked
        # file is still valid JS. Replace the token AND the trailing ` null` so the
        # baked result is `const DATA = {...};` (not `{...} null;`, which is a syntax error).
        baked = html.replace("/*DATA_PLACEHOLDER*/ null", json.dumps(data, ensure_ascii=False))
        # Bake the most-replayed heatmap data too, if it's been built (12_build_heatmap).
        hm_path = os.path.join(data_dir(slug, "derived"), "HEATMAP_DATA.json")
        if os.path.exists(hm_path):
            hm = json.load(open(hm_path))
            baked = baked.replace("/*HEATMAP_PLACEHOLDER*/ null", json.dumps(hm, ensure_ascii=False))
            print(f"  + baked heatmap data ({hm.get('n_videos',0)} videos)")
        out_html = project_path("dashboard", f"{slug}.html")
        with open(out_html, "w") as f:
            f.write(baked)
        print(f"Baked dashboard -> {out_html} (open in a browser)")
    else:
        print("No dashboard/index.html template yet — DATA.json is ready for it.")


if __name__ == "__main__":
    main()
