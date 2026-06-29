"""
08_import_chat_labels — merge chat-produced labels back into classified.json.

Pairs with 07_export_for_chat.py. Takes the JSON array(s) a chat returned (objects keyed
by the `id` from to_classify.json) and writes the labels onto the matching comments.

Accepts a file OR a directory of files. Each file may be a raw JSON array, or contain one
(we extract the first [...] block, so ```json fences / surrounding prose are tolerated).

Run:  python scripts/08_import_chat_labels.py face-studio <results_file_or_dir>
Then: python scripts/05_subclassify.py face-studio   (sub-groups, also chat/Gemini)
      python scripts/04_build_data.py face-studio     (rebuild + bake)
"""

import os
import re
import sys
import json
import glob

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir, load_script  # noqa: E402
_c2 = load_script("02_classify")

REQUIRED = ("creator_sentiment", "subject_sentiment", "tags", "priority", "confidence")


def extract_arrays(text: str) -> list:
    """Pull every JSON array of objects out of a blob (tolerate fences / prose / multiple)."""
    out = []
    for m in re.finditer(r"\[\s*\{.*?\}\s*\]", text, re.DOTALL):
        try:
            out.extend(json.loads(m.group(0)))
        except json.JSONDecodeError:
            pass
    return out


def main():
    if len(sys.argv) < 3:
        print("Usage: python scripts/08_import_chat_labels.py <slug> <results_file_or_dir>")
        sys.exit(1)
    slug, src = sys.argv[1], sys.argv[2]
    cfg = load_client(slug)

    todo_path = os.path.join(data_dir(slug, "derived"), "to_classify.json")
    if not os.path.exists(todo_path):
        print("ERROR: derived/to_classify.json missing — run 07_export_for_chat.py first.")
        sys.exit(1)
    todo = {c["id"]: c for c in json.load(open(todo_path))}

    files = sorted(glob.glob(os.path.join(src, "*"))) if os.path.isdir(src) else [src]
    labels_by_id = {}
    for fp in files:
        try:
            labels_by_id_count_before = len(labels_by_id)
            for obj in extract_arrays(open(fp, encoding="utf-8").read()):
                if isinstance(obj, dict) and "id" in obj and all(k in obj for k in REQUIRED):
                    labels_by_id[int(obj["id"])] = {k: obj[k] for k in REQUIRED}
            print(f"  {os.path.basename(fp)}: +{len(labels_by_id) - labels_by_id_count_before} labels")
        except Exception as e:
            print(f"  ! {fp}: {type(e).__name__} {e}")

    print(f"parsed {len(labels_by_id)} labels for {len(todo)} pending comments")
    if not labels_by_id:
        print("No labels parsed — nothing imported.")
        return

    # Sync raw -> classified.json preserving existing labels (same as 02b), then apply.
    raw = _c2.load_raw(slug)
    path = os.path.join(data_dir(slug, "derived"), "classified.json")
    existing = json.load(open(path)) if os.path.exists(path) else []
    kept = {(r.get("video_id"), r.get("text")): r for r in existing if r.get("classification")}
    # id -> the labels we just parsed, mapped to (video_id, text)
    new_by_vt = {}
    for cid, lab in labels_by_id.items():
        c = todo.get(cid)
        if c:
            new_by_vt[(c["video_id"], c["text"])] = lab

    records, applied = [], 0
    for c in raw:
        vt = (c.get("video_id"), c.get("text"))
        if vt in kept:
            records.append(kept[vt])
        elif vt in new_by_vt:
            records.append({**c, "classification": new_by_vt[vt],
                            "_classification_error": None, "_classifier": "chat"})
            applied += 1
        else:
            records.append({**c, "classification": None})
    with open(path, "w") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    still = sum(1 for r in records if not r.get("classification"))
    print(f"Applied {applied} chat labels -> {path}")
    print(f"  total records: {len(records)} | still unlabelled: {still}")


if __name__ == "__main__":
    main()
