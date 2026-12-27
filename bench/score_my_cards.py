"""One command: how well does the scanner read your own cards?

1. In the app, scan 50 to 100 cards (fronts only) into a batch named "Test cards". Compare each card with the PAPER card,
   correct it and approve it on its own page: what you approve is the right answer. Then archive the batch, so it is never
   exported.
2. With the Python the start script made:   .venv/bin/python bench/score_my_cards.py   (Windows: .venv\\Scripts\\python.exe
   bench\\score_my_cards.py). Add --ai to include the local AI, which must be running.

Use --plan-ai to estimate which cards would get AI without using the helper. Use --compare-ai to see what the AI
fixes and breaks on the same photos and simulate checking only selected cards. Both print totals without new copies.

The ordinary score reads the app's database without changing it, copies the photos and the approved values to bench/real (git ignores that
folder), reads every photo again with the code of this copy and prints totals only, so they are safe to send to someone.
The copies stay for the next run, also after the app has deleted its photos. A card deleted from the app is removed here at the
next run; the app itself does not clean bench/real, so delete that folder when you no longer need it."""

import argparse, contextlib, importlib.util, io, json, os, re, shutil, sqlite3, sys, tempfile, time
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "bench"))
import eval_bench, extract_eval_set as X

OUT = os.path.join(ROOT, "bench", "real")


