"""
02_classify — cache-aware classification of raw comments via Claude Haiku 4.5.

Setup:
  1. Fill ANTHROPIC_API_KEY in .env
  2. Have raw comments (run 01_collect first)
  3. Run: python scripts/02_classify.py <slug>

What it does:
  - Loads every data/<slug>/raw/*.json comment.
  - Computes a content-hash cache key per comment (text + prompt_version + model_id).
    Already-classified comments are SKIPPED — re-runs are free, a sandbox wipe never
    costs the paid pass. Cache lives in data/<slug>/cache/<key>.json.
  - Sends the uncached ones to the Anthropic Message Batches API (50% cheaper) using
    structured outputs (output_config.format = json_schema) against prompts/<version>.md.
  - Writes the joined result to data/<slug>/derived/classified.json.

API syntax verified against platform.claude.com docs (June 2026):
  - structured outputs: output_config={"format": {"type": "json_schema", "schema": {...}}}
  - batches: client.messages.batches.create(requests=[{custom_id, params}]) ->
    poll .retrieve(id).processing_status == "ended" -> stream .results(id).

This module is importable: 00_preflight calls classify_records() on a small sample.
"""

import os
import sys
import time
import json
import glob
import requests
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, load_prompt, cache_key, load_script  # noqa: E402

load_dotenv(override=True)  # project .env wins over any shadowing shell env var

# ── Config ───────────────────────────────────────────────────────────────────

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# Approx blended price for Haiku 4.5 via the Batch API (50% off). Rough, for a cost guard
# only — not billing. ~$22.50 / 20K short comments ≈ $0.00112 per comment.
APPROX_COST_PER_COMMENT = 0.00112


def check_config():
    if not ANTHROPIC_API_KEY:
        print("ERROR: Missing ANTHROPIC_API_KEY. Copy .env.example to .env and fill it in.")
        sys.exit(1)


# ── Cache ────────────────────────────────────────────────────────────────────

def cache_path(slug: str, key: str) -> str:
    return os.path.join(data_dir(slug, "cache"), f"{key}.json")


def read_cache(slug: str, key: str) -> dict | None:
    p = cache_path(slug, key)
    return json.load(open(p)) if os.path.exists(p) else None


def write_cache(slug: str, key: str, entry: dict):
    with open(cache_path(slug, key), "w") as f:
        json.dump(entry, f, ensure_ascii=False, indent=2)


# ── Anthropic batch ──────────────────────────────────────────────────────────

def _client():
    import anthropic
    return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


def _build_request(custom_id: str, text: str, video_title: str, system_prompt: str,
                   schema: dict, model_id: str) -> dict:
    """One batch request. params mirror messages.create (plain dict — house style).

    The video title is prepended as context so the model knows what the comment is
    reacting to (e.g. 'great list', 'you lost me at 2:40'). It is clearly labelled and
    separated from the comment so the model classifies the COMMENT, not the title.
    """
    if video_title:
        content = f'Video this comment is under: "{video_title}"\n\nComment:\n{text}'
    else:
        content = text
    return {
        "custom_id": custom_id,
        "params": {
            "model": model_id,
            "max_tokens": 512,
            "system": system_prompt,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}},
        },
    }


def _submit_and_wait(client, requests_payload: list[dict], poll_secs: int = 30) -> str:
    """Create a batch, poll until ended, return batch id."""
    import anthropic
    batch = None
    for attempt in range(4):
        try:
            batch = client.messages.batches.create(requests=requests_payload)
            break
        except anthropic.APIConnectionError:
            if attempt == 3:
                raise
            wait = 2 ** attempt
            print(f"    connection error creating batch (try {attempt + 1}/4) — retry in {wait}s")
            time.sleep(wait)
    print(f"  batch {batch.id} created with {len(requests_payload)} request(s); polling...")
    while True:
        batch = client.messages.batches.retrieve(batch.id)
        if batch.processing_status == "ended":
            break
        c = batch.request_counts
        print(f"    still processing (succeeded={c.succeeded} errored={c.errored} "
              f"processing={c.processing})...")
        time.sleep(poll_secs)
    return batch.id


def _collect_results(client, batch_id: str) -> dict[str, dict]:
    """custom_id -> parsed label dict (or {'_error': ...})."""
    out: dict[str, dict] = {}
    for result in client.messages.batches.results(batch_id):
        cid = result.custom_id
        if result.result.type == "succeeded":
            text = result.result.message.content[0].text
            try:
                out[cid] = {"labels": json.loads(text), "raw": text}
            except json.JSONDecodeError:
                out[cid] = {"_error": "unparseable_json", "raw": text}
        else:
            err = getattr(result.result, "error", None)
            out[cid] = {"_error": result.result.type, "detail": str(err)}
    return out


# ── Public: classify a list of records, cache-aware ──────────────────────────

