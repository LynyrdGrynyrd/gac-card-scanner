"""The rules between a card and the file that leaves the scanner (2026-12): approving several cards at once, merging, Undo, and
what goes into an export, to whom. Each test is about a rule that could be taken out of the app without any other test
noticing. All of them worked when these were written. Made-up people only."""

import csv, io, itertools, json, os, re, time
import pytest
from test_app import mk, sent

_PEOPLE = itertools.product(
    "Alba Bruno Clara Dario Edda Falk Gerta Heiko Ilse Jorun".split(),
    "Aldermoor Brackenhurst Cottersby Dunmarrow Elverstone Fennimoor Garrowby Hathersage Ivershaw Kestrelby".split(),
)


# ---------------------------------------------------------------- one way to do each thing
def person(**more):
    """The details of somebody no other card resembles."""
    first, last = next(_PEOPLE)
    dom = f"{last}-{first}.example.com".lower()
    return dict(first_name=first, last_name=last, company=f"{last} {first} Mill", emails=[f"{first.lower()}@{dom}"], website=dom) | more  # fmt: skip


def card(env, batch, status=None, owner="rev", **f):
    """A card of a person of its own, scanned by `owner` in their batch."""
    ui, st = env["ui"], env["store"]
    who = dict(env["store"].db().execute("SELECT * FROM users WHERE username=?", (owner,)).fetchone())
    cid = mk(ui, st, by=who["initials"], **person(**f))
    ui.set_meta(cid, batch=batch, batch_label=batch)
    ui.claim_batch(batch, who)
    if status:
        st.update(cid, status=status, reviewer=who["initials"])
    return cid


def save(who, cid, **body):
    return who.post(f"/api/cards/{cid}", json=body)


def bulk(who, ids, status="approved", **body):
    r = who.post("/api/cards-bulk", json={"ids": ids, "status": status, **body})
    assert r.status_code == 200, r.text
    return r.json()


def export(who, batch, kind="xlsx", status="approved_new", **q):
    """The only place that knows how an export is asked for (also for test_protect_delete.py and test_schema.py)."""
    return who.get(f"/api/export/{kind}", params={"status": status, "batch": batch} | q)


def record(env, r):
    """What the scanner keeps about an export it has just made."""
    assert r.status_code == 200 and "X-Export-Id" in r.headers, r.text[:300]
    x = env["store"].db().execute("SELECT * FROM exports WHERE id=?", (int(r.headers["X-Export-Id"]),)).fetchone()
    return dict(x) | {"cards": json.loads(x["card_ids"])}


def files(env, rec):
    """{name: its cells} of every file that was stored for an export (a text file is one cell)."""
    from openpyxl import load_workbook

    out = {}
    for n in sorted(n for n in os.listdir(env["ui"].EXP) if n.startswith(rec["stored"])):
        p = os.path.join(env["ui"].EXP, n)
        if n.endswith(".xlsx"):
            wb = load_workbook(p)
            out[n] = [c for ws in wb for row in ws.iter_rows() for c in row]
            wb.close()
            continue
        with open(p, encoding="utf-8-sig", newline="") as fh:
            out[n] = [v for row in csv.reader(fh) for v in row] if n.endswith(".csv") else [fh.read()]
    return out


def fields(env, cid):
    return env["store"].get(cid)["fields"]


# ---------------------------------------------------------------- several cards at once
def test_bulk_leaves_alone_what_is_decided_doubtful_or_not_seen(env):
    st, rev, twin = env["store"], env["rev"], person()
    twins = [card(env, "px-bulk", **twin) for _ in range(2)]  # which of the two is it?
    decided, fine = card(env, "px-bulk", status="rejected"), card(env, "px-bulk")
    r = bulk(rev, [*twins, decided, fine], batch="px-bulk")
    assert r["updated"] == [fine] and {x["id"] for x in r["skipped"]} == {*twins, decided}, r
    assert [st.get(i)["status"] for i in (*twins, decided)] == ["pending", "pending", "rejected"]
    # the other way round, too
    assert bulk(rev, [fine], "rejected")["updated"] == [] and st.get(fine)["status"] == "approved"


def test_bulk_needs_the_version_that_was_on_the_screen(env):
    a = card(env, "px-nov")
    r = bulk(env["rev"], [a], "rejected", _nov=True)
    assert r["updated"] == [] and r["skipped"][0]["need"] == "stale" and env["store"].get(a)["status"] == "pending"


