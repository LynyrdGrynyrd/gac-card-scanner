"""2026-12: the reading score counts only what is printed on the card, fails on wrong values nothing marks, prints totals
that hold no card details, and scores the Chamber's own cards with one command."""

import contextlib, json, os, shutil, sqlite3, sys, uuid

import pytest
from test_extract_eval_set import _card

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "bench"))
import eval_bench as E  # noqa: E402
import extract_eval_set as X  # noqa: E402

ANN = {
    "first_name": "Ann",
    "last_name": "Corwin",
    "title": "Owner",
    "company": "Corwin Tiles",
    "emails": ["ann@corwintiles.example"],
    "phones": [{"type": "work", "number": "330-555-0142"}],
    "website": "corwintiles.example",
    "address": "12 Kiln Rd, Akron, OH 44308",
}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """main() on cards whose reading is given: run([(truth, reading), ...], *options) -> (exit code, printed text)"""
    from app import pipeline

    def go(cards, *opts):
        gt = {f"photo{i}.jpg": t for i, (t, _) in enumerate(cards)}
        for i, fn in enumerate(gt):
            (tmp_path / fn).write_bytes(str(i).encode())
        (tmp_path / "gt.json").write_text(json.dumps(gt), encoding="utf-8")
        read = lambda data, **k: {"fields": json.loads(json.dumps(cards[int(data)][1]))}
        monkeypatch.setattr(pipeline, "scan", read)
        rc = E.main([str(tmp_path / "gt.json"), str(tmp_path), *opts])
        return rc, capsys.readouterr().out

    return go


def _sure(f, **conf):
    keys = ("name", "title", "company", "emails", "phones", "website", "address")
    return f | {"confidence": dict.fromkeys(keys, 0.95) | conf}


def test_an_empty_result_scores_nothing(run):
    with open(os.path.join(ROOT, "tests", "synth2_gt.json"), encoding="utf-8") as fh:
        gt = json.load(fh)
    rc, out = run([(g, {}) for g in gt.values()], "--totals")
    assert rc == 0
    assert "Printed values right: 0 of 387 (0.0%)" in out and "Whole cards right: 0 of 48 (0.0%)" in out
    assert "45 of 480" in out, "the old score, for comparison: blanks counted as right"
    assert run([(ANN, {})], "--min-printed", "1")[0] == 1


def test_each_value_is_right_blank_wrong_or_extra(run):
    read = _sure(ANN | {"title": "", "company": "Corwin Files", "department": "Sales"}, company=0.4)
    rc, out = run([(ANN, read), (ANN, _sure(ANN))], "--totals")
    rows = {ln[:14].strip(): ln[14:].split() for ln in out.splitlines()}
    #                            printed right blank wrong extra no-Check
    assert rows["title"] == ["2", "1", "1", "0", "0", "0"]
    assert rows["company"] == ["2", "1", "0", "1", "0", "0"], "a marked mistake is no unmarked one"
    assert rows["department"] == ["0", "0", "0", "0", "1", "1"]
    assert rows["all"] == ["16", "14", "1", "1", "1", "1"]
    assert "Whole cards right: 1 of 2 (50.0%)" in out


def test_a_wrong_phone_counts_once(run):
    wrong = _sure(ANN | {"phones": [{"type": "work", "number": "330-555-0143"}]})
    kind = _sure(ANN | {"phones": [{"type": "fax", "number": "330-555-0142"}]})
    for read in (wrong, kind):
        out = run([(ANN, read)], "--totals")[1]
        assert "Printed values right: 7 of 8" in out and "Wrong or extra values without a Check: 1" in out


