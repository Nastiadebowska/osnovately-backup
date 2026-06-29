"""
02b_fill_gaps — classify ONLY the records that pass-1 left unfilled, using Gemini Flash.

Why this exists (instead of re-running 02_classify):
  The bulk of Face Studio (16,373 comments) is already classified well on Claude Haiku and
  we want to KEEP those labels. A handful (~472) hit transient Anthropic batch errors and
  never got a label. Re-running 02_classify with the new Gemini model_id would re-classify
  the WHOLE corpus (the cache key includes model_id). This script surgically fills just the
  gaps on Gemini and merges them back into classified.json — preserving the Haiku bulk.

What counts as a gap: a record in classified.json whose `classification` is null/missing
(i.e. it carries `_classification_error` or nothing). Records already labelled are skipped.

Run:  python scripts/02b_fill_gaps.py face-studio
"""

import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, load_prompt, cache_key  # noqa: E402
import _gemini  # noqa: E402

# read_cache / write_cache live in 02_classify; load it the same way 05 does.
from _common import load_script  # noqa: E402
_c2 = load_script("02_classify")


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    cfg = load_client(slug)
    prompt_version = cfg["classify"]["prompt_version"]
    model_id = cfg["classify"]["model_id"]
    if not model_id.startswith("gemini"):
        print(f"NOTE: classify.model_id is '{model_id}', not a Gemini model. This script targets Gemini.")
    _gemini.check_config()

    path = os.path.join(data_dir(slug, "derived"), "classified.json")

    # ── Sync raw -> classified.json, PRESERVING existing labels ──────────────
    # Rebuild the record list from raw (the system of record) so newly-collected
    # comments are included, but keep any label a comment already has (matched by
    # video_id + text). This makes the script a true incremental classify: existing
    # Haiku/Gemini labels stay put; only new + previously-errored comments get a call.
    raw = _c2.load_raw(slug)
    existing = json.load(open(path)) if os.path.exists(path) else []
    labelled = {(r.get("video_id"), r.get("text")): r
                for r in existing if r.get("classification")}
    records = []
    for c in raw:
        keep = labelled.get((c.get("video_id"), c.get("text")))
        if keep:
            records.append(keep)               # keep prior label + provenance
        else:
            records.append({**c, "classification": None})  # new or previously-errored
    print(f"  synced raw -> {len(records)} records ({len(labelled)} already labelled, "
          f"{len(records) - len(labelled)} to classify/fill)")

    # System prompt + schema, with channel identity substituted (mirror 02_classify).
    system_prompt, schema = load_prompt(prompt_version)
    system_prompt = (system_prompt
                     .replace("{{display_name}}", cfg.get("display_name", ""))
                     .replace("{{niche}}", cfg.get("niche", "")))
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}

    gaps = [r for r in records if not r.get("classification")]
    print(f"{cfg['display_name']}: {len(records)} records | {len(gaps)} gap(s) to fill on {model_id}")
    if not gaps:
        print("Nothing to fill — every record already has a classification.")
        return

    # Build the work-list keyed by the Gemini cache key; skip any already cached.
    todo: dict[str, dict] = {}
    keyed: list[tuple[dict, str]] = []
    for rec in gaps:
        key = cache_key(rec["text"], prompt_version, model_id)
        keyed.append((rec, key))
        if _c2.read_cache(slug, key) is None and key not in todo:
            todo[key] = {"text": rec["text"], "video_title": titles.get(rec.get("video_id", ""), "")}

    print(f"  {len(gaps)} gaps | {len(gaps) - len(todo)} already cached | {len(todo)} to call")
    est = len(todo) * _gemini.APPROX_COST_PER_COMMENT
    print(f"  estimated Gemini cost this run: ~${est:.2f}")
    if todo:
        # Cache each result as it lands (durable/resumable), not just at the end.
        results = _gemini.classify(todo, system_prompt, schema, model_id,
                                   on_result=lambda k, e: _c2.write_cache(slug, k, e))
        errs = sum(1 for e in results.values() if "_error" in e)
        if errs:
            print(f"  ! {errs} still errored after Gemini (left unlabelled)")

    # Merge labels back into classified.json.
    filled = 0
    for rec, key in keyed:
        entry = _c2.read_cache(slug, key) or {}
        labels = entry.get("labels")
        if labels:
            rec["classification"] = labels
            rec["_classification_error"] = None
            rec["_classifier"] = model_id  # provenance: which model labelled this row
            filled += 1
    with open(path, "w") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    still = sum(1 for r in records if not r.get("classification"))
    print(f"\nFilled {filled} record(s) on Gemini -> {path}")
    print(f"  remaining unclassified: {still} / {len(records)}")


if __name__ == "__main__":
    main()
