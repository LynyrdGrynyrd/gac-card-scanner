"""Knots untangled in 2026-12 (docs/knots.md): one test per knot whose fix can be seen from outside."""

import csv, os, subprocess, sys
from app import mctrade_export as M

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_dryrun_reads_the_check_column(tmp_path):
    """Knot 1: the export renamed NeedsAttention to Check in v0.3.0; the dry run kept reading the old name, so a card
    approved anyway was never NEEDS REVIEW in its plan."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(M.FALLBACK)
    ws.append(
        [
            {"IndFirstName": "Ann", "IndLastName": "Lawson", "OrgName": "L Co", "IndEmail": "ann@lco.example"}.get(
                h, ""
            )
            for h in M.FALLBACK
        ]
    )
    wb.save(tmp_path / "GAC-MCTrade-x.xlsx")
    with open(tmp_path / "GAC-MCTrade-x-extra-columns.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ScanCardID", "InImportFile", "FirstName", "LastName", "AllEmails", "MCTradeAction", "Check"])
        w.writerow(
            [26, "yes", "Ann", "Lawson", "ann@lco.example", "create new", "APPROVED ANYWAY by DT: mobile smudged"]
        )
    out = subprocess.run(
        [
            sys.executable,
            os.path.join(ROOT, "mctrade-dryrun", "dryrun.py"),
            "--export",
            str(tmp_path / "GAC-MCTrade-x.xlsx"),
            "--out",
            str(tmp_path / "o"),
            "--run",
            "t",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    md = open(tmp_path / "o" / "t" / "match_report.md", encoding="utf-8").read()
    assert "Scanner flagged this card: APPROVED ANYWAY by DT: mobile smudged" in md, md


def test_dryrun_finds_the_companions_under_the_names_the_app_gives(env, tmp_path):
    """Knot 1 follow-up: the Check notes are in the extra-columns CSV, and the dry run looked for it (and for the UPDATES
    file) under the names from before v0.4.6 (no IMPORT-ME_ / NOT-FOR-IMPORT_). With the files as downloaded it found
    neither, so a card approved anyway was still not marked NEEDS REVIEW. The names here come from the app."""
    from openpyxl import Workbook

    ui = env["ui"]

    def run(folder, name, tag):
        out = subprocess.run(
            [sys.executable, os.path.join(ROOT, "mctrade-dryrun", "dryrun.py")]
            + ["--export", str(folder / name), "--out", str(tmp_path / "o"), "--run", tag],
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert out.returncode == 0, out.stderr
        return out.stdout, open(tmp_path / "o" / tag / "match_report.md", encoding="utf-8").read()

    def book(path, first, last, email):
        wb = Workbook()
        wb.active.append(M.FALLBACK)
        row = {"IndFirstName": first, "IndLastName": last, "OrgName": f"{last} Co", "IndEmail": email}
        wb.active.append([row.get(h, "") for h in M.FALLBACK])
        wb.save(path)
        wb.close()

    for status in ("approved_new", "approved"):  # 'new' is dropped from the name of the UPDATES file, 'approved' is not
        d = tmp_path / status
        d.mkdir()
        main = ui._fname("contacts-for-MC-Trade", status, "xlsx", "Knot Expo")
        upd = ui.comp_name(main, "-UPDATES.xlsx")
        assert main.startswith("IMPORT-ME_") and upd.startswith("IMPORT-ME-UPDATES_")
        book(d / main, "Ann", "Lawson", "ann@lawson.example")
        book(d / upd, "Bo", "Quill", "bo@quill.example")
        out, md = run(d, main, status + "1")
        assert "Ann Lawson" in md and "Bo Quill" in md, md  # the UPDATES file is read along with the main one
        assert "NOT-FOR-IMPORT_" in out and "not found" in out and "approved anyway" in out, out
        with open(d / ui.comp_name(main, "-extra-columns.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["ScanCardID", "InImportFile", "FirstName", "LastName", "AllEmails", "MCTradeAction", "Check"])
            w.writerow(
                [26, "yes", "Ann", "Lawson", "ann@lawson.example", "create new", "APPROVED ANYWAY by DT: smudged"]
            )
            w.writerow([27, "updates file", "Bo", "Quill", "bo@quill.example", "", "APPROVED ANYWAY by DT: torn"])
        out, md = run(d, main, status + "2")
        assert "not found" not in out and "NEEDS REVIEW 2" in out, out
        assert "Scanner flagged this card: APPROVED ANYWAY by DT: smudged" in md and "DT: torn" in md, md
        out, md = run(d, upd, status + "3")  # the UPDATES file on its own
        assert "not found" not in out and "Ann Lawson" not in md and "DT: torn" in md, (out, md)


def test_contacts_name_hint_follows_the_loaded_list(env, monkeypatch):
    """Knot 3: the lookup of a contact by name was kept under id(list) without holding the list, so a later list that reused
    a freed list's id got the old names (people from a removed contacts file). Forcing equal ids shows it."""
    from test_app import mk
    from app import crm_source

    ui, store = env["ui"], env["store"]
    cid = mk(ui, store, first_name="Quintus", last_name="Marlowe", emails=["qm@knot3.example"], company="Knot Three Co")

    def hint(rows):
        monkeypatch.setattr(crm_source, "real", lambda: rows)
        c = store.get(cid)
        d = ui.dupes(c, *ui._active())
        assert [x["code"] for x in ui.attention(c, d)].count("dup_crm") == 1
        return [x["profile_id"] for x in d["crm"]]

    row = {"organization": "Elsewhere Ltd", "email": "q@elsewhere.example", "phone": ""}
    old = [row | {"profile_id": "A-1", "first_name": "Quintus", "last_name": "Marlowe"}]
    new = [row | {"profile_id": "B-2", "first_name": "Quintus", "last_name": "Marlowe"}]
    monkeypatch.setattr(ui, "id", lambda o: 1, raising=False)  # every list gets the same id(), as a recycled one can
    assert hint(old) == ["A-1"]  # by the name alone
    assert hint(new) == ["B-2"]