def test_a_wrong_value_without_a_check_fails_the_gate(run):
    wrong = ANN | {"last_name": "Corvin"}
    rc, out = run([(ANN, _sure(wrong))], "--max-unmarked", "0")
    assert rc == 1 and "BELOW THRESHOLD: wrong without a Check 1 > 0" in out
    assert run([(ANN, _sure(wrong))], "--max-unmarked", "1")[0] == 0
    assert run([(ANN, _sure(wrong, name=0.4))], "--max-unmarked", "0")[0] == 0  # yellow
    red = ANN | {"emails": ["ann@corwintiles"]}
    assert run([(ANN, _sure(red))], "--max-unmarked", "0")[0] == 0  # blocks approval, so it is marked


def test_what_the_ai_changed_counts_as_marked(run):
    """The review page asks for a check of every value the AI set, however sure it was."""
    wrong = _sure(ANN | {"last_name": "Corwen", "phones": [{"type": "fax", "number": "330-555-0142"}]}, name=0.75)
    assert run([(ANN, wrong)], "--max-unmarked", "1")[0] == 1
    ai = {"vlm_fields": {"name": "vlm", "phone_types": "vlm"}}
    assert run([(ANN, wrong | ai)], "--max-unmarked", "0")[0] == 0


def test_limits_on_printed_values_and_whole_cards(run):
    cards = [(ANN, _sure(ANN)), (ANN, _sure(ANN | {"title": ""}))]
    assert run(cards, "--min-printed", "15", "--min-cards", "1")[0] == 0
    rc, out = run(cards, "--min-printed", "16", "--min-cards", "2")
    assert rc == 1 and "printed values right 15 < 16" in out and "whole cards right 1 < 2" in out


def test_totals_include_contact_accuracy_timing_and_check_workload(run):
    ok = _sure(ANN, emails=0.4)
    error = _sure(ANN | {"emails": ["ann@other.example"]}, emails=0.4)
    rc, out = run([(ANN, ok), (ANN, error)], "--totals")
    assert rc == 0 and "Name, email and phone match (including blanks and phone types): 1/2" in out
    assert "Correct printed values with a Check: 1 of 15" in out
    assert "Elapsed per card: median" in out and "p95" in out
    assert "@" not in out and "Corwin" not in out


def test_phone_type_counts_in_the_contact_match(run):
    fax = ANN | {"phones": [{"type": "fax", "number": "330-555-0142"}]}
    name = {"first_name": "Ada", "last_name": "Hill"}
    rc, out = run([(ANN, _sure(fax)), (name, _sure(name))], "--totals")
    assert rc == 0 and "including blanks and phone types): 1/2" in out


def test_totals_hold_no_card_details(run, tmp_path, capsys):
    read = _sure(ANN | {"title": "Owmer", "address": "12 Kiln Rd"}) | {"sources": {"vlm_error": "Corwin"}}
    run([(ANN, read), ({"first_name": "Zelda", "last_name": "Absalom"}, {})])
    (tmp_path / "photo1.jpg").unlink()
    details = tmp_path / "details.txt"
    opts = ["--totals", "--details", str(details), "--min", "title=1", "--max-unmarked", "0", "--require-complete"]
    assert E.main([str(tmp_path / "gt.json"), str(tmp_path), *opts]) == 1
    out = capsys.readouterr().out.casefold()
    assert "cards left out" in out and "read without it: 1" in out and "below threshold" in out
    for f in (ANN, read, {"first_name": "Zelda", "last_name": "Absalom"}):
        for v in ("first_name", "last_name", "title", "company", "website", "address"):
            assert not f.get(v) or f[v].casefold() not in out, v
    assert "@" not in out and "555" not in out and "photo" not in out.replace("photo or saved", "")
    assert str(tmp_path).casefold() not in out, "the folder's path can hold the user's name"
    kept = details.read_text(encoding="utf-8")
    assert "Owmer" in kept and "photo0.jpg" in kept and "photo1.jpg" in kept


def test_run_scripts_leave_no_card_details_in_the_shared_temp_folder():
    for fn in ("run_all.sh", "run_with_corrections.sh"):
        with open(os.path.join(ROOT, "bench", fn), encoding="utf-8") as fh:
            assert "/tmp" not in fh.read(), fn


