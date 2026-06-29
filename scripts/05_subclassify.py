"""
05_subclassify — pass-2 sub-classification of two pass-1 tag subsets (Face Studio).

Step 2 of the depth upgrade (Appendix C). Pass-1 (02_classify) tagged every comment cheaply.
This pass re-reads ONLY the comments already tagged `question_or_request` (~83) and
`body_concern_mention` (~50) and assigns each a fine-grained subtype from a CLOSED enum that
was discovered from the real data and approved (prompts/subclassify_question_v1.md,
subclassify_body_v1.md). Tiny subsets → pennies.

Design — why a SEPARATE output file:
  We do NOT write subtypes back into derived/classified.json, because 02_classify owns that
  file and would overwrite them on any re-run. Instead we write derived/subgroups.json keyed by
  a content hash of the comment text:
      { "<sha256(text)>": { "question_subtype": "...", "body_subtype": "..." } }
  04_build_data joins on the same hash. Both passes stay independent and survive each other's
  re-runs. Per-comment API results are still cached in data/<slug>/cache/ (idempotent re-runs).

Reuses the batch machinery from 02_classify (Batches API + structured outputs + cost guard).

Usage: python3 scripts/05_subclassify.py <slug>     (default slug: face-studio)
"""

import os
import re
import sys
import json
import hashlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, project_path, cache_key, load_script  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(override=True)

# Reuse the proven batch helpers from 02_classify (its name starts with a digit).
_c2 = load_script("02_classify")
import _gemini  # noqa: E402  # Gemini Flash path (used when classify.model_id is a gemini-* model)

# Which pass-1 tag → which pass-2 prompt → which field we store the subtype under.
GROUPS = [
    {"tag": "question_or_request", "prompt_version": "subclassify_question_v1",
     "field": "question_subtype"},
    {"tag": "body_concern_mention", "prompt_version": "subclassify_body_v1",
     "field": "body_subtype"},
]


def text_key(text: str) -> str:
    """Stable join key for subgroups.json — hash of the comment text alone (so 04_build_data
    can rejoin regardless of prompt/model versions)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_subprompt(prompt_version: str) -> tuple[str, dict]:
    """Like _common.load_prompt but does NOT require a 'priority' field (sub-schemas only have
    'subtype'). First plain ``` block = system prompt; first ```json block = schema."""
    path = project_path("prompts", f"{prompt_version}.md")
    if not os.path.exists(path):
        print(f"ERROR: no prompt file at {path}")
        sys.exit(1)
    blocks = re.findall(r"```(\w*)\n(.*?)```", open(path).read(), re.DOTALL)
    system = next((b.strip() for lang, b in blocks if lang == ""), None)
    schema = next((json.loads(b) for lang, b in blocks if lang == "json"), None)
    if not system or not schema:
        print(f"ERROR: could not parse system prompt + schema from {path}")
        sys.exit(1)
    return system, schema


def subclassify_group(slug: str, cfg: dict, ok: list[dict], group: dict,
                      model_id: str) -> dict[str, str]:
    """Return { text_key: subtype } for every comment carrying group['tag']."""
    tag, prompt_version = group["tag"], group["prompt_version"]
    system_prompt, schema = load_subprompt(prompt_version)
    system_prompt = (system_prompt
                     .replace("{{display_name}}", cfg.get("display_name", ""))
                     .replace("{{niche}}", cfg.get("niche", "")))
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}

    subset = [r for r in ok if tag in (r["classification"].get("tags") or [])]
    print(f"\n[{tag}] {len(subset)} comments to sub-classify ({prompt_version})")
    if not subset:
        return {}

    # Partition cached vs todo. custom_id == cache key (text + sub-prompt version + model).
    todo: dict[str, dict] = {}
    keyed: list[tuple[dict, str]] = []
    for rec in subset:
        key = cache_key(rec["text"], prompt_version, model_id)
        keyed.append((rec, key))
        if _c2.read_cache(slug, key) is None and key not in todo:
            todo[key] = {"text": rec["text"],
                         "video_title": titles.get(rec.get("video_id", ""), "")}

    print(f"  {len(subset)} records | {len(subset) - len(todo)} cached | {len(todo)} to classify")
    if todo:
        est = len(todo) * _c2.APPROX_COST_PER_COMMENT
        print(f"  estimated cost this run: ~${est:.2f}")
        if est > 30:
            print("  ! estimated cost exceeds $30 — stopping.")
            sys.exit(1)
        if model_id.startswith("gemini"):
            results = _gemini.classify(todo, system_prompt, schema, model_id,
                                       on_result=lambda k, e: _c2.write_cache(slug, k, e))
        else:
            client = _c2._client()
            payload = [_c2._build_request(k, v["text"], v["video_title"], system_prompt, schema, model_id)
                       for k, v in todo.items()]
            batch_id = _c2._submit_and_wait(client, payload)
            results = _c2._collect_results(client, batch_id)
            for key, entry in results.items():
                _c2.write_cache(slug, key, entry)
        errors = sum(1 for e in results.values() if "_error" in e)
        if errors:
            print(f"  ! {errors} request(s) errored — see cache entries with _error")

    # Join from cache → { text_key: subtype }
    out: dict[str, str] = {}
    missing = 0
    for rec, key in keyed:
        entry = _c2.read_cache(slug, key) or {}
        labels = entry.get("labels") or {}
        st = labels.get("subtype")
        if st:
            out[text_key(rec["text"])] = st
        else:
            missing += 1
    if missing:
        print(f"  ! {missing} comment(s) have no subtype (error or unparsed)")
    # Quick distribution print for a spot-check.
    from collections import Counter
    for st, c in Counter(out.values()).most_common():
        print(f"     {st:<28} {c}")
    return out


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    _c2.check_config()
    cfg = load_client(slug)
    model_id = cfg["classify"]["model_id"]

    path = os.path.join(data_dir(slug, "derived"), "classified.json")
    if not os.path.exists(path):
        print(f"ERROR: {path} not found. Run 02_classify first.")
        sys.exit(1)
    ok = [r for r in json.load(open(path)) if r.get("classification")]
    print(f"{cfg['display_name']}: {len(ok)} classified comments")

    # Merge all groups into one { text_key: {field: subtype, ...} } map.
    merged: dict[str, dict] = {}
    for group in GROUPS:
        result = subclassify_group(slug, cfg, ok, group, model_id)
        for tk, st in result.items():
            merged.setdefault(tk, {})[group["field"]] = st

    out_path = os.path.join(data_dir(slug, "derived"), "subgroups.json")
    with open(out_path, "w") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    print(f"\nWrote {out_path}  ({len(merged)} comments with at least one subtype)")


if __name__ == "__main__":
    main()