def installed_data():
    """The installed app's data folder, as its launcher has it (by path: there is a library named "packaging" too)"""
    spec = importlib.util.spec_from_file_location("gac_launcher", os.path.join(ROOT, "packaging", "launcher.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.data_dir()


def cards(folder):
    """[(name of the copy, batch name)] of every card in a data folder, or None when there is no scanner database"""
    db = os.path.join(folder, "cards.db")
    if not os.path.isfile(db):
        return None
    with contextlib.closing(X.connect(db)) as con:
        q = "SELECT c.id, m.sha256, m.batch_label FROM cards c LEFT JOIN card_meta m ON m.card_id=c.id"
        return [(X.copy_name(i, sha), label) for i, sha, label in con.execute(q)]


def drop_deleted(known):
    """Remove the copies of cards no scanner on this computer has any more: somebody asked to be deleted. A copy that can't
    be matched goes too. Returns how many photos went."""
    gone = lambda fn: re.match(r"card\d+_", fn) and os.path.splitext(fn)[0] not in known
    photos = [fn for fn in os.listdir(OUT) if gone(fn)]
    for fn in photos:
        os.remove(os.path.join(OUT, fn))
    gp = os.path.join(OUT, "gt.json")
    if os.path.isfile(gp):
        with open(gp, encoding="utf-8") as fh:
            gt = json.load(fh)
        with open(gp + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({k: v for k, v in gt.items() if not gone(k)}, fh, indent=1)
        os.replace(gp + ".tmp", gp)
    return len(photos)


def _result(fields, gt, marks):
    scores = eval_bench.judge(fields, gt)  # phones include the extension and type
    # Correctly absent fields count as matches in Contact and Whole, never as printed values.
    r = {k: scores.get(k, "right") == "right" for k in eval_bench.VALUES}
    contact = all(r[k] for k in eval_bench.CONTACT)
    whole = all(r.values())
    stats = {
        "right": sum(v == "right" for v in scores.values()),
        "whole": int(whole),
        "contact": int(contact),
        "unmarked": sum(k not in marks and v in ("wrong", "extra") for k, v in scores.items()),
        "checked_right": sum(k in marks and v == "right" for k, v in scores.items()),
    }
    return dict(r, Contact=contact, Whole=whole), stats


def compare_ai(folder, records, *, missing=0, other=0, plan_only=False, json_file=None):
    """One call per eligible front unless only planning. Never save predictions or photos."""
    from app import pipeline

    if not plan_only:
        from app import vlm

    counts = {k: [0, 0, 0, 0] for k in [*eval_bench.VALUES, "Contact", "Whole"]}
    ocr, ai, selective = (Counter(right=0, whole=0, contact=0, unmarked=0, checked_right=0) for _ in range(3))
    failed = skipped = pairs = read_failures = printed = 0
    plan = eval_bench.AIPlan()
    fixes = breaks = 0
    avoided_seconds = 0.0
    for rec in records:
        try:
            with open(os.path.join(folder, "uploads", os.path.basename(rec["image"])), "rb") as photo:
                data = photo.read()
        except FileNotFoundError:
            missing += 1
            continue
        except OSError:
            read_failures += 1
            continue
        try:
            original = pipeline.scan(data, use_vlm=False)
            fields = original["fields"]
            if (fields.get("sources") or {}).get("qr"):
                skipped += 1
                continue
            marks = eval_bench.marked(fields)
            check = eval_bench.would_check(fields, marks)
            a, before = _result(fields, rec["gt"], marks)
            printed_here = sum(bool(rec["gt"].get(k)) for k in eval_bench.VALUES)
        except Exception:
            read_failures += 1  # A reader error can contain card details. Only report the count.
            continue
        if plan_only:
            plan.add(check, a["Contact"], before["unmarked"])
            ocr.update(before)
            printed += printed_here
            pairs += 1
            continue
        try:
            started = time.perf_counter()
            answer = vlm.extract(data, original["text"])
            elapsed = time.perf_counter() - started
        except Exception:
            answer = None  # A model error can include card text. Report counts only.
        if not isinstance(answer, dict) or not answer or answer.get("_error"):
            failed += 1
            continue
        try:
            assisted = pipeline.scan(data, use_vlm=False, vlm_result=answer)["fields"]
            if "vlm_error" in (assisted.get("sources") or {}):
                failed += 1
                continue
            b, after = _result(assisted, rec["gt"], eval_bench.marked(assisted))
        except Exception:
            read_failures += 1
            continue
        pairs += 1
        printed += printed_here
        plan.add(check, a["Contact"], before["unmarked"])
        ocr.update(before)
        ai.update(after)
        for k, nums in counts.items():
            nums[0] += a[k]
            nums[1] += b[k]
            nums[2] += b[k] and not a[k]
            nums[3] += a[k] and not b[k]
        # Replay on the very same successful pairs, using OCR unchanged on cards we would skip.
        selective.update(after if check else before)
        fixes += check and b["Contact"] and not a["Contact"]
        breaks += check and a["Contact"] and not b["Contact"]
        if not check:
            avoided_seconds += elapsed
    status = 2 if not pairs else int(bool(missing or failed or read_failures))
    if json_file is not None:
        # Fixed keys and counts only. Never export card-level data, batch names, paths or raw errors.
        report = {
            "schema": "gac-reading-v1",
            "mode": "plan-ai" if plan_only else "compare-ai",
            "scored": pairs,
            "printed": printed,
            "excluded": {
                "qr": skipped,
                "missing": missing,
                "read_failed": read_failures,
                "ai_failed": failed,
                "other": other,
            },
            "ocr": ocr,
            "plan": {
                "calls": plan.calls,
                "avoided": plan.skips,
                "incorrect_contacts_skipped": plan.wrong_contacts,
                "unmarked_skipped": plan.unmarked,
            },
        }
        if not plan_only:
            report.update(ai=ai, selective=selective)
        print(json.dumps(report), file=json_file)
    # Human-readable totals go to the normal output stream (discarded by the JSON CLI).
    print(
        f"{'OCR' if plan_only else 'Comparable'} photos {pairs}   QR skipped {skipped}   "
        f"Missing photos {missing}   Read failures {read_failures}   "
        + ("No AI calls made" if plan_only else f"AI failures {failed}")
    )
    if plan_only:
        plan.report()
    elif pairs:
        print("Correct per photo, including expected blanks. Contact requires name, emails, phone numbers and types.")
        print(f"{'Field':14s} {'OCR':>6s} {'OCR+AI':>8s} {'Fixed':>7s} {'Broken':>7s}")
        for k, (base, assisted, fixed, broken) in counts.items():
            print(f"{k:14s} {base:6d} {assisted:8d} {fixed:7d} {broken:7d}")
        print(f"Unmarked wrong or extra values   OCR {ocr['unmarked']}   OCR+AI {ai['unmarked']}")
        plan.report()
        print(
            f"Correct contacts {selective['contact']}   Whole cards right {selective['whole']}   Unmarked wrong or extra values {selective['unmarked']}"
        )
        print(f"AI contact fixes kept {fixes}   Missed {counts['Contact'][2] - fixes}")
        print(f"Correct OCR contacts broken {breaks}   Breaks avoided {counts['Contact'][3] - breaks}")
        print(f"Time spent on calls this policy would avoid {avoided_seconds:.1f}s (helper time only)")
    return status


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", default="Test cards", help='the batch with the test cards (default: "Test cards")')
    ap.add_argument(
        "--data-dir", help="the scanner's data folder (default: the installed app's, else the one of this copy)"
    )
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--plan-ai", action="store_true", help="estimate selective AI calls with OCR alone, totals only")
    modes.add_argument(
        "--compare-ai", action="store_true", help="compare OCR, full and selective local AI, totals only"
    )
    modes.add_argument("--ai", action="store_true", help="read with the local AI too (it must be running)")
    ap.add_argument(
        "--json", action="store_true", help="with --plan-ai or --compare-ai, emit only a JSON summary for Admin Quality"
    )
    a = ap.parse_args(argv)
    if a.json:
        if not (a.plan_ai or a.compare_ai):
            ap.error("--json requires --plan-ai or --compare-ai")
        # Even a reader's debug print could include a name. Reserve stdout for the fixed report.
        output = sys.stdout
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            return _run(ap, a, json_file=output)
    return _run(ap, a)


def _run(ap, a, *, json_file=None):
    in_memory = a.compare_ai or a.plan_ai
    if in_memory and os.getenv("OCR_ENGINE") == "ollama":
        ap.error("the comparison needs an OCR baseline. Set OCR_ENGINE=hybrid and try again")
    # All of them are looked at, whichever holds the batch: a copy may only go when the card is in none of them. Once the app
    # has deleted its photos, the copy is the only one left. For the same reason a database that can't be read stops the run.
    dirs = [a.data_dir] if a.data_dir else []
    try:
        found = {d: c for d in [*dirs, installed_data(), os.path.join(ROOT, "data")] if (c := cards(d)) is not None}
    except sqlite3.DatabaseError as e:
        ap.error(f"the scanner's data can't be read ({e}); nothing was changed. Close the app and try again")
    if not found or not found.keys() >= set(dirs):
        ap.error("no scanner data found; give its data folder with --data-dir (in the app: File > Open data folder)")
    same = lambda x: bool(x) and x.strip().casefold() == a.batch.strip().casefold()
    folder = next((d for d in dirs or found if any(same(x) for _, x in found[d])), None)
    details = os.path.join(OUT, "details.txt")
    if not in_memory:
        os.makedirs(OUT, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.remove(details)  # the last run's list may name a card that is deleted now
    known = {name for c in found.values() for name, _ in c}
    if os.path.isdir(OUT) and (gone := drop_deleted(known)):
        print(f"Removed {gone} copies of cards that are not in the scanner data found on this computer.")
    if folder is None:
        ap.error(f'no batch named "{a.batch}" in the scanner\'s data (--batch chooses another one)')
    batch = {name: label for name, label in found[folder] if same(label)}
    said = io.StringIO()  # the extraction's own report names folders; only its counts are shown
    db = os.path.join(folder, "cards.db")
    extracted = []
    skipped = Counter()
    with contextlib.redirect_stdout(said):
        for label in sorted(set(batch.values())):  # "Test cards" and "test cards" can both exist
            X.main(
                ["--data-dir", folder, "--db", db, "--out", OUT, "--batch", label, "--reviewed-only"]
                + (["--dry-run"] if in_memory else []),
                keep=known,
                extracted=extracted,
                label_only=True,
                skipped_counts=skipped,
            )
    print("\n".join(x for x in said.getvalue().splitlines() if x.startswith(("Approved cards usable", "  skipped"))))
    # Cached copies can outlive an approval or the photo in the scanner. Score only this extraction.
    only = [rec["name"] for rec in extracted]
    missing = skipped[X.MISSING_PHOTO]
    opts = dict(missing=missing, other=sum(skipped.values()) - missing, plan_only=a.plan_ai, json_file=json_file)
    times = [rec["review_ms"] / 1000 for rec in extracted if "review_ms" in rec]
    if times:
        print(f"Visible time on final approval visit: {X.review_timing(times)}")
    if not only:
        if in_memory and (missing or a.json):
            return compare_ai(folder, extracted, **opts)
        ap.error(f'no cards to score. Scan them into a batch named "{a.batch}" and approve each one on its own page')
    if os.name == "nt":  # start.bat adds this folder for the app only
        os.environ["PATH"] += os.pathsep + r"C:\Program Files\Tesseract-OCR"
    if not shutil.which("tesseract"):
        ap.error("the card-reading engine (Tesseract) is not installed; the start script says how")
    if a.ai or a.compare_ai:  # the helper's key is in the real data folder, which the code below must not use
        with contextlib.suppress(OSError), open(os.path.join(folder, "ai-helper", "api-key"), encoding="utf-8") as fh:
            os.environ.setdefault("VLM_API_KEY", fh.read().strip())
    # The app's code opens (and updates) the database of its data folder when it loads: give it an empty one
    with tempfile.TemporaryDirectory(prefix="gac-score-", ignore_cleanup_errors=True) as tmp:
        os.environ["GAC_DATA_DIR"] = tmp
        os.environ.pop("GAC_DB", None)
        if a.ai or a.compare_ai:
            sys.path.insert(0, ROOT)
            from app import vlm

            if a.compare_ai and not vlm._local():
                ap.error("--compare-ai requires the AI helper on this computer")
            if not vlm.available():
                ap.error("the local AI is not running; start it, or leave out the AI option")
        if in_memory:
            if a.plan_ai:
                print(f"Planning AI checks for {len(only)} photos with OCR alone ...", flush=True)
            else:
                print(f"Comparing {len(only)} photos with and without local AI (minutes per card) ...", flush=True)
            return compare_ai(folder, extracted, **opts)
        print(
            f"Reading {len(only)} photos again{' with the AI (minutes per card)' if a.ai else ' (a few seconds each)'} ...",
            flush=True,
        )
        opts = ["--totals", "--details", details] + (["--vlm-live"] if a.ai else []) + [f"--only={fn}" for fn in only]
        rc = eval_bench.main([os.path.join(OUT, "gt.json"), OUT, *opts])
    print(
        "\nThese totals are safe to share. Photos and names stay in bench/real on this computer (details.txt: what was wrong)."
    )
    print("The app does not clean that folder: delete bench/real when you no longer need it.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
