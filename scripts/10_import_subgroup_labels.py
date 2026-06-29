"""
10_import_subgroup_labels — merge chat-produced SUBTYPES into subgroups.json.

Pairs with 09_export_subgroups_for_chat.py. Reads [{id, subtype}] arrays (file or dir),
maps id -> (group, text) via to_subclassify.json, and writes subgroups.json keyed by
text_key(text) -> {question_subtype | body_subtype}. Existing entries are preserved/merged.

Run:  python scripts/10_import_subgroup_labels.py face-studio <results_file_or_dir>
Then: python scripts/04_build_data.py face-studio
"""

import os
import re
import sys
import json
import glob
import hashlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_client, data_dir  # noqa: E402


def text_key(text: str) -> str:
    """Must match 04_build_data/05_subclassify: sha256 of the comment text."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


FIELD = {"question": "question_subtype", "body": "body_subtype"}


def extract_arrays(text: str) -> list:
    out = []
    for m in re.finditer(r"\[\s*\{.*?\}\s*\]", text, re.DOTALL):
        try:
            out.extend(json.loads(m.group(0)))
        except json.JSONDecodeError:
            pass
    return out


def main():
    if len(sys.argv) < 3:
        print("Usage: python scripts/10_import_subgroup_labels.py <slug> <results_file_or_dir>")
        sys.exit(1)
    slug, src = sys.argv[1], sys.argv[2]
    load_client(slug)
    deriv = data_dir(slug, "derived")

    todo = {c["id"]: c for c in json.load(open(os.path.join(deriv, "to_subclassify.json")))}

    files = sorted(glob.glob(os.path.join(src, "*"))) if os.path.isdir(src) else [src]
    sub_by_id = {}
    for fp in files:
        before = len(sub_by_id)
        for obj in extract_arrays(open(fp, encoding="utf-8").read()):
            if isinstance(obj, dict) and "id" in obj and obj.get("subtype"):
                sub_by_id[int(obj["id"])] = obj["subtype"]
        print(f"  {os.path.basename(fp)}: +{len(sub_by_id) - before}")
    print(f"parsed {len(sub_by_id)} subtypes for {len(todo)} pending")

    sub_path = os.path.join(deriv, "subgroups.json")
    merged = json.load(open(sub_path)) if os.path.exists(sub_path) else {}
    applied = 0
    for cid, st in sub_by_id.items():
        c = todo.get(cid)
        if not c:
            continue
        merged.setdefault(text_key(c["text"]), {})[FIELD[c["group"]]] = st
        applied += 1
    json.dump(merged, open(sub_path, "w"), ensure_ascii=False, indent=2)
    print(f"Applied {applied} subtypes -> {sub_path} ({len(merged)} comments with >=1 subtype)")


if __name__ == "__main__":
    main()
