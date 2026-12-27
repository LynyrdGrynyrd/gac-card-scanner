"""Benchmark: per-field + per-category accuracy.
Usage: python bench/eval_bench.py [gt.json img_dir] [--show] [--only=FILE] [--vlm|--vlm-live|--plan-ai] [--totals [--details FILE]]
       [--min-printed COUNT] [--min-cards COUNT] [--max-unmarked COUNT] [--min FIELD=COUNT ...] [--min-overall PCT]
(no paths: tests/synth2_gt.json tests/synth2). Exit code 1 when a limit is not met, 2 when no card could be scored.
2026-12: the table at the end counts only values PRINTED on the card, because a field that is empty on the card gave a point
for reading nothing (an empty result scored 45 of 480). --totals prints that table and nothing from the cards.
Audit 2026-10 (F12): Unicode-aware text comparison (different Japanese names no longer both normalise to ""), phones compared on all
digits (a 10-digit US number equals its +1 form; other country codes must match), emails exact (case-insensitive), list fields matched
one-to-one, and photos missing from img_dir are counted and reported instead of silently skipped."""

import argparse, json, os, re, sys, time, unicodedata
from itertools import permutations
from math import ceil
from statistics import median

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
FIELDS = [
    "first_name",
    "last_name",
    "title",
    "company",
    "department",
    "emails",
    "phones",
    "phone_types",
    "website",
    "address",
]
# the values a reviewer checks: a phone counts once, right when its number and type are ("phone_types" repeats every wrong phone)
VALUES = [k for k in FIELDS if k != "phone_types"]
CONTACT = ("first_name", "last_name", "emails", "phones")


def n(s):
    s = unicodedata.normalize("NFKC", s or "").casefold()
    s = s.replace("https://", "").replace("http://", "").replace("www.", "")
    return "".join(ch for ch in s if ch.isalnum())


def dig(s):
    return re.sub(r"\D", "", s or "")


def ph_key(s):
    """(national digits, extension): '+1 330-555-0101' == '330.555.0101'; '+44 …' != '+49 …'"""
    m = re.match(r"(.*?)\s*(?:ext\.?|x|#)\s*(\d+)\s*$", s or "", re.I)
    main, ext = (m.group(1), m.group(2)) if m and len(dig(m.group(1))) >= 7 else (s or "", "")
    d = dig(main)
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d, ext


def ph_eq(a, b):
    ka, kb = ph_key(a), ph_key(b)
    return len(ka[0]) >= 5 and ka == kb


def em_eq(a, b):
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def one_to_one(gl, fl, eq):
    """every expected item matched to its own found item, nothing extra"""
    if len(gl) != len(fl):
        return False
    if len(fl) <= 7:
        return any(all(eq(x, y) for x, y in zip(gl, p, strict=True)) for p in permutations(fl))
    left = list(fl)
    for x in gl:
        y = next((y for y in left if eq(x, y)), None)
        if y is None:
            return False
        left.remove(y)
    return True


def compare(f, g):
    r = {}
    for k in ["first_name", "last_name", "title", "company", "department", "website", "address"]:
        r[k] = n(f.get(k)) == n(g.get(k, ""))
    r["emails"] = one_to_one(g.get("emails", []), f.get("emails") or [], em_eq)
    gp, fp = g.get("phones", []), f.get("phones") or []
    r["phones"] = one_to_one(gp, fp, lambda x, y: ph_eq(x["number"], y["number"]))
    r["phone_types"] = r["phones"] and one_to_one(
        gp, fp, lambda x, y: ph_eq(x["number"], y["number"]) and x["type"] == y["type"]
    )
    return r


def judge(f, g):
    """{field: "right", "blank" or "wrong"} for the values printed on the card, "extra" for a value that is not on it"""
    r = compare(f, g)
    r["phones"] = r.pop("phone_types")
    out = {}
    for k in VALUES:
        if g.get(k):
            out[k] = "right" if r[k] else "wrong" if f.get(k) else "blank"
        elif f.get(k):
            out[k] = "extra"
    return out


