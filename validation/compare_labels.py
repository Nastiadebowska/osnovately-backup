"""
compare_labels — measure the classifier accuracy gain from classify_v1 -> classify_v2.

Setup:
  Run after re-classifying with v2. Needs:
    data/money-bureau/derived/classified_v1.json  (the OLD single-axis labels, backed up)
    data/money-bureau/derived/classified.json      (the NEW two-axis labels)
    validation/answer_key.json                      (hand labels, v2 schema)
  Run: python validation/compare_labels.py [slug]   (slug defaults to money-bureau)

What it does:
  - Joins each hand-labelled case to its comment by a unique text prefix.
  - Scores v2 against the key: creator_sentiment, economy_sentiment, priority exact-match,
    and average tag Jaccard overlap.
  - Scores v1 on the only comparable axes: its single 'sentiment' vs the key's
    creator_sentiment, and the headline v1 failure — how many on-topic comments it
    wrongly dumped into 'off_topic_or_spam'.
  - Prints a scorecard and writes validation/scorecard.md.

This is a spot-check, not a kappa study — small, hand-labelled, honest about its size.
"""

import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(path):
    with open(path) as f:
        return json.load(f)


def find(records, prefix):
    for r in records:
        if r.get("text", "").startswith(prefix):
            return r
    return None


def labels_of(rec):
    return (rec or {}).get("classification") or {}


# Subject axis was renamed economy_sentiment -> subject_sentiment, and its mood spellings
# negative-doom/positive-hopeful -> negative/positive. Normalise so the (older-spelling)
# answer key and the new v2 labels compare on the same scale.
_SUBJ_NORM = {"negative-doom": "negative", "positive-hopeful": "positive"}