def test_the_unseen_set_is_whole_and_unseen():
    """36 photos, each with its answers, and no company of the set anywhere in the app: nobody writes rules for them."""
    with open(os.path.join(ROOT, "tests", "unseen_gt.json"), encoding="utf-8") as fh:
        gt = json.load(fh)
    assert len(gt) == 36 and set(gt) == set(os.listdir(os.path.join(ROOT, "tests", "unseen")))
    assert all("555" in p["number"] for g in gt.values() for p in g["phones"])
    code = ""
    for d, _, fns in os.walk(os.path.join(ROOT, "app")):
        for fn in fns:
            if fn.endswith(".py"):
                with open(os.path.join(d, fn), encoding="utf-8") as fh:
                    code += fh.read().casefold()
    assert [g["company"] for g in gt.values() if g["company"].casefold() in code] == []


# ---------------------------------------------------------------- bench/score_my_cards.py: the Chamber's own cards
@pytest.fixture
def mine(env, tmp_path, monkeypatch, capsys):
    """copy() copies the app's data to a data folder, score() runs the command: (exit code, printed text). The computer has two
    data folders: "installed" (the installed app's) and "data" (this copy's)."""
    import score_my_cards as S
    from app import pipeline, store, ui

    out = tmp_path / "real"
    monkeypatch.setattr(S, "OUT", str(out))
    monkeypatch.setattr(S, "ROOT", str(tmp_path))
    monkeypatch.setattr(S, "installed_data", lambda: str(tmp_path / "installed"))
    monkeypatch.setenv("GAC_DATA_DIR", os.environ["GAC_DATA_DIR"])  # put back afterwards
    monkeypatch.delenv("GAC_DB", raising=False)

    def scan(photo, **k):
        assert not os.path.exists(os.path.join(os.environ["GAC_DATA_DIR"], "cards.db")), "must not open a real database"
        return {"fields": _sure(ANN)}

    monkeypatch.setattr(pipeline, "scan", scan)

    def copy(*batches, to="data"):
        (tmp_path / to / "uploads").mkdir(parents=True, exist_ok=True)
        src, dst = sqlite3.connect(store.DB), sqlite3.connect(tmp_path / to / "cards.db")
        src.backup(dst)
        marks = ",".join("?" * len(batches))
        q = f"FROM card_meta WHERE batch_label IN ({marks})"
        dst.execute(f"DELETE FROM cards WHERE id NOT IN (SELECT card_id {q})", batches)
        dst.execute(f"DELETE FROM card_meta WHERE card_id NOT IN (SELECT card_id {q})", batches)
        dst.commit()
        for (img,) in dst.execute("SELECT image FROM cards").fetchall():
            shutil.copy2(os.path.join(ui.UP, img), tmp_path / to / "uploads" / img)
        src.close(), dst.close()

    def score(batch, *opts):
        dbs = {p: p.read_bytes() for p in tmp_path.glob("*/cards.db")}
        try:
            rc = S.main(["--batch", batch.upper(), *opts])
        except SystemExit as e:
            rc = e.code
        assert {p: p.read_bytes() for p in dbs} == dbs
        said = capsys.readouterr()
        return rc, said.out + said.err

    return copy, score, out


def _approve(env, n, batch):
    """n approved cards in a batch: their numbers and last names"""
    ids = [_card(env["ui"], env["store"], batch) for _ in range(n)]
    for cid in ids:
        r = env["rev"].post(f"/api/cards/{cid}", json={"status": "approved", "crm_action": "create_new"})
        assert r.status_code == 200
    return ids, [env["store"].get(cid)["fields"]["last_name"] for cid in ids]


def _photos(out):
    return {fn for fn in os.listdir(out) if fn.startswith("card")}