def classify_records(records: list[dict], prompt_version: str, model_id: str,
                     slug: str) -> list[dict]:
    """Return records with a 'classification' field. Cache-aware: only uncached
    comments hit the API. Each record must have a 'text' field."""
    system_prompt, schema = load_prompt(prompt_version)

    # Substitute channel identity into the system prompt from the client config, so the
    # taxonomy stays reusable across clients (the prompt ships with {{display_name}}/{{niche}}
    # placeholders rather than a hard-coded channel name).
    cfg = load_client(slug)
    system_prompt = (system_prompt
                     .replace("{{display_name}}", cfg.get("display_name", ""))
                     .replace("{{niche}}", cfg.get("niche", "")))
    video_titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}

    # Partition into cached vs to-classify. custom_id == cache key (stable, unique-ish).
    # We carry the video title alongside the text so the API call has context; the cache
    # key stays text-only (title is context, not the thing being labelled).
    todo: dict[str, dict] = {}   # key -> {"text", "video_title"}
    keyed: list[tuple[dict, str]] = []
    for rec in records:
        key = cache_key(rec["text"], prompt_version, model_id)
        keyed.append((rec, key))
        if read_cache(slug, key) is None and key not in todo:
            todo[key] = {"text": rec["text"],
                         "video_title": video_titles.get(rec.get("video_id", ""), "")}

    print(f"  {len(records)} records | {len(records) - len(todo)} cached | {len(todo)} to classify")
    if todo:
        est = len(todo) * APPROX_COST_PER_COMMENT
        ceiling = float(os.getenv("CLASSIFY_COST_CEILING", "30"))
        print(f"  estimated cost this run: ~${est:.2f} (ceiling ${ceiling:.2f})")
        if est > ceiling:
            print(f"  ! estimated cost ~${est:.2f} exceeds ceiling ${ceiling:.2f} — stopping. "
                  f"Set CLASSIFY_COST_CEILING higher to allow (e.g. a full-channel run).")
            sys.exit(1)
        if model_id.startswith("gemini"):
            # Anthropic's Batch endpoint is unreachable from some networks (CI runners hit
            # APIConnectionError). Gemini's REST API is reachable and is the project's
            # drop-in fallback (same result shape). on_result caches each label as it lands,
            # so the run is durable/resumable.
            gemini = load_script("_gemini")
            results = gemini.classify(todo, system_prompt, schema, model_id,
                                      on_result=lambda k, e: write_cache(slug, k, e))
            errors = sum(1 for e in results.values() if "_error" in e)
        else:
            client = _client()
            # Submit in chunks so each create request stays small — one giant payload
            # (the system prompt repeats per request) drops the connection on big channels.
            items = list(todo.items())
            chunk_size = int(os.getenv("CLASSIFY_BATCH_SIZE", "250"))
            errors = 0
            for i in range(0, len(items), chunk_size):
                chunk = items[i:i + chunk_size]
                n_chunks = (len(items) + chunk_size - 1) // chunk_size
                print(f"  chunk {i // chunk_size + 1}/{n_chunks} ({len(chunk)} comments)")
                payload = [_build_request(k, v["text"], v["video_title"], system_prompt, schema, model_id)
                           for k, v in chunk]
                batch_id = _submit_and_wait(client, payload)
                results = _collect_results(client, batch_id)
                for key, entry in results.items():
                    write_cache(slug, key, entry)
                errors += sum(1 for e in results.values() if "_error" in e)
        if errors:
            print(f"  ! {errors} request(s) errored — see cache entries with _error")

    # Join from cache.
    out = []
    for rec, key in keyed:
        entry = read_cache(slug, key) or {"_error": "missing_after_run"}
        out.append({**rec, "classification": entry.get("labels"),
                    "_classification_error": entry.get("_error")})
    return out


# ── Main ─────────────────────────────────────────────────────────────────────

def load_raw(slug: str) -> list[dict]:
    files = sorted(glob.glob(os.path.join(data_dir(slug, "raw"), "*.json")))
    records: list[dict] = []
    for fp in files:
        records.extend(json.load(open(fp)))
    return records


def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/02_classify.py <slug>")
        sys.exit(1)
    slug = sys.argv[1]

    cfg = load_client(slug)
    model_id = cfg["classify"]["model_id"]
    # Require only the key the chosen classifier actually uses.
    if not model_id.startswith("gemini"):
        check_config()
    prompt_version = cfg["classify"]["prompt_version"]

    records = load_raw(slug)
    # CLASSIFY_LIMIT: classify only the first N comments (fast preview slice). Those
    # classifications are cached, so a later full run reuses them — nothing is wasted.
    limit = os.getenv("CLASSIFY_LIMIT")
    if limit and limit.isdigit() and int(limit) > 0:
        records = records[:int(limit)]
        print(f"CLASSIFY_LIMIT={limit} — preview slice of {len(records)} comments")
    if not records:
        print(f"No raw comments in data/{slug}/raw/. Run 01_collect first.")
        sys.exit(1)
    print(f"Classifying {len(records)} comments with {model_id} ({prompt_version})\n")

    classified = classify_records(records, prompt_version, model_id, slug)

    out_path = os.path.join(data_dir(slug, "derived"), "classified.json")
    with open(out_path, "w") as f:
        json.dump(classified, f, ensure_ascii=False, indent=2)
    ok = sum(1 for r in classified if r.get("classification"))
    print(f"\nDone. {ok}/{len(classified)} classified -> {out_path}")


if __name__ == "__main__":
    main()