def marked(f):
    """The fields the review page marks: a yellow "Check", or a red problem that blocks approval"""
    from app.ui import hard_errors, low_fields, validate

    # what the AI changed gets a Check however sure it was; the app keeps that as the field's source ("ai"), merge as vlm_fields
    ai = {"phones" if k == "phone_types" else k: "ai" for k in f.get("vlm_fields") or {}}
    out = set(low_fields(f, ai)) | set(hard_errors(f)) | set(validate(f))
    return out | ({"first_name", "last_name"} if "name" in out else set())


def would_check(f, marks):
    """One candidate policy for non-QR cards. Only use signals present before seeing the answers or AI."""
    return (
        (f.get("photo") or {}).get("note") == "clipped"
        or "card" in marks
        or any(k in marks or not f.get(k) for k in CONTACT)
    )


class AIPlan:
    """Only count eligible cards. Never keep a reading, picture or answer here."""

    def __init__(self):
        self.calls = self.skips = self.wrong_contacts = self.unmarked = 0

    def add(self, check, contact_ok, unmarked):
        if check:
            self.calls += 1
        else:
            self.skips += 1
            self.wrong_contacts += not contact_ok
            self.unmarked += unmarked

    def report(self):
        print("\nSelective AI simulation. Check missing or flagged contact details, clipped photos and card errors.")
        eligible = self.calls + self.skips
        if not eligible:
            print("No eligible non-QR cards")
            return
        print(f"Would call AI {self.calls}   Would avoid {self.skips} of {eligible} calls on eligible cards")
        if self.skips:
            print(
                f"On cards that would skip AI   Incorrect contacts {self.wrong_contacts}   "
                f"Unmarked wrong or extra values {self.unmarked}"
            )


def main(argv=None):
    ap = argparse.ArgumentParser(description="per-field accuracy of pipeline.scan against a ground-truth JSON")
    ap.add_argument("gt", nargs="?", default=os.path.join(ROOT, "tests", "synth2_gt.json"))
    ap.add_argument("img_dir", nargs="?", default=os.path.join(ROOT, "tests", "synth2"))
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--vlm", action="store_true")
    ap.add_argument("--vlm-live", action="store_true")
    ap.add_argument(
        "--plan-ai", action="store_true", help="estimate which cards would get AI from OCR only, totals only"
    )
    ap.add_argument(
        "--min", action="append", default=[], metavar="FIELD=COUNT", help="fail when FIELD has fewer correct cards"
    )
    ap.add_argument("--min-overall", type=float, metavar="PCT", help="fail when overall accuracy is below PCT percent")
    ap.add_argument("--min-printed", type=int, metavar="COUNT", help="fail when fewer printed values are right")
    ap.add_argument("--min-cards", type=int, metavar="COUNT", help="fail when fewer whole cards are right")
    ap.add_argument(
        "--min-contacts",
        type=int,
        metavar="COUNT",
        help="minimum cards with correct name, emails, phones and phone types together",
    )
    ap.add_argument("--max-unmarked", type=int, metavar="COUNT", help="fail when more wrong values carry no Check")
    ap.add_argument(
        "--max-checked-right",
        type=int,
        metavar="COUNT",
        help="limit the number of correct printed values flagged for review",
    )
    ap.add_argument("--totals", action="store_true", help="print only the totals: no card contents, no file names")
    ap.add_argument(
        "--details", metavar="FILE", help="with --totals: write the rest here (it holds the cards' contents)"
    )
    ap.add_argument("--reader", action="store_true", help="use the same isolated OCR worker as an upload")
    ap.add_argument("--require-complete", action="store_true", help="fail if any requested card could not be scored")
    a = ap.parse_args(argv)
    if a.plan_ai:
        if a.vlm or a.vlm_live or os.getenv("OCR_ENGINE") == "ollama":
            ap.error("--plan-ai needs OCR only. Omit --vlm and --vlm-live and set OCR_ENGINE=hybrid")
        if a.show or a.details:
            ap.error("--plan-ai prints totals only. Omit --show and --details")
        a.totals = True
    if a.reader and (a.vlm or a.vlm_live):
        ap.error("the upload reader uses OCR only")
    mins = {}
    for m in a.min:
        k, _, c = m.partition("=")
        if k not in FIELDS or not c.isdigit():
            ap.error(f"--min {m}: expected FIELD=COUNT with FIELD in {', '.join(FIELDS)}")
        mins[k] = int(c)
    if a.details and not a.totals:
        ap.error("--details goes with --totals")
    if not a.totals:
        return run(a, mins, sys.stdout)
    with open(a.details or os.devnull, "w", encoding="utf-8") as details:
        return run(a, mins, details)


