"""
07_export_for_chat — dump the still-unlabelled comments into chat-ready batches.

Why: when the paid classifier APIs are unavailable, we tag comments *in a chat* instead.
This writes the comments that still need a label (new + previously-errored) as:
  - derived/to_classify.json     : the canonical work-list [{id, video_id, text, video_title}]
  - derived/chat_batches/NN.md   : paste-ready chunks (instructions + numbered comments),
                                   one file per batch, sized so each pastes into one message.
A chat returns a JSON array of {id, creator_sentiment, subject_sentiment, tags, priority,
confidence}; scripts/08_import_chat_labels.py merges those back by id.

Run:  python scripts/07_export_for_chat.py face-studio [batch_size]
"""

import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, load_prompt, load_script  # noqa: E402
_c2 = load_script("02_classify")


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else "face-studio"
    batch_size = int(sys.argv[2]) if len(sys.argv) > 2 else 150
    cfg = load_client(slug)
    prompt_version = cfg["classify"]["prompt_version"]

    # Same sync as 02b: raw is the source of record; keep comments that already have a label.
    raw = _c2.load_raw(slug)
    path = os.path.join(data_dir(slug, "derived"), "classified.json")
    existing = json.load(open(path)) if os.path.exists(path) else []
    labelled = {(r.get("video_id"), r.get("text")) for r in existing if r.get("classification")}
    titles = {k: v for k, v in cfg.get("video_titles", {}).items() if not k.startswith("_")}

    todo = []
    for c in raw:
        if (c.get("video_id"), c.get("text")) not in labelled:
            todo.append({"id": len(todo),
                         "video_id": c["video_id"],
                         "text": c["text"],
                         "video_title": titles.get(c.get("video_id", ""), "")})

    deriv = data_dir(slug, "derived")
    with open(os.path.join(deriv, "to_classify.json"), "w") as f:
        json.dump(todo, f, ensure_ascii=False, indent=1)
    print(f"{len(todo)} comments need a label -> derived/to_classify.json")
    if not todo:
        print("Nothing to export — every comment already has a label.")
        return

    # The taxonomy block to paste at the top of each batch (the enum the chat must use).
    system_prompt, schema = load_prompt(prompt_version)
    enums = {k: v.get("enum") for k, v in schema["properties"].items() if v.get("enum")}
    tag_enum = schema["properties"]["tags"]["items"]["enum"]
    instr = (
        "Classify each comment below for the Face Studio (Russian face-yoga) channel. "
        "Return ONLY a JSON array, one object per comment, each:\n"
        '{"id":<int>, "creator_sentiment":one of '
        + json.dumps(enums["creator_sentiment"]) + ', "subject_sentiment":one of '
        + json.dumps(enums["subject_sentiment"]) + ', "tags":[subset of '
        + json.dumps(tag_enum) + '], "priority":one of '
        + json.dumps(enums["priority"]) + ', "confidence":one of '
        + json.dumps(enums["confidence"]) + "}\n"
        "creator_sentiment = feeling toward the creator/video. subject_sentiment = feeling about "
        "their own ageing/looks (not-expressed if none). Do NOT translate the comments.\n"
    )

    batch_dir = os.path.join(deriv, "chat_batches")
    os.makedirs(batch_dir, exist_ok=True)
    for old in os.listdir(batch_dir):
        os.remove(os.path.join(batch_dir, old))
    n_batches = (len(todo) + batch_size - 1) // batch_size
    for b in range(n_batches):
        chunk = todo[b * batch_size:(b + 1) * batch_size]
        lines = [instr, f"\n--- BATCH {b+1}/{n_batches} ({len(chunk)} comments) ---\n"]
        for c in chunk:
            ctx = f"  [video: {c['video_title']}]" if c["video_title"] else ""
            lines.append(f'{c["id"]}: {c["text"]}{ctx}')
        with open(os.path.join(batch_dir, f"{b+1:02d}.md"), "w") as f:
            f.write("\n".join(lines))
    print(f"wrote {n_batches} paste-ready batch file(s) of <= {batch_size} comments -> derived/chat_batches/")
    print("Each batch: paste into a chat, collect the JSON array it returns, save them, then run 08_import_chat_labels.py")


if __name__ == "__main__":
    main()
