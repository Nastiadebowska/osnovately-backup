"""
09_export_subgroups_for_chat — chat-ready batches for the PASS-2 sub-grouping.

The pass-1 tags tell us a comment is a question / names a body area; pass-2 assigns the
SUBTYPE (which kind of question, which body area). When the paid classifier is unavailable
we do this in chat, same as 07/08 for pass-1.

Writes:
  derived/to_subclassify.json          : [{id, group:'question'|'body', text}]
  derived/subgroup_batches/q##.md,b##.md : paste-ready chunks, enum embedded per group

A chat returns [{id, subtype}]; scripts/10_import_subgroup_labels.py merges into subgroups.json.
Run: python scripts/09_export_subgroups_for_chat.py face-studio [batch_size]
"""

import os
import re
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir  # noqa: E402

GROUPS = [
    {"key": "question", "tag": "question_or_request", "prompt": "subclassify_question_v1", "prefix": "q"},
    {"key": "body", "tag": "body_concern_mention", "prompt": "subclassify_body_v1", "prefix": "b"},
]


def enum_of(prompt_version: str) -> list:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "prompts", f"{prompt_version}.md")
    blocks = re.findall(r"```(\w*)\n(.*?)```", open(path).read(), re.DOTALL)
    schema = next((json.loads(b) for l, b in blocks if l == "json"), None)
    return schema["properties"]["subtype"]["enum"]


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    batch_size = int(sys.argv[2]) if len(sys.argv) > 2 else 150
    cfg = load_client(slug)
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}

    cl = json.load(open(os.path.join(data_dir(slug, "derived"), "classified.json")))
    ok = [r for r in cl if r.get("classification")]

    deriv = data_dir(slug, "derived")
    batch_dir = os.path.join(deriv, "subgroup_batches")
    os.makedirs(batch_dir, exist_ok=True)
    for old in os.listdir(batch_dir):
        os.remove(os.path.join(batch_dir, old))

    todo = []
    for g in GROUPS:
        subset = [r for r in ok if g["tag"] in (r["classification"].get("tags") or [])]
        enum = enum_of(g["prompt"])
        instr = (f"For each Russian face-yoga comment below (all are '{g['tag']}'), pick the single best "
                 f"SUBTYPE from: {json.dumps(enum)}.\n"
                 "Return ONLY a JSON array of {\"id\":<int>,\"subtype\":<one value>}. Do NOT translate.\n")
        start = len(todo)
        for r in subset:
            todo.append({"id": len(todo), "group": g["key"], "text": r["text"]})
        items = todo[start:]
        n_batches = (len(items) + batch_size - 1) // batch_size
        for b in range(n_batches):
            chunk = items[b * batch_size:(b + 1) * batch_size]
            lines = [instr, f"\n--- {g['key'].upper()} BATCH {b+1}/{n_batches} ---\n"]
            for c in chunk:
                vt = titles.get(next((r["video_id"] for r in subset if r["text"] == c["text"]), ""), "")
                lines.append(f'{c["id"]}: {c["text"]}' + (f'  [video: {vt}]' if vt else ''))
            with open(os.path.join(batch_dir, f"{g['prefix']}{b+1:02d}.md"), "w") as f:
                f.write("\n".join(lines))
        print(f"{g['key']}: {len(items)} comments -> {n_batches} batch file(s) ({g['prefix']}##.md)")

    json.dump(todo, open(os.path.join(deriv, "to_subclassify.json"), "w"), ensure_ascii=False, indent=1)
    print(f"total {len(todo)} comments -> derived/to_subclassify.json")


if __name__ == "__main__":
    main()