def test_one_command_scores_the_approved_cards_and_forgets_deleted_ones(env, mine):
    ui, store, adm = env["ui"], env["store"], env["adm"]
    copy, score, out = mine
    b = "test cards " + uuid.uuid4().hex[:6]
    (keep, leave), names = _approve(env, 2, b)
    _card(ui, store, b)  # still waiting for its review
    bulk = _card(ui, store, b)
    assert env["rev"].post("/api/cards-bulk", json={"ids": [bulk], "status": "approved"}).status_code == 200
    copy(b)
    rc, said = score(b)
    assert rc == 0 and "Whole cards right: 0 of 2" in said and "delete bench/real" in said
    assert "skipped 1: bulk-approved" in said, "nobody compared that card with the paper card"
    assert not any(n in said for n in names) and "card" + str(keep) not in said and str(out) not in said
    assert names[1] in (out / "details.txt").read_text(encoding="utf-8")
    assert adm.post(f"/api/admin/cards/{leave}/delete", json={"confirm": leave}).status_code == 200
    copy(b)
    rc, said = score(b)
    assert rc == 0 and "Whole cards right: 0 of 1" in said and "Removed 1 copies" in said
    assert _photos(out) == set(json.loads((out / "gt.json").read_text()))
    left = b"".join((out / fn).read_bytes() for fn in os.listdir(out))
    assert names[0].encode() in left and names[1].encode() not in left
    for cid in (keep, bulk):
        assert adm.post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
    copy(b)
    assert score(b)[0] == 2  # nothing left to score, and the last name is gone all the same
    assert not _photos(out) and names[0].encode() not in b"".join((out / fn).read_bytes() for fn in os.listdir(out))


def test_only_the_chosen_batch_is_scored(env, mine):
    copy, score, out = mine
    old, new = ("set " + uuid.uuid4().hex[:6] for _ in range(2))
    _approve(env, 3, old)
    _approve(env, 1, new)
    copy(old, new)
    assert "Whole cards right: 0 of 3" in score(old)[1] and len(_photos(out)) == 3
    assert "Whole cards right: 0 of 1" in score(new)[1]
    assert len(_photos(out)) == 4, "the other batch's copies stay for its next run"
    assert "Whole cards right: 0 of 3" in score(old)[1]


def test_scoring_counts_only_this_runs_approved_cards_and_timing(env, mine):
    copy, score, _ = mine
    b = "timed " + uuid.uuid4().hex[:6]
    ids = [_card(env["ui"], env["store"], b) for _ in range(2)]
    for cid, duration in zip(ids, [2000, 8000], strict=True):
        decision = {"status": "approved", "crm_action": "create_new", "review_ms": duration}
        assert env["rev"].post(f"/api/cards/{cid}", json=decision).status_code == 200
    copy(b)
    said = score(b)[1]
    assert "Visible time on final approval visit" in said and "median 5.0s on 2 timed cards, p95 8.0s" in said
    reopen = {"status": "pending", "confirm_redecide": True}
    assert env["rev"].post(f"/api/cards/{ids[1]}", json=reopen).status_code == 200
    copy(b)
    said = score(b)[1]
    assert "Whole cards right: 0 of 1" in said and "median 2.0s" in said


def test_scoring_does_not_copy_a_different_batch_whose_id_matches_the_label(env, mine):
    copy, score, out = mine
    label, other = ("set " + uuid.uuid4().hex[:6] for _ in range(2))
    _approve(env, 1, label)
    (cid,), _ = _approve(env, 1, other)
    env["ui"].set_meta(cid, batch=label)
    copy(label, other)
    assert "Whole cards right: 0 of 1" in score(label)[1]
    assert len(_photos(out)) == 1


