"""2026-12: the reading score counts only what is printed on the card, fails on wrong values nothing marks, prints totals
that hold no card details, and scores the Chamber's own cards with one command."""

import json, os, shutil, sqlite3, sys, uuid

import pytest
from test_extract_eval_set import _card

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "bench"))
import eval_bench as E  # noqa: E402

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
    """score() copies the app's data to a folder of its own, scores the batch in it and returns (exit code, printed text)"""
    import score_my_cards as S
    from app import pipeline, store, ui

    data, out = tmp_path / "data", tmp_path / "real"
    (data / "uploads").mkdir(parents=True)
    monkeypatch.setattr(S, "OUT", str(out))
    monkeypatch.setenv("GAC_DATA_DIR", os.environ["GAC_DATA_DIR"])  # put back afterwards
    monkeypatch.delenv("GAC_DB", raising=False)

    def scan(photo, **k):
        assert os.environ["GAC_DATA_DIR"] != str(data), "the app's code must not open the real database"
        return {"fields": _sure(ANN)}

    monkeypatch.setattr(pipeline, "scan", scan)

    def score(batch):
        src, dst = sqlite3.connect(store.DB), sqlite3.connect(data / "cards.db")
        src.backup(dst)
        rows = dst.execute(
            "SELECT c.image FROM cards c JOIN card_meta m ON m.card_id=c.id WHERE m.batch_label=?", (batch,)
        )
        for (img,) in rows.fetchall():
            shutil.copy2(os.path.join(ui.UP, img), data / "uploads" / img)
        src.close(), dst.close()
        before = (data / "cards.db").read_bytes()
        rc = S.main(["--data-dir", str(data), "--batch", batch.upper()])
        assert (data / "cards.db").read_bytes() == before
        return rc, capsys.readouterr().out

    return score, out


def test_one_command_scores_the_approved_cards_and_forgets_deleted_ones(env, mine):
    ui, store, rev, adm = env["ui"], env["store"], env["rev"], env["adm"]
    score, out = mine
    b = "test cards " + uuid.uuid4().hex[:6]
    keep, leave, waiting = (_card(ui, store, b) for _ in range(3))
    for cid in (keep, leave):
        assert rev.post(f"/api/cards/{cid}", json={"status": "approved", "crm_action": "create_new"}).status_code == 200
    names = [store.get(cid)["fields"]["last_name"] for cid in (keep, leave)]
    rc, said = score(b)
    assert rc == 0 and "Whole cards right: 0 of 2" in said and "delete bench/real" in said
    assert not any(n in said for n in names) and "card" + str(keep) not in said and str(out) not in said
    assert names[1] in (out / "details.txt").read_text(encoding="utf-8")
    assert adm.post(f"/api/admin/cards/{leave}/delete", json={"confirm": leave}).status_code == 200
    rc, said = score(b)
    assert rc == 0 and "Whole cards right: 0 of 1" in said and "Removed 1 copies" in said
    assert [fn for fn in os.listdir(out) if fn.startswith("card")] == list(json.loads((out / "gt.json").read_text()))
    left = b"".join((out / fn).read_bytes() for fn in os.listdir(out))
    assert names[0].encode() in left and names[1].encode() not in left


def test_own_cards_are_never_written_where_git_would_track_them(monkeypatch, tmp_path):
    import extract_eval_set as X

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