def run(a, mins, details):
    """Read and score the cards; what names a card or its contents goes to `details`, the totals to the screen"""
    from app import pipeline

    say = lambda *x: print(*x, file=details)

    count = {k: dict.fromkeys(("right", "blank", "wrong", "extra", "unmarked"), 0) for k in VALUES}
    calib = {"wrong": 0, "wrong_flagged": 0, "right": 0, "right_flagged": 0}
    gt = json.load(open(a.gt))
    tot = {f: [0, 0] for f in FIELDS}
    cats = {}
    rows = []
    t0 = time.time()
    missing, no_cache, no_ai = [], [], []
    durations, peaks = [], []
    complete_cards = contact_matches = checked_right = 0
    plan, qr = AIPlan(), 0
    for fn, g in gt.items():
        if a.only and fn not in a.only:
            continue
        if not os.path.isfile(os.path.join(a.img_dir, fn)):
            missing.append(fn)
            continue  # e.g. a correction photo removed by retention
        vr = None
        if a.vlm:
            cp = os.path.join(
                os.getenv("VLM_CACHE_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "vlm_cache"),
                fn + ".json",
            )
            vr = json.load(open(cp)) if os.path.exists(cp) else None
            if vr is None and not a.vlm_live:
                no_cache.append(fn)
                continue
        with open(os.path.join(a.img_dir, fn), "rb") as photo:
            data = photo.read()
        started = time.perf_counter()
        if a.reader:
            from app import reader

            profile = {}
            f = reader.run_ocr(data, profile=profile)["fields"]
            if profile.get("peak_rss_mib"):
                peaks.append(profile["peak_rss_mib"])
        else:
            f = pipeline.scan(data, use_vlm=a.vlm_live, vlm_result=vr)["fields"]
        durations.append(time.perf_counter() - started)
        if "vlm_error" in (f.get("sources") or {}):
            no_ai.append(fn)  # read by the rules alone: not a score of the AI
        r = compare(f, g)
        marks = marked(f)
        contact = all(r[k] for k in ("first_name", "last_name", "emails", "phone_types"))
        scores = judge(f, g)
        if a.plan_ai:
            if (f.get("sources") or {}).get("qr"):
                qr += 1
            else:
                unmarked = sum(k not in marks and v in ("wrong", "extra") for k, v in scores.items())
                plan.add(would_check(f, marks), contact, unmarked)
        for k, v in scores.items():
            count[k][v] += 1
            count[k]["unmarked"] += v in ("wrong", "extra") and k not in marks
            checked_right += v == "right" and k in marks
        fp = f.get("phones") or []
        cf = f.get("confidence", {})
        ck = {"first_name": "name", "last_name": "name", "phone_types": "phones"}
        complete_cards += all(r.values())
        contact_matches += contact
        for k, v in r.items():
            c = cf.get(ck.get(k, k))
            if c is not None or not v:
                flagged = c is None or c < 0.6
                if not v and (f.get(k) or k == "phone_types"):
                    calib["wrong"] += 1
                    calib["wrong_flagged"] += flagged
                elif v and c is not None:
                    calib["right"] += 1
                    calib["right_flagged"] += flagged
        for k, v in r.items():
            tot[k][0] += v
            tot[k][1] += 1
            for c in g.get("cat", []):
                cats.setdefault(c, [0, 0])
                cats[c][0] += v
                cats[c][1] += 1
        miss = {
            k: (f.get(k) if k != "phone_types" else [(p["type"], p["number"]) for p in fp])
            for k, v in r.items()
            if not v
        }
        rows.append((fn, sum(r.values()), len(r), miss, {k: g.get(k) for k in miss if k != "phone_types"}))
    for fn, x, y, m, e in rows:
        say(f"{fn}: {x}/{y}")
        if a.show or a.details:
            for k in m:
                say(f"    {k}: got={m[k]!r}  want={e.get(k)!r}")
    say("\nPer-field:")
    A = B = 0
    for k, (x, y) in tot.items():
        say(f"  {k:12s} {x}/{y} = {x / max(y, 1):.0%}")
        A += x
        B += y
    say(f"OVERALL {A}/{B} = {A / max(B, 1):.1%}   ({(time.time() - t0) / max(len(rows), 1):.1f}s/card)")
    say(
        f"Calibration: wrong non-empty fields flagged <0.6: {calib['wrong_flagged']}/{calib['wrong']}; correct fields falsely flagged: {calib['right_flagged']}/{calib['right']}"
    )
    # These aggregates are useful on the office laptop, even when card details stay private.
    print(f"Name, email and phone match (including blanks and phone types): {contact_matches}/{len(rows)}")
    if durations:
        print(
            f"Elapsed per card: median {median(durations):.2f}s, p95 {sorted(durations)[ceil(0.95 * len(durations)) - 1]:.2f}s"
        )
    if peaks:
        print(f"Highest sampled reader RSS: {max(peaks):.1f} MiB")
    say("\nPer-category:")
    for c, (x, y) in sorted(cats.items(), key=lambda kv: kv[1][0] / kv[1][1]):
        say(f"  {c:22s} {x}/{y} = {x / y:.0%}")
    if missing:
        say(
            f"\nSKIPPED {len(missing)} card(s): photo missing from {a.img_dir}: {', '.join(missing[:10])}{' …' if len(missing) > 10 else ''}"
        )
    if no_cache:
        say(
            f"SKIPPED {len(no_cache)} card(s): no cached AI answer (--vlm): {', '.join(no_cache[:10])}{' …' if len(no_cache) > 10 else ''}"
        )
    if no_ai:
        say(f"READ WITHOUT THE AI (it gave no answer): {', '.join(no_ai)}")
    pct = lambda x, y: f"{x} of {y} ({x / max(y, 1):.1%})"
    all_ = {c: sum(v[c] for v in count.values()) for c in count["title"]}
    printed = all_["right"] + all_["blank"] + all_["wrong"]
    print(f"\n{'':14s}{'printed':>8s}{'right':>8s}{'blank':>8s}{'wrong':>8s}{'extra':>8s}{'no Check':>10s}")
    for k, v in [*count.items(), ("all", all_)]:
        x = f"{v['right'] + v['blank'] + v['wrong']:8d}{v['right']:8d}{v['blank']:8d}{v['wrong']:8d}{v['extra']:8d}"
        print(f"{k:14s}{x}{v['unmarked']:10d}")
    print(
        "extra: filled in, but not printed on the card. no Check: wrong or extra, and nothing on the review page marks it."
    )
    print(f"Printed values right: {pct(all_['right'], printed)}")
    print(f"Whole cards right: {pct(complete_cards, len(rows))}")
    print(f"Wrong or extra values without a Check: {all_['unmarked']}")
    print(f"Correct printed values with a Check: {pct(checked_right, all_['right'])}")
    print(f"Old score, for comparison (a blank read as blank counts as right): {pct(A, B)}")
    if missing or no_cache:
        print(f"Cards left out, photo or saved AI answer missing: {len(missing) + len(no_cache)}")
    if no_ai:
        print(f"Cards the AI gave no answer for, read without it: {len(no_ai)}")
    if a.plan_ai:
        print(f"OCR only. No AI calls made.   QR skipped {qr}")
        plan.report()
    fails = [f"{k} {tot[k][0]} < {c}" for k, c in mins.items() if tot[k][0] < c]
    for name, got, least in (
        ("printed values right", all_["right"], a.min_printed),
        ("whole cards right", complete_cards, a.min_cards),
        ("contact matches", contact_matches, a.min_contacts),
    ):
        if least is not None and got < least:
            fails.append(f"{name} {got} < {least}")
    if a.max_unmarked is not None and all_["unmarked"] > a.max_unmarked:
        fails.append(f"wrong without a Check {all_['unmarked']} > {a.max_unmarked}")
    if a.max_checked_right is not None and checked_right > a.max_checked_right:
        fails.append(f"correct with a Check {checked_right} > {a.max_checked_right}")
    if a.min_overall is not None and 100 * A / max(B, 1) < a.min_overall:
        fails.append(f"overall {100 * A / max(B, 1):.1f}% < {a.min_overall}%")
    if a.require_complete and (missing or no_cache or set(a.only) - gt.keys()):
        fails.append("requested set incomplete")
    if fails:
        print("BELOW THRESHOLD: " + "; ".join(fails))
        return 1
    if not rows:
        print("NO CARDS SCORED")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
