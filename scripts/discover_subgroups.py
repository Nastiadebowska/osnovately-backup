"""
discover_subgroups — READ-ONLY data-grounded discovery of sub-buckets.

Step 1 of the Face Studio depth upgrade (Appendix C). This script does NOT classify or
write any data file. It reads the already-classified comments, pulls the two subsets we
want to break down (question_or_request, body_concern_mention), and asks Claude to PROPOSE
a closed set of sub-buckets grounded in the ACTUAL comment text. It prints the proposals
for Nastia to approve. Only after approval do we hand-lock the enums into pass-2 prompts.

Why a separate discovery pass: the sub-buckets should match what the audience actually
says, not what we guessed. Claude reads real comments and clusters them; we keep the
human in the loop on the taxonomy before spending anything on re-classification.

Usage: python3 scripts/discover_subgroups.py <slug>      (default slug: face-studio)
Cost: one short Anthropic call per group (~2 calls). Negligible.
"""

import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(override=True)

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
# Discovery is a reasoning/clustering task — use the stronger model, not the cheap
# classifier. Falls back to haiku if this id isn't callable on the account.
PRIMARY_MODEL = "claude-sonnet-4-5"
FALLBACK_MODEL = "claude-haiku-4-5"

# The two pass-1 tags we want to break down, with the human framing for each.
GROUPS = {
    "question_or_request": {
        "label": "Questions & requests",
        "ask": ("Cluster these into the distinct KINDS of question/request the viewer is "
                "making — e.g. how-often / how-long / can-I-do-this-with-condition-X / "
                "where-is-the-full-video / which-product-or-supplement / "
                "technique-clarification / request-a-topic. Group by the SHAPE of the ask, "
                "not the body part."),
    },
    "body_concern_mention": {
        "label": "Body concerns",
        "ask": ("Cluster these by the specific BODY PART or concern the viewer names — "
                "e.g. belly, double-chin, jowls, neck, eyes/eyelids, posture, cellulite, "
                "arms, face-oval, nasolabial-folds. One bucket per distinct concern that "
                "actually shows up in the data."),
    },
}


def clip(t: str, n: int = 220) -> str:
    return " ".join((t or "").split())[:n]


def discover(group_tag: str, ask: str, comments: list[str], model: str) -> tuple[str, str]:
    """Ask the model to propose sub-buckets from real comments. Returns (model_used, text)."""
    import anthropic
    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

    numbered = "\n".join(f"{i+1}. {c}" for i, c in enumerate(comments))
    system = (
        "You are a taxonomy designer for a creator-analytics tool. You will read a set of "
        "real YouTube comments (mostly Russian) that were ALL tagged with the same label, "
        "and propose a small CLOSED set of mutually-exclusive sub-buckets that describe how "
        "they actually divide up. Base buckets ONLY on what appears in the data — do not "
        "invent buckets nothing maps to. Aim for 5–9 buckets plus an 'other' catch-all. "
        "Each bucket must be distinct and a human could label a new comment into exactly one."
    )
    user = (
        f"These {len(comments)} comments were all tagged `{group_tag}`.\n\n{ask}\n\n"
        "Return ONLY a JSON object of this shape (no prose):\n"
        '{ "buckets": [ { "key": "snake_case_key", "label_en": "...", "label_ru": "...", '
        '"definition": "one line", "approx_count": <int estimate over this sample>, '
        '"examples": ["short real quote", "short real quote"] } ] }\n\n'
        f"Comments:\n{numbered}"
    )
    try:
        msg = client.messages.create(
            model=model, max_tokens=2000, system=system,
            messages=[{"role": "user", "content": user}],
        )
        return model, msg.content[0].text
    except Exception as e:
        if model != FALLBACK_MODEL:
            print(f"  ({model} unavailable: {str(e)[:80]} — retrying with {FALLBACK_MODEL})")
            return discover(group_tag, ask, comments, FALLBACK_MODEL)
        raise


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    if not ANTHROPIC_API_KEY:
        print("ERROR: ANTHROPIC_API_KEY missing from .env")
        sys.exit(1)

    cfg = load_client(slug)
    path = os.path.join(data_dir(slug, "derived"), "classified.json")
    rows = json.load(open(path))
    ok = [r for r in rows if r.get("classification")]
    print(f"{cfg['display_name']}: {len(ok)} classified comments\n")

    for tag, meta in GROUPS.items():
        subset = [clip(r["text"]) for r in ok
                  if tag in (r["classification"].get("tags") or [])]
        subset = [c for c in subset if c]
        print("=" * 76)
        print(f"GROUP: {meta['label']}  (tag `{tag}`)  —  {len(subset)} comments")
        print("=" * 76)
        if not subset:
            print("  (none found — skipping)\n")
            continue
        model_used, text = discover(tag, meta["ask"], subset, PRIMARY_MODEL)
        print(f"  proposed by: {model_used}\n")
        # Pretty-print the JSON if it parses; otherwise show raw.
        try:
            data = json.loads(text)
            for b in data.get("buckets", []):
                print(f"  • {b['key']}  (~{b.get('approx_count','?')})")
                print(f"      EN: {b['label_en']}   RU: {b['label_ru']}")
                print(f"      {b['definition']}")
                for ex in b.get("examples", [])[:2]:
                    print(f"        – {clip(ex,90)}")
                print()
        except json.JSONDecodeError:
            print(text)
        print()


if __name__ == "__main__":
    main()