def test_bulk_is_all_or_nothing(env, monkeypatch):
    ui, st = env["ui"], env["store"]
    ids, real, n = [card(env, "px-atom") for _ in range(2)], st.update, []

    def breaks_at_the_second(cid, **k):
        n.append(cid)
        if len(n) == 2:
            raise RuntimeError("the disk is full")
        return real(cid, **k)

    monkeypatch.setattr(st, "update", breaks_at_the_second)
    with pytest.raises(RuntimeError):
        bulk(env["rev"], ids, "rejected")
    monkeypatch.undo()
    assert len(n) == 2 and [st.get(i)["status"] for i in ids] == ["pending", "pending"]
    assert not [h for i in ids for h in ui.history(i) if h["action"] == "decision"]


# ---------------------------------------------------------------- approving one card
def test_a_reason_covers_the_values_it_was_given_for(env):
    rev = env["rev"]
    a = card(env, "px-reason", emails=[], phones=[])
    assert save(rev, a, status="approved", crm_action="create_new").json()["need"] == "fix_or_override"
    why = "That is all the card says"
    assert save(rev, a, status="approved", crm_action="create_new", override_reason=why).status_code == 200
    assert save(rev, a, status="approved").status_code == 200  # nothing changed: it still counts
    r = save(rev, a, status="approved", fields={"title": "Something else"})
    assert r.status_code == 422 and r.json()["need"] == "fix_or_override"


# ---------------------------------------------------------------- merging
def _twice(env, batch, kept=None, copy=None):
    """The same person scanned twice in one batch: (the card that stays, the copy)."""
    f = person(phones=[{"type": "work", "number": f"330-555-{7300 + next(_NUM)}"}])
    return card(env, batch, **f | (kept or {})), card(env, batch, **f | (copy or {}))


_NUM = itertools.count()


def merge(env, copy, into):
    r = save(env["rev"], copy, status="rejected", merge_into=into)
    assert r.status_code == 200, r.text


def test_an_exported_card_that_gets_details_from_a_merge_goes_out_again(env):
    ui = env["ui"]
    a, b = _twice(env, "px-mex", {"title": ""}, {"title": "Director"})
    env["store"].update(a, status="approved", reviewer="RR")
    sent(ui, a)
    merge(env, b, a)
    assert fields(env, a)["title"] == "Director" and ui.meta(a)["reexport"]
    assert "reexport_needed" in [h["action"] for h in ui.history(a)]


def test_an_approved_card_is_checked_again_after_a_merge(env, monkeypatch):
    """A merge can bring a value in that the approval never saw."""
    ui, st = env["ui"], env["store"]
    a, b = _twice(env, "px-mre", {"title": ""}, {"title": "Director"})
    st.update(a, status="approved", reviewer="RR")
    real = ui.validate
    monkeypatch.setattr(ui, "validate", lambda f: {"title": "made up"} if f.get("title") == "Director" else real(f))
    merge(env, b, a)
    assert st.get(a)["status"] == "pending"


def test_nobody_merges_into_a_batch_of_somebody_else(env):
    st = env["store"]
    a, b = _twice(env, "px-own")
    r = save(env["adm"], b, status="rejected", merge_into=a)  # an admin sees the batch, but it is not theirs
    assert r.status_code == 422 and r.json()["need"] == "merge_other_user" and st.get(b)["status"] == "pending"


def test_a_value_from_a_merge_is_not_confirmed(env):
    """'Confirmed as correct' was said about the value that was there before."""
    st = env["store"]
    a, b = _twice(env, "px-mco", {"title": "Clerk"}, {"title": "Director"})
    f = fields(env, a) | {"confirmed_ok": {"title": "Clerk", "company": "x"}, "confirmed_by": {"title": "RR"}}
    st.update(a, fields=f)
    r = save(env["rev"], b, status="rejected", merge_into=a, merge_keep={"title": "src"})
    assert r.status_code == 200, r.text
    f = fields(env, a)
    assert f["title"] == "Director" and f["confirmed_ok"] == {"company": "x"} and f["confirmed_by"] == {}