def subj(d):
    v = d.get("subject_sentiment", d.get("economy_sentiment", "not-expressed"))
    return _SUBJ_NORM.get(v, v)


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "money-bureau"
    derived = os.path.join(ROOT, "data", slug, "derived")
    # The current (new) labels are whatever prompt_version the config points at — read it so
    # the report names the right version instead of a hardcoded "v2".
    cfg = load(os.path.join(ROOT, "clients", slug, "config.json"))
    ver = cfg.get("classify", {}).get("prompt_version", "current")
    key = load(os.path.join(ROOT, "validation", "answer_key.json"))
    v2 = load(os.path.join(derived, "classified.json"))
    v1_path = os.path.join(derived, "classified_v1.json")
    v1 = load(v1_path) if os.path.exists(v1_path) else None

    cases = key["cases"]
    n = len(cases)

    # ── v2 scoring ──────────────────────────────────────────────────────────
    cre_ok = eco_ok = pri_ok = 0
    jac_sum = 0.0
    matched = 0
    misses = []  # (prefix, field, got, want)
    for c in cases:
        rec = find(v2, c["text_prefix"])
        lab = labels_of(rec)
        if not lab:
            misses.append((c["text_prefix"], "MISSING_IN_V2", "-", "-"))
            continue
        matched += 1
        if lab.get("creator_sentiment") == c["creator_sentiment"]:
            cre_ok += 1
        else:
            misses.append((c["text_prefix"], "creator", lab.get("creator_sentiment"), c["creator_sentiment"]))
        if subj(lab) == subj(c):
            eco_ok += 1
        else:
            misses.append((c["text_prefix"], "subject", subj(lab), subj(c)))
        if lab.get("priority") == c["priority"]:
            pri_ok += 1
        got_tags, want_tags = set(lab.get("tags", [])), set(c["tags"])
        union = got_tags | want_tags
        jac_sum += (len(got_tags & want_tags) / len(union)) if union else 1.0

    # ── v1 comparable scoring (sentiment proxy + false-spam) ────────────────
    v1_sent_ok = 0
    v1_false_spam = []   # key says not-spam, v1 said off_topic_or_spam
    v2_false_spam = []   # key says not-spam, v2 said spam_or_self_promo
    v1_matched = 0
    if v1 is not None:
        for c in cases:
            rec = find(v1, c["text_prefix"])
            lab = labels_of(rec)
            if not lab:
                continue
            v1_matched += 1
            # v1 'sentiment' vs key creator_sentiment (best available comparison)
            if lab.get("sentiment") == c["creator_sentiment"]:
                v1_sent_ok += 1
            key_is_spam = "spam_or_self_promo" in c["tags"]
            if not key_is_spam and "off_topic_or_spam" in lab.get("tags", []):
                v1_false_spam.append(c["text_prefix"])
    for c in cases:
        rec = find(v2, c["text_prefix"])
        lab = labels_of(rec)
        key_is_spam = "spam_or_self_promo" in c["tags"]
        if lab and not key_is_spam and "spam_or_self_promo" in lab.get("tags", []):
            v2_false_spam.append(c["text_prefix"])

    # ── Corpus-wide spam rate (all comments, not just the key) ──────────────
    def spam_rate(records, spam_tag):
        ok = [r for r in records if labels_of(r)]
        sp = sum(1 for r in ok if spam_tag in labels_of(r).get("tags", []))
        return sp, len(ok)

    v2_sp, v2_tot = spam_rate(v2, "spam_or_self_promo")
    v1_sp = v1_tot = None
    if v1 is not None:
        v1_sp, v1_tot = spam_rate(v1, "off_topic_or_spam")

    def pc(a, b):
        return f"{100*a/b:.0f}%" if b else "—"

    # ── Report ──────────────────────────────────────────────────────────────
    lines = []
    lines.append(f"# Classifier scorecard — {slug}")
    lines.append("")
    lines.append(f"Hand-labelled cases: **{n}**. Matched in current labels: {matched}.")
    lines.append("")
    lines.append(f"## {ver} (current) vs the answer key")
    lines.append("")
    lines.append(f"- Creator-sentiment accuracy: **{pc(cre_ok, matched)}** ({cre_ok}/{matched})")
    lines.append(f"- Subject-sentiment accuracy: **{pc(eco_ok, matched)}** ({eco_ok}/{matched})")
    lines.append(f"- Priority accuracy: **{pc(pri_ok, matched)}** ({pri_ok}/{matched})")
    lines.append(f"- Avg tag overlap (Jaccard): **{jac_sum/matched:.2f}**" if matched else "- Avg tag overlap: —")
    lines.append(f"- Wrongly tagged on-topic comments as spam: **{len(v2_false_spam)}**")
    lines.append("")
    if v1 is not None:
        lines.append("## v1 (classify_v1) — the comparable axes")
        lines.append("")
        lines.append(f"- Single-sentiment vs creator-sentiment match: **{pc(v1_sent_ok, v1_matched)}** ({v1_sent_ok}/{v1_matched})")
        lines.append(f"- Wrongly tagged on-topic comments as spam: **{len(v1_false_spam)}**")
        lines.append("")
        lines.append("## Headline: the spam mistake, fixed")
        lines.append("")
        lines.append(f"- Whole corpus tagged 'spam/off-topic' by **v1**: {v1_sp}/{v1_tot} ({pc(v1_sp, v1_tot)})")
        lines.append(f"- Whole corpus tagged 'spam/self-promo' by **{ver}**: {v2_sp}/{v2_tot} ({pc(v2_sp, v2_tot)})")
        lines.append(f"- On the answer-key cases, v1 mislabelled **{len(v1_false_spam)}** real comments as junk; {ver} mislabelled **{len(v2_false_spam)}**.")
        lines.append("")
    if misses:
        lines.append(f"## {ver} disagreements with the key (for review)")
        lines.append("")
        for prefix, field, got, want in misses:
            lines.append(f"- [{field}] got `{got}` want `{want}` — \"{prefix[:48]}…\"")
        lines.append("")

    report = "\n".join(lines)
    print(report)
    out = os.path.join(ROOT, "validation", "scorecard.md")
    with open(out, "w") as f:
        f.write(report + "\n")
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
