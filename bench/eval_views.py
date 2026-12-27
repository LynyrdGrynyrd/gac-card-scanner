"""Score a local collection of reference images and their matching camera views.

See bench/README.md for the manifest. No network, no per-card values in the output.
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import eval_bench as ev

FIELDS = {"name", "company", "title", "department", "address", "emails", "phones", "website"}


def key(field, value):
    if field == "phones":
        return ev.ph_key(value)
    if field == "emails":
        return value.strip().casefold()
    if field == "website":
        # Preserve separators. www.a-b.com and www.ab.com can be unrelated.
        site = re.sub(r"^(?:https?://)?(?:www\.)?", "", value.strip(), flags=re.I)
        host, slash, path = site.rstrip("/").partition("/")
        return host.casefold() + slash + path
    return ev.n(value)


def values(fields):
    return {
        "name": [" ".join(fields.get(k) or "" for k in ("first_name", "last_name"))],
        "company": [fields.get("company")],
        "title": [fields.get("title")],
        "department": [fields.get("department")],
        "address": [fields.get("address"), fields.get("other_address")],
        "emails": fields.get("emails") or [],
        "phones": [p["number"] for p in fields.get("phones") or []],
        "website": [fields.get("website")],
    }


def cases(manifest):
    """Reject incomplete, duplicate and escaping inputs before starting any OCR."""
    base = manifest.resolve().parent
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty list of cards")
    seen = set()
    checked = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != {"expected", "reference", "views"}:
            raise ValueError(f"Card {i} needs expected, reference and views")
        labels = row["expected"]
        if not isinstance(labels, dict) or not labels or not set(labels) <= FIELDS:
            raise ValueError(f"Invalid fields on card {i}")
        expected = {}
        for k, items in labels.items():
            if not isinstance(items, list) or any(not isinstance(t, str) or not t.strip() for t in items):
                raise ValueError(f"Card {i} needs a list of nonempty strings for {k}")
            if any(not ev.dig(t) if k == "phones" else not key(k, t) for t in items):
                raise ValueError(f"Empty normalized value on card {i}")
            expected[k] = Counter(key(k, t) for t in items)
        if not isinstance(row["views"], list) or not row["views"]:
            raise ValueError(f"Missing paired views on card {i}")
        files = []
        for name in [row["reference"], *row["views"]]:
            if not isinstance(name, str) or Path(name).is_absolute():
                raise ValueError(f"Expected a relative image path on card {i}")
            p = (base / name).resolve()
            if not p.is_relative_to(base) or not p.is_file():
                raise ValueError(f"Missing or out-of-folder image on card {i}")
            digest = hashlib.sha256(p.read_bytes()).digest()
            if digest in seen:
                raise ValueError(f"Repeated image on card {i}")
            seen.add(digest)
            files.append(p)
        checked.append((expected, files))
    return checked


def _compare_three(summary, expected, photos):
    """Would asking for two more photos help? Never let blanks erase a reading."""
    summary["cards"] += 1
    first_ok = vote_ok = True
    for k, truth in expected.items():
        first, second, third = photos[k]
        # Only the other two agreeing can change the first photo's result.
        vote = second if second and second == third else first
        before, after = first == truth, vote == truth
        first_ok &= before
        vote_ok &= after
        summary["fields"][k].update(
            labeled=1,
            first=int(before),
            vote=int(after),
            changed=int(vote != first),
            fixed=int(after and not before),
            broken=int(before and not after),
            new_wrong=int(vote != first and not after),
        )
    summary["whole_first"] += int(first_ok)
    summary["whole_vote"] += int(vote_ok)


def score(rows, scan):
    """Count exact field lists, individual matches and changes from each card's own reference."""
    totals = {kind: defaultdict(Counter) for kind in ("reference", "photos")}
    study = dict(cards=0, whole_first=0, whole_vote=0, fields=defaultdict(Counter))
    for expected, files in rows:
        photos = defaultdict(list)
        reference = {}
        for pos, file in enumerate(files):
            f = scan(file.read_bytes(), use_vlm=False)["fields"]
            got = values(f)
            for k, truth in expected.items():
                found = Counter(key(k, v) for v in got[k] if v and v.strip())
                if 1 <= pos <= 3:
                    photos[k].append(found)
                c = totals["photos" if pos else "reference"][k]
                if not truth:
                    c["absent"] += 1
                    c["false_fill"] += int(bool(found))
                    continue
                exact = found == truth
                c["labeled"] += 1
                c["exact"] += int(exact)
                c["expected_items"] += truth.total()
                c["recovered_items"] += (truth & found).total()
                if pos == 0:
                    reference[k] = exact
                else:
                    c["lost"] += int(reference[k] and not exact)
                    c["gained"] += int(not reference[k] and exact)
        if len(files) >= 4:
            _compare_three(study, expected, photos)
    return dict(cards=len(rows), photo_count=sum(len(paths) - 1 for _, paths in rows), three_photos=study, **totals)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    args = p.parse_args()
    try:
        rows = cases(args.manifest)
    except (OSError, UnicodeError, json.JSONDecodeError):
        p.error("Cannot read the manifest or an image")
    except ValueError as exc:
        p.error(str(exc))
    from app.pipeline import scan

    try:
        result = score(rows, scan)
    except Exception:
        # Keep exceptions from exposing a local filename or a reader's text.
        p.error("A scan failed. No partial result was reported.")
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
