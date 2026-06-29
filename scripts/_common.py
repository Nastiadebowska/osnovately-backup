"""
Shared helpers for the comment-analytics pipeline.

Tiny on purpose: client-config loading, data-path resolution, and the pseudonymisation
rule live here so every numbered script (00..04) agrees on them. Nothing here calls an API.
"""

import os
import re
import sys
import json
import hashlib
import importlib.util

# ── Paths ────────────────────────────────────────────────────────────────────

# project root = parent of this scripts/ dir
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def project_path(*parts: str) -> str:
    return os.path.join(ROOT, *parts)


def load_script(name: str):
    """Import a sibling numbered script (e.g. '01_collect') whose name starts with a
    digit and so can't be imported normally. Used by 00_preflight to reuse logic."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(name.replace("0", "x"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_client(slug: str) -> dict:
    """Load clients/<slug>/config.json, or exit with a clear message."""
    path = project_path("clients", slug, "config.json")
    if not os.path.exists(path):
        print(f"ERROR: no client config at {path}")
        print(f"Create it (copy clients/coin-bureau/config.json) and try again.")
        sys.exit(1)
    with open(path) as f:
        return json.load(f)


def data_dir(slug: str, kind: str) -> str:
    """Resolve (and create) data/<slug>/<raw|cache|derived>."""
    assert kind in ("raw", "cache", "derived", "heatmap"), f"bad data kind: {kind}"
    d = project_path("data", slug, kind)
    os.makedirs(d, exist_ok=True)
    return d


# ── Pseudonymisation (applied at ingestion, in 01_collect) ───────────────────

# Fields we KEEP from a raw comment. Everything else — author display name, author
# channel id/url, profile image — is dropped at ingestion and never written to disk.
KEEP_FIELDS = ("text", "likes", "published_at", "video_id", "language")


def pseudonymise(raw_snippet: dict, video_id: str) -> dict:
    """Map a YouTube topLevelComment snippet to the write-once record we store.

    Author identity is intentionally NOT carried over. We keep only what the
    dashboard needs. See PRD: pseudonymous always.
    """
    return {
        "text": raw_snippet.get("textOriginal", ""),
        "likes": raw_snippet.get("likeCount", 0),
        "published_at": raw_snippet.get("publishedAt", ""),
        "video_id": video_id,
        # YouTube does not return a language tag per comment; left blank, detected later if needed.
        "language": "",
    }


# ── Prompt + schema loading ──────────────────────────────────────────────────

def load_prompt(prompt_version: str) -> tuple[str, dict]:
    """Parse prompts/<version>.md and return (system_prompt, json_schema).

    The .md is the single human-editable source of truth. We extract two fenced
    blocks deterministically: the first plain ``` block is the verbatim system
    prompt; the ```json block containing "priority" is the structured-output schema.
    ("priority" is present in every taxonomy version — v1's single-axis "sentiment"
    and v2's two-axis "creator_sentiment"/"economy_sentiment" — so it's the stable
    anchor for finding the schema regardless of which sentiment shape the version uses.)
    """
    path = project_path("prompts", f"{prompt_version}.md")
    if not os.path.exists(path):
        print(f"ERROR: no prompt file at {path}")
        sys.exit(1)
    text = open(path).read()
    blocks = re.findall(r"```(\w*)\n(.*?)```", text, re.DOTALL)

    system_prompt = None
    schema = None
    for lang, body in blocks:
        if lang == "" and system_prompt is None:
            system_prompt = body.strip()
        elif lang == "json" and '"priority"' in body and schema is None:
            schema = json.loads(body)
    if not system_prompt or not schema:
        print(f"ERROR: could not parse system prompt + schema from {path}")
        sys.exit(1)
    return system_prompt, schema


# ── Content-hash cache key ───────────────────────────────────────────────────

def cache_key(text: str, prompt_version: str, model_id: str) -> str:
    """Stable key for a classification result. Changing the prompt version or the
    model invalidates the cache (correctly), so re-runs after a bump aren't free."""
    h = hashlib.sha256()
    h.update(text.encode("utf-8"))
    h.update(b"\x00")
    h.update(prompt_version.encode("utf-8"))
    h.update(b"\x00")
    h.update(model_id.encode("utf-8"))
    return h.hexdigest()