def test_importing_main_starts_no_memory_watcher_and_ui_drops_its_own_caches():
    """Knot 6: importing app.main started the memory-watch thread (CLAUDE.md: importing app.main has no side effects) and
    the watcher reset ui's private caches itself. It now starts with serving, and ui.drop_caches() does the reset."""
    import importlib, sys, threading
    from app import main, ui  # noqa: F401  (loaded once, so the re-import below is the one measured)

    had = {t.ident for t in threading.enumerate() if t.name == "mem-watch"}
    saved = sys.modules.pop("app.main")
    try:
        importlib.import_module("app.main")
        assert not [t for t in threading.enumerate() if t.name == "mem-watch" and t.ident not in had]
    finally:
        sys.modules["app.main"] = saved
    ui._DC["ctx"] = {"sig": "x"}
    ui.drop_caches()
    assert ui._DC["ctx"] is None and ui._DC["refs"] == {}


def test_browser_core_imports_no_page():
    """Knot 7: core/api.js imported the Scan page and core/store.js the Review page, a loop through every page; pages
    now register their part with core (onSignInLost, onDraftVals) instead."""
    import glob, re

    core = os.path.join(ROOT, "app", "static", "ui", "core")
    bad = [
        (os.path.basename(p), m)
        for p in glob.glob(os.path.join(core, "*.js"))
        for m in re.findall(r'^import .* from "([^"]+)"', open(p, encoding="utf-8").read(), re.M)
        if not m.startswith("./")
    ]
    assert not bad, bad


def test_privacy_clears_export_and_phone_state_through_their_owners(env):
    """Knot 11: privacy.py cleared exporting's person-key caches and pruned phone's throttle table by reaching into them;
    each module now does its own (exporting.forget_people, phone.prune_bad). A delete on request must still empty the
    caches that hold the person's keys, and memory pruning must still drop old throttle entries only."""
    import time
    from test_app import mk
    from app import exporting, phone

    ui, st, adm = env["ui"], env["store"], env["adm"]
    cid = mk(ui, st, first_name="Knot", last_name="Eleven", emails=["k11@knot11.example"])
    exporting._PEOPLE_CACHE[-11] = {"e:k11@knot11.example"}
    exporting._IDX_CACHE.update(sig=("k11",), val=([], []))
    assert adm.post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
    assert -11 not in exporting._PEOPLE_CACHE and exporting._IDX_CACHE["sig"] is None
    now = time.time()
    phone._BAD.update({"10.11.0.1": [now - 120], "10.11.0.2": [now - 5]})
    try:
        ui.prune_memory(now)
        assert "10.11.0.1" not in phone._BAD and "10.11.0.2" in phone._BAD
    finally:
        for ip in ("10.11.0.1", "10.11.0.2"):
            phone._BAD.pop(ip, None)


