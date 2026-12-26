"""One command: how well does the scanner read your own cards?

1. In the app, scan 50 to 100 cards (fronts only) into a batch named "Test cards". Compare each card with the PAPER card,
   correct it and approve it on its own page: what you approve is the right answer. Then archive the batch, so it is never
   exported.
2. With the Python the start script made:   .venv/bin/python bench/score_my_cards.py   (Windows: .venv\\Scripts\\python.exe
   bench\\score_my_cards.py). Add --ai to include the local AI, which must be running.

It reads the app's database without changing it, copies the photos and the approved values to bench/real (git ignores that
folder), reads every photo again with the code of this copy and prints totals only, so they are safe to send to someone.
The copies stay for the next run, also after the app has deleted its photos. A card deleted from the app is removed here at the
next run; the app itself does not clean bench/real, so delete that folder when you no longer need it."""

import argparse, contextlib, importlib.util, io, json, os, re, shutil, sqlite3, sys, tempfile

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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", default="Test cards", help='the batch with the test cards (default: "Test cards")')
    ap.add_argument(
        "--data-dir", help="the scanner's data folder (default: the installed app's, else the one of this copy)"
    )
    ap.add_argument("--ai", action="store_true", help="read with the local AI too (it must be running)")
    a = ap.parse_args(argv)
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
    os.makedirs(OUT, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.remove(details)  # the last run's list may name a card that is deleted now
    known = {name for c in found.values() for name, _ in c}
    if gone := drop_deleted(known):
        print(f"Removed {gone} copies of cards that are not in the scanner data found on this computer.")
    if folder is None:
        ap.error(f'no batch named "{a.batch}" in the scanner\'s data (--batch chooses another one)')
    batch = {name: label for name, label in found[folder] if same(label)}
    said = io.StringIO()  # the extraction's own report names folders; only its counts are shown
    db = os.path.join(folder, "cards.db")
    extracted = []
    with contextlib.redirect_stdout(said):
        for label in sorted(set(batch.values())):  # "Test cards" and "test cards" can both exist
            X.main(
                ["--data-dir", folder, "--db", db, "--out", OUT, "--batch", label, "--reviewed-only"],
                keep=known,
                extracted=extracted,
                label_only=True,
            )
    print("\n".join(x for x in said.getvalue().splitlines() if x.startswith(("Approved cards usable", "  skipped"))))
    # Cached copies can outlive an approval or the photo in the scanner. Score only this extraction.
    only = [rec["name"] for rec in extracted]
    times = [rec["review_ms"] / 1000 for rec in extracted if "review_ms" in rec]
    if times:
        print(f"Visible time on final approval visit: {X.review_timing(times)}")
    if not only:
        ap.error(f'no cards to score. Scan them into a batch named "{a.batch}" and approve each one on its own page')
    if os.name == "nt":  # start.bat adds this folder for the app only
        os.environ["PATH"] += os.pathsep + r"C:\Program Files\Tesseract-OCR"
    if not shutil.which("tesseract"):
        ap.error("the card-reading engine (Tesseract) is not installed; the start script says how")
    if a.ai:  # the helper's key is in the real data folder, which the code below must not use
        with contextlib.suppress(OSError), open(os.path.join(folder, "ai-helper", "api-key"), encoding="utf-8") as fh:
            os.environ.setdefault("VLM_API_KEY", fh.read().strip())
    # The app's code opens (and updates) the database of its data folder when it loads: give it an empty one
    with tempfile.TemporaryDirectory(prefix="gac-score-", ignore_cleanup_errors=True) as tmp:
        os.environ["GAC_DATA_DIR"] = tmp
        os.environ.pop("GAC_DB", None)
        if a.ai:
            sys.path.insert(0, ROOT)
            from app import vlm

            if not vlm.available():
                ap.error("the local AI is not running; start it, or leave out --ai")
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
