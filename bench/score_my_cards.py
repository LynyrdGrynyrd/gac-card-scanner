"""One command: how well does the scanner read your own cards?

1. In the app, scan 50 to 100 cards (fronts only) into a batch named "Test cards". Compare each card with the PAPER card,
   correct it and approve it on its own page: what you approve is the right answer. Then archive the batch, so it is never
   exported.
2. With the Python the start script made:   .venv/bin/python bench/score_my_cards.py   (Windows: .venv\\Scripts\\python.exe
   bench\\score_my_cards.py). Add --ai to include the local AI, which must be running.

Use --compare-ai to see what the AI fixes and breaks on the same photos. It prints totals without making new copies.

The ordinary score reads the app's database without changing it, copies the photos and the approved values to bench/real (git ignores that
folder), reads every photo again with the code of this copy and prints totals only, so they are safe to send to someone.
The copies stay for the next run, also after the app has deleted its photos. A card deleted from the app is removed here at the
next run; the app itself does not clean bench/real, so delete that folder when you no longer need it."""

import argparse, contextlib, importlib.util, io, json, os, re, shutil, sqlite3, sys, tempfile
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


def _result(fields, gt):
    r = eval_bench.compare(fields, gt)
    r["phones"] = r.pop("phone_types")  # number, extension and type together
    contact = all(r[k] for k in ("first_name", "last_name", "emails", "phones"))
    marks = eval_bench.marked(fields)
    unmarked = sum(k not in marks and v in ("wrong", "extra") for k, v in eval_bench.judge(fields, gt).items())
    return dict(r, Contact=contact, Whole=all(r.values())), unmarked


def compare_ai(folder, records, *, missing=0):
    """Same approved front, same scoring rules, one local model call. Never save predictions or photos."""
    from app import pipeline, vlm

    counts = {k: [0, 0, 0, 0] for k in [*eval_bench.VALUES, "Contact", "Whole"]}
    unmarked = [0, 0]
    failed = skipped = pairs = read_failures = 0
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
        except Exception:
            read_failures += 1  # A reader error can contain card details. Only report the count.
            continue
        if "qr" in original["fields"].get("sources", {}):
            skipped += 1
            continue
        try:
            answer = vlm.extract(data, original["text"])
        except Exception:
            answer = None  # A model error can include card text. Report counts only.
        if not isinstance(answer, dict) or not answer or answer.get("_error"):
            failed += 1
            continue
        try:
            assisted = pipeline.scan(data, use_vlm=False, vlm_result=answer)["fields"]
        except Exception:
            read_failures += 1
            continue
        if "vlm_error" in assisted.get("sources", {}):
            failed += 1
            continue
        pairs += 1
        a, before = _result(original["fields"], rec["gt"])
        b, after = _result(assisted, rec["gt"])
        unmarked[0] += before
        unmarked[1] += after
        for k, nums in counts.items():
            nums[0] += a[k]
            nums[1] += b[k]
            nums[2] += b[k] and not a[k]
            nums[3] += a[k] and not b[k]
    print(
        f"Comparable photos {pairs}   QR skipped {skipped}   Missing photos {missing}   "
        f"Read failures {read_failures}   AI failures {failed}"
    )
    if pairs:
        print("Correct per photo, including expected blanks. Contact requires name, emails, phone numbers and types.")
        print(f"{'Field':14s} {'OCR':>6s} {'OCR+AI':>8s} {'Fixed':>7s} {'Broken':>7s}")
        for k, (ocr, ai, fixed, broken) in counts.items():
            print(f"{k:14s} {ocr:6d} {ai:8d} {fixed:7d} {broken:7d}")
        print(f"Unmarked wrong or extra values   OCR {unmarked[0]}   OCR+AI {unmarked[1]}")
    return 2 if not pairs else int(bool(missing or failed or read_failures))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", default="Test cards", help='the batch with the test cards (default: "Test cards")')
    ap.add_argument(
        "--data-dir", help="the scanner's data folder (default: the installed app's, else the one of this copy)"
    )
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--compare-ai", action="store_true", help="compare with and without local AI, totals only")
    modes.add_argument("--ai", action="store_true", help="read with the local AI too (it must be running)")
    a = ap.parse_args(argv)
    if a.compare_ai and os.getenv("OCR_ENGINE") == "ollama":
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
    if not a.compare_ai:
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
                + (["--dry-run"] if a.compare_ai else []),
                keep=known,
                extracted=extracted,
                label_only=True,
                skipped_counts=skipped,
            )
    print("\n".join(x for x in said.getvalue().splitlines() if x.startswith(("Approved cards usable", "  skipped"))))
    # Cached copies can outlive an approval or the photo in the scanner. Score only this extraction.
    only = [rec["name"] for rec in extracted]
    times = [rec["review_ms"] / 1000 for rec in extracted if "review_ms" in rec]
    if times:
        print(f"Visible time on final approval visit: {X.review_timing(times)}")
    if not only:
        if a.compare_ai and skipped[X.MISSING_PHOTO]:
            return compare_ai(folder, extracted, missing=skipped[X.MISSING_PHOTO])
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
        if a.compare_ai:
            print(f"Comparing {len(only)} photos with and without local AI (minutes per card) ...", flush=True)
            return compare_ai(folder, extracted, missing=skipped[X.MISSING_PHOTO])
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