def test_copies_stay_while_any_scanner_on_the_computer_has_the_card(env, mine, tmp_path):
    copy, score, out = mine
    old, new = ("set " + uuid.uuid4().hex[:6] for _ in range(2))
    _approve(env, 2, old)
    ids, _ = _approve(env, 1, new)
    copy(new, to="installed")
    copy(old)
    with contextlib.closing(X.connect(tmp_path / "data" / "cards.db")) as c, pytest.raises(sqlite3.OperationalError):
        c.execute("DELETE FROM cards")  # opened for reading only
    assert "Whole cards right: 0 of 2" in score(old)[1]
    photos = _photos(out)
    # a card of the other scanner with the number of one of these cards
    with sqlite3.connect(tmp_path / "installed" / "cards.db") as c:
        c.execute("UPDATE cards SET id=? WHERE id=?", (ids[0] - 1, ids[0]))
        c.execute("UPDATE card_meta SET card_id=? WHERE card_id=?", (ids[0] - 1, ids[0]))
    c.close()
    for wrong in (old[:-1], new[:-1]):  # mistyped
        rc, said = score(wrong)
        assert rc == 2 and "no batch named" in said and "Removed" not in said and _photos(out) == photos
    assert score(old, "--data-dir", str(tmp_path / "installed"))[0] == 2 and _photos(out) == photos
    assert "Whole cards right: 0 of 1" in score(new)[1] and _photos(out) > photos
    (tmp_path / "data" / "cards.db").write_bytes(b"not a database " * 99)
    rc, said = score(new)
    assert rc == 2 and "can't be read" in said and _photos(out) > photos


def test_own_cards_are_never_written_where_git_would_track_them(monkeypatch, tmp_path):
    assert not X.inside_repo_unignored(os.path.join(ROOT, "bench", "real"))

    def no_git(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(X.subprocess, "run", no_git)
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(X, "ROOT", str(tmp_path))
    assert not X.inside_repo_unignored(str(tmp_path / "bench" / "real"))
    assert X.inside_repo_unignored(str(tmp_path / "bench"))
    (tmp_path / ".git").rmdir()  # a downloaded copy: there is nothing to commit to
    assert not X.inside_repo_unignored(str(tmp_path / "bench" / "real"))


def test_paired_ai_mode_compares_eligible_photos_without_retaining_new_copies(env, mine, monkeypatch):
    from app import vlm
    import score_my_cards as scorer

    copy, score, out = mine
    b = "paired cards " + uuid.uuid4().hex[:6]
    ids, names = _approve(env, 2, b)
    _card(env["ui"], env["store"], b)
    copy(b)
    monkeypatch.setattr(vlm, "available", lambda: True)
    monkeypatch.setattr(vlm, "_local", lambda: True)
    seen = []
    monkeypatch.setattr(
        scorer, "compare_ai", lambda folder, records, **kw: seen.extend(r["gt"]["card_id"] for r in records) or 0
    )
    rc, text = score(b, "--compare-ai")
    assert rc == 0 and sorted(seen) == sorted(ids)
    assert not out.exists() and not any(name in text for name in names)
    monkeypatch.setattr(vlm, "_local", lambda: False)
    assert score(b, "--compare-ai")[0] == 2
    assert len(seen) == 2


def test_paired_ai_mode_reports_missing_files_even_before_extraction(env, mine, monkeypatch, tmp_path):
    from app import pipeline, vlm

    copy, score, out = mine
    b = "partial " + uuid.uuid4().hex[:6]
    ids, names = _approve(env, 2, b)
    copy(b)
    monkeypatch.setattr(vlm, "available", lambda: True)
    monkeypatch.setattr(vlm, "_local", lambda: True)
    monkeypatch.setattr(vlm, "extract", lambda *args: ANN)
    monkeypatch.setattr(pipeline, "scan", lambda *args, **kw: {"fields": _sure(ANN), "text": "example"})
    for i, cid in enumerate(ids):
        (tmp_path / "data" / "uploads" / env["store"].get(cid)["image"]).unlink()
        rc, text = score(b, "--compare-ai")
        assert rc == i + 1
        assert f"Comparable photos {1 - i}" in text and f"Missing photos {i + 1}" in text
        assert not out.exists() and not any(name in text for name in names)
