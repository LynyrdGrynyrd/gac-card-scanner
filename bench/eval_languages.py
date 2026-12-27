"""Measure proposed Japanese or Korean values in a private family-name-first paired manifest."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import multilingual
from bench import eval_views

FIELDS = {"name", "title", "company", "department", "address"}


def score(rows, language):
    """Score supported fields only. A withheld proposal is a blank prediction."""
    subset = []
    for expected, files in rows:
        labels = {k: v for k, v in expected.items() if k in FIELDS}
        if not labels:
            raise ValueError("Each card needs at least one label for the selected language reader.")
        subset.append((labels, files))

    def read(data, *, use_vlm):
        fields = {item["field"]: item["value"] for item in multilingual.suggest(data, language)}
        # eval_views joins first_name then last_name. The native answer key
        # prints family then given name. Only change this scoring copy.
        fields["first_name"], fields["last_name"] = fields.get("last_name"), fields.get("first_name")
        return {"fields": fields}

    return eval_views.score(subset, read)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=("jpn", "kor"))
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    if args.language not in multilingual.languages():
        parser.error("Install the selected pack before running this benchmark.")
    try:
        rows = eval_views.cases(args.manifest)
        result = score(rows, args.language)
    except (OSError, ValueError, RuntimeError):
        parser.error("Check the manifest, photos and local language reader. No partial scores were reported.")
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