def test_no_switched_off_conditions():
    """Knot 12: 'if True:' blocks and 'and False' / 'or True' clauses were left over from old switches. None come back."""
    import glob, re

    hits = [
        f"{os.path.basename(p)}:{i}"
        for p in glob.glob(os.path.join(ROOT, "app", "*.py"))
        for i, ln in enumerate(open(p, encoding="utf-8"), 1)
        if re.search(r"\bif (True|False):|\band False\b|\bor True\b", ln.split("  #")[0])
    ]
    assert not hits, hits


def test_health_reports_memory_on_every_system(env):
    """Knot 2: app/main.py read memory from /proc only, so on Windows and macOS the memory guard never fired and /health
    said rss_mb null. It now uses reader._rss_mb, which reads memory on all three."""
    import app.main
    from fastapi.testclient import TestClient

    r = TestClient(app.main.app).get("/health").json()["rss_mb"]
    assert isinstance(r, int) and r > 0, r


def test_one_name_key(env):
    """Knot 5: four 'same name' rules had drifted apart (José = Jose in some and not others, Łukasz lost its ł in two,
    a name in Chinese had no name at all in the MC Trade match). One rule now, mctrade_sync.name_key, used by every check.
    (env loads app.ui first: app.exporting can't be imported before it, so without env this test fails when run alone.)"""
    from app import exporting, mctrade_export, mctrade_sync as S, ui

    k = S.name_key
    assert k("José  GARCÍA") == k("jose garcia") == "jose garcia" and k(None) == ""
    assert (
        k("Straße") == k("strasse")
        and k("O'Brien") == k("OBrien")
        and k("Łukasz") == k("LUKASZ") == "lukasz"
        and k("王伟") != k("李伟")
    )
    assert not hasattr(mctrade_export, "_nm") and not hasattr(S, "_nname")
    assert ui._nm({"first_name": "José", "last_name": "O'Brien"}) == ui._nm(
        {"first_name": "Jose", "last_name": "OBrien"}
    )
    co = {"company": "Knot Five Co"}
    assert exporting.card_keys({"fields": {"first_name": "Łukasz", "last_name": "Nowak"} | co}) != exporting.card_keys(
        {"fields": {"first_name": "Ukasz", "last_name": "Nowak"} | co}
    )
    crm = [{"profile_id": "K5", "first_name": "王", "last_name": "伟", "organization": "", "phone": "", "email": ""}]
    assert [m["profile_id"] for m in S.match({"first_name": "王", "last_name": "伟"}, crm)] == ["K5"]
    assert S.match({"first_name": "李", "last_name": "伟"}, crm) == []


def test_letters_without_a_separate_accent_still_stop_the_second_approve(env):
    """Knot 5 follow-up: ł, ø, đ, æ, ı and the like are letters of their own, not a letter plus an accent. While the key
    kept them, 'Søren Hansen' and 'Soren Hansen' at one company were no longer look-alikes: both could be approved and
    both went to MC Trade as new contacts. Both spellings give one key now, so the second Approve asks."""
    from test_app import mk
    from app import mctrade_sync as S

    ui, st, rev = env["ui"], env["store"], env["rev"]
    pairs = [
        ("Søren Hansen", "Soren Hansen"),
        ("ŁUKASZ NOWAK", "Lukasz Nowak"),
        ("Đorđe Petrović", "Dorde Petrovic"),
        ("Ægir Næss", "Aegir Naess"),
        ("Işık Yıldız", "Isik Yildiz"),
        ("Þórður Guðmundsson", "Thordur Gudmundsson"),
    ]
    for i, (a, b) in enumerate(pairs):
        assert S.name_key(a) == S.name_key(b) == b.lower(), (a, b)
        co, bt = f"Knot Letters {'ABCDEF'[i]} Company", f"knot5-letters-{i}"
        ids = []
        for n, em in ((a, []), (b, [f"p{i}@knot5l{i}.example"])):  # no shared email or phone: only name + company match
            fn, ln = n.split()
            ids.append(mk(ui, st, first_name=fn, last_name=ln, company=co, emails=em, website=""))
            ui.set_meta(ids[-1], batch=bt, batch_label=bt)
        ok = {"status": "approved", "override_reason": "no email on the card", "crm_action": "create_new"}
        assert rev.post(f"/api/cards/{ids[0]}", json=ok).status_code == 200, a
        r = rev.post(f"/api/cards/{ids[1]}", json=ok)
        assert r.status_code == 409 and f"#{ids[0]}" in r.json()["error"], (b, r.status_code, r.text[:300])


