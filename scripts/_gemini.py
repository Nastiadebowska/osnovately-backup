"""
_gemini — Gemini Flash classifier helper (structured JSON output).

Why this exists:
  The pipeline's pass-1 (02_classify) and pass-2 (05_subclassify) were built on the
  Anthropic Batch API. When that route became unavailable, we switched the *remaining*
  classification work to Google's Gemini Flash. This module is a drop-in for the API
  portion: given a {key: {"text","video_title"}} work-list, it returns the SAME
  {key: {"labels": {...}, "raw": "..."}} / {key: {"_error": "..."}} shape that
  02_classify._collect_results produces, so the cache + join logic upstream is unchanged.

Design choices:
  - Synchronous, concurrent generateContent calls (ThreadPool) rather than Gemini's
    batch jobs: the volumes here are small (hundreds–few thousand), sync is simpler,
    has no queue to stall, and retries are trivial. Each call is independent.
  - REST via `requests` (house style), endpoint confirmed live June 2026:
    POST .../v1beta/models/<model>:generateContent  with header x-goog-api-key,
    generationConfig.responseMimeType="application/json" + responseSchema (lowercase
    JSON-Schema types). `additionalProperties` is stripped — Gemini rejects it.
  - temperature 0 for repeatability.

Verified shape (probe, 2026-06-05): {"sentiment":"positive"} round-tripped on gemini-2.5-flash.
"""

import os
import json
import time
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from dotenv import load_dotenv

load_dotenv(override=True)  # project .env wins over an empty/shadowing shell var

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEM_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Gemini Flash pricing is well under Haiku; a comment classification is a few hundred
# tokens in + tens out. This is a rough per-comment figure for the cost line only.
APPROX_COST_PER_COMMENT = 0.00018


def check_config():
    if not GEMINI_API_KEY:
        print("ERROR: Missing GEMINI_API_KEY in .env.")
        raise SystemExit(1)


def _clean_schema(node):
    """Return a copy of the JSON schema that Gemini's responseSchema accepts.
    Gemini supports type/properties/enum/items/required but rejects additionalProperties."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if k != "additionalProperties"}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


def _content(text: str, video_title: str) -> str:
    """Mirror 02_classify._build_request: give the model the video as context, clearly
    separated, so it classifies the COMMENT not the title."""
    if video_title:
        return f'Video this comment is under: "{video_title}"\n\nComment:\n{text}'
    return text


def _one(key: str, item: dict, system_prompt: str, schema: dict, model_id: str,
         sess: requests.Session, max_retries: int = 5) -> tuple[str, dict]:
    url = f"{GEM_BASE}/{model_id}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": _content(item["text"], item.get("video_title", ""))}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": schema,
            "temperature": 0,
        },
    }
    headers = {"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"}
    backoff = 2.0
    for attempt in range(max_retries):
        try:
            r = sess.post(url, headers=headers, json=body, timeout=60)
            if r.status_code == 200:
                data = r.json()
                cands = data.get("candidates") or []
                if not cands:
                    return key, {"_error": "no_candidates", "detail": json.dumps(data)[:300]}
                fr = cands[0].get("finishReason")
                parts = cands[0].get("content", {}).get("parts") or []
                txt = "".join(p.get("text", "") for p in parts)
                if not txt:
                    return key, {"_error": f"empty_text:{fr}", "detail": json.dumps(cands[0])[:300]}
                try:
                    return key, {"labels": json.loads(txt), "raw": txt}
                except json.JSONDecodeError:
                    return key, {"_error": "unparseable_json", "raw": txt}
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(backoff); backoff = min(backoff * 2, 30); continue
            return key, {"_error": f"http_{r.status_code}", "detail": r.text[:300]}
        except requests.RequestException as e:
            time.sleep(backoff); backoff = min(backoff * 2, 30)
            last = str(e)
    return key, {"_error": "exhausted_retries", "detail": last if 'last' in dir() else "rate/5xx"}


def classify(todo: dict, system_prompt: str, schema: dict, model_id: str,
             max_workers: int = 8, on_result=None) -> dict[str, dict]:
    """todo: {key: {"text","video_title"}} -> {key: {"labels":...,"raw":...} | {"_error":...}}.
    Same return shape as 02_classify._collect_results, so callers cache/join unchanged.

    on_result(key, entry): optional callback fired as EACH result lands — pass a cache-writer
    so a long run is durable/resumable (results survive an interruption mid-batch)."""
    check_config()
    schema = _clean_schema(schema)
    results: dict[str, dict] = {}
    total = len(todo)
    done = 0
    with requests.Session() as sess, ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(_one, k, v, system_prompt, schema, model_id, sess): k
                for k, v in todo.items()}
        for fut in as_completed(futs):
            key, entry = fut.result()
            results[key] = entry
            if on_result is not None:
                on_result(key, entry)
            done += 1
            if done % 100 == 0 or done == total:
                errs = sum(1 for e in results.values() if "_error" in e)
                print(f"    gemini {done}/{total} done ({errs} errored)...")
    return results