# ---------------------------------------------------------------- Undo
def test_undo_leaves_what_was_decided_or_chosen_later(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    a = card(env, "px-later")
    assert save(rev, a, status="rejected", note="first").status_code == 200
    with ui.db() as c:
        c.execute("UPDATE cards SET note='written later' WHERE id=?", (a,))
    assert rev.post("/api/undo", json={"batch": "px-later"}).status_code == 200
    assert (st.get(a)["note"], st.get(a)["status"]) == ("written later", "pending")

    b = card(env, "px-later2")
    assert save(rev, b, status="approved", crm_action="create_new").status_code == 200
    ui.set_meta(b, crm_action="update_existing")
    assert rev.post("/api/undo", json={"batch": "px-later2"}).status_code == 200
    assert ui.meta(b)["crm_action"] == "update_existing" and st.get(b)["status"] == "pending"


def test_undo_reaches_only_your_own_recent_actions(env, monkeypatch):
    ui, rev = env["ui"], env["rev"]
    a = card(env, "px-mine")
    assert save(env["adm"], a, fields={"title": "By the admin"}).status_code == 200
    assert rev.post("/api/undo", json={"batch": "px-mine"}).status_code in (404, 409)
    assert fields(env, a)["title"] == "By the admin"

    b = card(env, "px-old")
    assert save(rev, b, fields={"title": "Two hours ago"}).status_code == 200
    monkeypatch.setattr(ui, "UNDO_WINDOW", 60)
    with ui.db() as c:  # both after the sign-in, which is a limit of its own
        c.execute("UPDATE actions SET ts=ts-300 WHERE id=(SELECT MAX(id) FROM actions)")
        c.execute("UPDATE sessions SET created=created-1200, last_active=?", (time.time(),))
    assert rev.post("/api/undo", json={"batch": "px-old"}).status_code in (404, 409)
    assert fields(env, b)["title"] == "Two hours ago"


# ---------------------------------------------------------------- what is in the file, and for whom
def test_a_file_holds_the_chosen_batch_and_no_other(env):
    ui, adm = env["ui"], env["adm"]
    a, b = card(env, "px-this", status="approved"), card(env, "px-that", status="approved")
    for kind in ("csv", "vcf", "xlsx"):
        rec = record(env, export(adm, "px-this", kind))
        assert rec["cards"] == [a], kind
        for n, cells in files(env, rec).items():
            assert fields(env, b)["last_name"] not in str([getattr(c, "value", c) for c in cells]), n
    assert not ui.meta(b)["exported"]
    # and "not exported yet" means that
    assert not [k for k in ("csv", "vcf", "xlsx") if "X-Export-Id" in export(adm, "px-this", k).headers]


def test_two_people_marked_different_are_both_in_the_import_file(env):
    """Same name and company, and nothing that says they are one: the reviewer's word counts."""
    f = person(phones=[])
    a = card(env, "px-diff", **f)
    b = card(env, "px-diff", **f | {"emails": [], "phones": [{"type": "work", "number": "330-555-0199"}]})
    for i in (a, b):
        r = save(env["rev"], i, status="approved", crm_action="create_new", keep_apart="all")
        assert r.status_code == 200, r.text
    rec = record(env, export(env["rev"], "px-diff"))
    # the file itself: the list of the export's cards also names those that were left out of it
    assert [c.value for c in files(env, rec)[rec["stored"]]].count(f["last_name"]) == 2


def test_downloading_a_file_again_is_written_to_the_cards(env):
    a = card(env, "px-redo", status="approved")
    rec = record(env, export(env["rev"], "px-redo"))
    assert env["rev"].get(f"/api/exports/{rec['id']}/download").status_code == 200
    assert [h["detail"]["export_id"] for h in env["ui"].history(a) if h["action"] == "redownloaded"] == [rec["id"]]


def test_no_cell_of_any_file_is_a_formula(env):
    odd = card(env, "px-form", status="approved", company="=1+2 Mill", department="=HYPERLINK(1)")
    fine = card(env, "px-form", status="approved")  # one that MC Trade can take, so that there is an import file
    rec = record(env, export(env["adm"], "px-form"))
    assert rec["cards"] == [fine]
    got = files(env, rec)
    for n, cells in got.items():
        if n.endswith(".xlsx"):
            assert not [c.value for c in cells if c.data_type == "f"], n
        else:
            assert not [v for v in cells if v.startswith("=")], n
    assert "'=HYPERLINK(1)" in sum((c for n, c in got.items() if n.endswith(".csv")), []), "the text itself is there"
    r = export(env["adm"], "px-form", "csv", "approved")
    assert str(odd) in r.text and not [v for row in csv.reader(io.StringIO(r.text)) for v in row if v.startswith("=")]


def test_two_files_never_share_a_name(env):
    from app import exporting

    seen = set()
    for _ in range(4):  # within a second, unless the clock moves on just then
        n = exporting._fname("MCTrade", "approved_new", "xlsx", "px names")
        assert n not in seen
        seen.add(n)
        with env["ui"].db() as c:
            c.execute("INSERT INTO exports(ts, filename) VALUES(0, ?)", (n,))
    with env["ui"].db() as c:
        c.execute("DELETE FROM exports WHERE ts=0")


def test_an_old_duplicate_note_stays_in_the_scanner(env):
    a = card(env, "px-note")
    env["store"].update(a, status="approved", reviewer="RR", note="Met at the fair | Duplicate of #12 (details merged)")
    said = str([getattr(c, "value", c) for cells in files(env, record(env, export(env["rev"], "px-note"))).values() for c in cells])  # fmt: skip
    assert "Met at the fair" in said and "Duplicate of #12" not in said


def test_contact_file_says_what_the_card_says():
    """vCard and CSV: both phones in their place, the address, and a ';' in a name is not a new field."""
    from app import export as X

    f = dict(first_name="Ann", last_name="Lee", title="", company="Smith; Jones", emails=[], website="", address="1 Main St")  # fmt: skip
    f["phones"] = [{"type": t, "number": f"330-555-{n}"} for t, n in (("work", "0101"), ("work", "0102"), ("mobile", "0103"))]  # fmt: skip
    c = [{"id": 1, "status": "approved", "fields": f}]
    (row,) = csv.DictReader(io.StringIO(X.to_csv(c).lstrip("\ufeff")))
    assert "0101" in row["work_phone"] and "0103" in row["mobile_phone"], "the first one of a kind"
    v = re.sub(r"\r?\n", "\n", X.to_vcard(c))
    assert "ORG:Smith\\; Jones" in v and "1 Main St" in v and re.search(r"TEL;TYPE=CELL:.*0103", v)


# ---------------------------------------------------------------- the profile in MC Trade
def _profile(pid, **f):
    return dict(profile_id=pid, name=f"{f['first_name']} {f['last_name']}", organization=f.pop("company"), email="", phone="") | f  # fmt: skip


def test_a_profile_number_only_when_it_is_certain(env):
    from app import exporting

    f = person(phones=[{"type": "work", "number": "330-555-0188"}], emails=[])
    who = {k: f[k] for k in ("first_name", "last_name", "company")}
    a, b = (_profile(p, **who, phone="330-555-0188", email=f"{p}@px.example.com") for p in ("P-1", "P-2"))
    c = {"id": 1, "fields": f | {"address": ""}}
    assert exporting.strict_profile_id(c, [a]) == "P-1"
    assert exporting.strict_profile_id(c, [a, b]) is None, "two people it could be"


def test_an_update_goes_out_for_somebody_sent_before(env, monkeypatch):
    """'Already in an earlier import file' keeps a second new row out, not the update of a profile that exists."""
    from app import auth, crm_source

    f = person()
    first = card(env, "px-upd1", status="approved", **f)
    assert record(env, export(env["adm"], "px-upd1"))["cards"] == [first]
    who = {k: f[k] for k in ("first_name", "last_name", "company")}
    rows = [_profile("990077", **who, email=f["emails"][0])]
    info = crm_source.info() | {"real": True, "source": "made-up contacts"}
    monkeypatch.setattr(crm_source, "info", lambda: info)
    monkeypatch.setattr(crm_source, "real", lambda: rows)
    real = auth.get_setting
    monkeypatch.setattr(auth, "get_setting", lambda k, *a: "1" if k == "mctrade_updates_enabled" else real(k, *a))
    again = card(env, "px-upd2", **f | {"title": "Director"})
    # crm_seen: the profile that was on the page, for a server that wants to know which one was meant
    said = dict(crm_action="update_existing", crm_seen=["990077"], confirm_cross_batch=True)
    r = save(env["rev"], again, status="approved", **said)
    assert r.status_code == 200, r.text
    rec = record(env, export(env["adm"], "px-upd2"))
    assert [n for n, cells in files(env, rec).items() if n.endswith(".xlsx") and "990077" in [c.value for c in cells]]