def test_plain_names_keep_their_keys(env):  # env: see test_one_name_key
    """Knot 5: export records store name keys. For a name in plain ASCII the key is byte-identical before and after, so
    'already exported' is unchanged for it; a name of letters and spaces also keeps its hint and MC Trade keys."""
    import json, re
    from app import exporting, mctrade_sync as S, ui

    old_stored = lambda s: re.sub(
        r"[^a-z0-9]+", "", S.fold(s).lower()
    )  # the rules before 2026-12, kept here as the reference
    old_hint = lambda s: re.sub(r"\s+", " ", s.strip().lower())
    old_crm = lambda s: " ".join(re.sub(r"[^a-z ]", "", S.fold(s).lower()).split())
    names = [
        (f["first_name"], f["last_name"])
        for p in ("ground_truth.json", "synth2_gt.json")
        for f in json.load(open(os.path.join(ROOT, "tests", p), encoding="utf-8")).values()
    ]
    stored = [(a, b) for a, b in names if f"{a}{b}".isascii()]
    plain = [(a, b) for a, b in names if re.fullmatch(r"[A-Za-z ]+", f"{a} {b}")]
    assert len(names) == 57 and len(stored) == 57 and len(plain) >= 50, (len(names), len(stored), len(plain))
    for a, b in stored:
        assert exporting._nm(f"{a}{b}") == old_stored(f"{a}{b}"), (a, b)
    for a, b in plain:
        assert (
            ui._nm({"first_name": a, "last_name": b})
            == old_hint(f"{a} {b}")
            == S.name_key(f"{a} {b}")
            == old_crm(f"{a} {b}")
        ), (a, b)


def _old_export(ui, people, card_ids=(), stored=None):
    import json, time

    with ui.db() as x:
        return x.execute(
            "INSERT INTO exports(ts, username, kind, filename, card_ids, stored, people) VALUES(?,?,?,?,?,?,?)",
            (
                time.time(),
                "admin",
                "xlsx",
                stored or "knot5.xlsx",
                json.dumps(list(card_ids)),
                stored,
                json.dumps(people),
            ),
        ).lastrowid


def test_old_export_record_finds_a_cut_short_name_through_its_file(env):
    """Knot 5: a record written before 2026-12 stored 'Łukasz Nowak' as 'n:ukasznowak|...', and today's key is
    'lukasznowak'. The record is not rewritten; while its stored file exists, the file's rows give today's keys."""
    import json
    from openpyxl import Workbook
    from test_app import mk
    from app import exporting

    ui, st = env["ui"], env["store"]
    cid = mk(ui, st, first_name="Łukasz", last_name="Nowak", company="Knot Five Works", emails=[])
    fn = "knot5-before-2026-12.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["IndFirstName", "IndLastName", "OrgName", "IndEmail"])
    ws.append(["Łukasz", "Nowak", "Knot Five Works", ""])
    wb.save(os.path.join(ui.EXP, fn))
    wb.close()
    eid = _old_export(ui, ["n:ukasznowak|knotfiveworks"], stored=fn)
    try:
        ex, own = exporting.sent_record(st.get(cid), {})
        assert ex and ex["id"] == eid and not own
        assert json.loads(ui.db().execute("SELECT people FROM exports WHERE id=?", (eid,)).fetchone()["people"]) == [
            "n:ukasznowak|knotfiveworks"
        ]
    finally:
        with ui.db() as x:
            x.execute("DELETE FROM exports WHERE id=?", (eid,))
        os.remove(os.path.join(ui.EXP, fn))
        exporting.forget_people()  # the exports id can be reused


def test_old_export_record_is_still_found_after_its_file_expired(env):
    """Knot 5 follow-up: the stored copy of an export is deleted after 30 days and the record keeps only the key an older
    version wrote ('Łukasz' as 'ukasz'). Only the email matched then, so the same person without one was sent to MC Trade
    again. The old form is looked up too, but only in records whose file is gone: a file gives today's exact keys."""
    from openpyxl import Workbook
    from test_app import mk
    from app import exporting

    ui, st = env["ui"], env["store"]
    co = "Knot Five Expired Works"
    cid = mk(ui, st, first_name="Łukasz", last_name="Weiß", company=co, emails=[])
    li = mk(ui, st, first_name="李", last_name="Wang", company=co, emails=[])  # the old key was 'wang' for both of them
    fn = "knot5-expires.xlsx"
    wb = Workbook()
    wb.active.append(["IndFirstName", "IndLastName", "OrgName", "IndEmail"])
    wb.active.append(["Łukasz", "Weiß", co, ""])
    wb.active.append(["伟", "Wang", co, ""])
    wb.save(os.path.join(ui.EXP, fn))
    wb.close()
    ids = [_old_export(ui, ["n:ukaszwei|knotfiveexpiredworks", "n:wang|knotfiveexpiredworks"], stored=fn)]
    find = lambda c: (exporting.sent_record(st.get(c), {})[0] or {}).get("id")
    try:
        assert find(cid) == ids[0] and find(li) is None  # the file says who was in it
        os.remove(os.path.join(ui.EXP, fn))  # what privacy.apply_retention does after export_retention_days
        with ui.db() as x:
            x.execute("UPDATE exports SET stored=NULL WHERE id=?", (ids[0],))
        # a later export makes the index read the records again, in the process that had read the file before
        ids.append(_old_export(ui, ["n:someoneelse|knotfiveothers"]))
        assert find(cid) == ids[0]
        exporting.forget_people()  # as after a restart
        assert find(cid) == ids[0]
        with ui.db() as x:  # a record of the current version holds today's keys and is matched by those only
            x.execute(
                "UPDATE exports SET people=? WHERE id=?",
                ('["n:lukaszweiss|knotfiveexpiredworks", "n:伟wang|knotfiveexpiredworks"]', ids[0]),
            )
        exporting.forget_people()
        assert find(cid) == ids[0] and find(li) is None
    finally:
        with ui.db() as x:
            x.executemany("DELETE FROM exports WHERE id=?", [(i,) for i in ids])
        exporting.forget_people()


def test_delete_on_request_removes_old_form_keys(env):
    """Knot 5: delete on request finds the person's keys in export records in every form a version stored: today's, the
    one before 2026-12 ('Łukasz' as 'ukasz') and the raw one before v0.4.9. Keys of the record's other cards stay."""
    import json
    from test_app import mk
    from app import exporting

    ui, st, adm = env["ui"], env["store"], env["adm"]
    cid = mk(
        ui, st, first_name="Łukasz", last_name="Kowal", company="Knot Five Delete Co", emails=["lk@knot5d.example"]
    )
    oth = mk(ui, st, first_name="Zofia", last_name="Kowal", company="Knot Five Delete Co", emails=["zk@knot5d.example"])
    keep = ["e:zk@knot5d.example", "n:zofiakowal|knotfivedelete"]
    eid = _old_export(
        ui,
        ["n:ukaszkowal|knotfivedelete", "n:łukaszkowal|knotfivedelete", "e:LK+old@Knot5D.example"] + keep,
        card_ids=[cid, oth],
    )
    try:
        assert adm.post(f"/api/admin/cards/{cid}/delete", json={"confirm": cid}).status_code == 200
        assert json.loads(ui.db().execute("SELECT people FROM exports WHERE id=?", (eid,)).fetchone()["people"]) == keep
    finally:
        with ui.db() as x:
            x.execute("DELETE FROM exports WHERE id=?", (eid,))
        exporting.forget_people()


def test_same_name_line_shows_the_name_on_the_card(env, monkeypatch):
    """Knot 5 follow-up: 'Check, same name' in the READ-ME printed the comparison key ('Jose Obrien'), which a search in the
    file or the CSV can't find. It shows the first card's own name; the cards are still grouped by the key."""
    from app import crm_source

    ui = env["ui"]
    c = lambda i, a, b: {"id": i, "fields": {"first_name": a, "last_name": b}}
    sel = [c(1, "José", "O'Brien"), c(2, "Jose", "OBrien"), c(3, "Mary Ann", "Van der Berg"), c(4, "Søren", "Berg")]
    assert [(g["name"], g["cards"]) for g in ui.same_names(sel)] == [("José O'Brien", [1, 2])]
    row = {"profile_id": "K5-1", "first_name": "mary ann", "last_name": "van der berg"}
    monkeypatch.setattr(crm_source, "real", lambda: [row])
    g = [x for x in ui.same_names(sel) if x["with"] == "contacts"]
    assert [(x["name"], x["cards"], x["profiles"]) for x in g] == [("Mary Ann Van der Berg", [3], ["K5-1"])]
