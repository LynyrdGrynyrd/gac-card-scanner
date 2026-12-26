"""Deleting a person on request, and what the daily clean-up must leave alone or take with it (2026-12). What a delete finds
after merges is in test_privacy.py; here are rules that could be taken out without any other test noticing. All of them worked
when these were written. Made-up people only."""

import json, os, time
import pytest

# the helpers of the big file about deleting ("p" is its fixture: env with a stand-in for reading photos)
from test_privacy import _nothing_left_in_line, _old, delete, found, merge, p, person, save  # noqa: F401
from test_protect_export import export, record


def made(d, tag, kind="xlsx", status="approved_new"):
    """Exports a batch. -> the number of the export"""
    return record(d, export(d["rev"], tag, kind, status))["id"]


def files_of(d, eid):
    """The stored files of one export: the list itself and the ones that go with it."""
    stored = d["ui"].db().execute("SELECT stored FROM exports WHERE id=?", (eid,)).fetchone()[0]
    return [] if not stored else sorted(n for n in os.listdir(d["ui"].EXP) if n.startswith(stored))


@pytest.fixture
def clean_up(p):
    """The daily clean-up. How long photos are kept is set here, so that the default can change."""
    from app import auth

    new = {"retention_enabled": "1", "image_retention_days": "30", "export_retention_days": "30"}
    was = {k: auth.get_setting(k) for k in new}
    for k, v in new.items():
        auth.set_setting(k, v)
    yield p["ui"].purge
    for k, v in was.items():
        auth.set_setting(k, v)


# ---------------------------------------------------------------- on request
def test_a_delete_names_the_card_it_means(p):
    st, adm = p["store"], p["adm"]
    a, b = person(p, "pda", first_name="Zebulon"), person(p, "pda", first_name="Orla")
    for body in ({}, {"confirm": b}, {"confirm": None}):
        assert adm.post(f"/api/admin/cards/{a}/delete", json=body).status_code == 422, body
    assert p["rev"].post(f"/api/admin/cards/{a}/delete", json={"confirm": a}).status_code == 403
    assert st.get(a) and st.get(b)
    delete(p, a)
    assert not st.get(a) and st.get(b)
    # Python takes true for 1, so card number 1 has to refuse it by itself
    assert adm.post("/api/admin/cards/1/delete", json={"confirm": True}).status_code == 422


def test_only_what_was_made_since_the_merge_goes_too(p):
    """The card the person was merged into: a list from before holds nothing of them, a later one and an AI check do."""
    ui, st = p["ui"], p["store"]
    b = person(p, "pdb", first_name="Orla", last_name="Pine", emails=["orla@pdb.example.com"], company="Pine Mill")
    save(p, b, status="approved", crm_action="create_new")
    early = made(p, "pdb")
    a = person(p, "pdb", first_name="Zebulon", emails=["zebulon@marblefinch.example.com"])
    merge(p, a, b)
    ui.set_meta(b, ai_detail=json.dumps({"suggest": {"emails": ["zebulon@marblefinch.example.com"]}}))
    if st.get(b)["status"] != "approved":
        save(p, b, status="approved", crm_action="create_new")
    late = made(p, "pdb", "csv", "approved")
    with open(os.path.join(ui.EXP, files_of(p, late)[0]), encoding="utf-8-sig") as fh:
        assert "marblefinch" in fh.read()
    assert files_of(p, early)
    r = delete(p, a)
    assert r["export_copies_deleted"] == 1 and files_of(p, early) and not files_of(p, late)
    assert found(p, "marblefinch") == []


def test_what_somebody_else_shares_stays(p):
    """An office address on two cards: the export still knows that the other person was in it."""
    ui = p["ui"]
    both = {"company": "Larkspur Office", "emails": ["office@pdc.example.com"]}
    a = person(p, "pdc", first_name="Zebulon", last_name="Marblefinch", **both)
    b = person(p, "pdc", first_name="Maren", last_name="Pine", **both)
    ui.set_meta(b, sha256="another photo")
    people = ["e:office@pdc.example.com", "n:marenpine|larkspuroffice", "n:zebulonmarblefinch|larkspuroffice"]
    with ui.db() as c:
        eid = c.execute(
            "INSERT INTO exports(ts, kind, card_ids, people) VALUES(?, 'xlsx', ?, ?)",
            (time.time(), json.dumps([a, b]), json.dumps(people)),
        ).lastrowid
    delete(p, a)
    left = ui.db().execute("SELECT people FROM exports WHERE id=?", (eid,)).fetchone()[0]
    assert json.loads(left) == people[:2]


# ---------------------------------------------------------------- the daily clean-up
def test_the_clean_up_leaves_photos_of_undecided_cards(p, clean_up):
    ui, st = p["ui"], p["store"]
    done, wait = person(p, "pdd", first_name="Orla"), person(p, "pdd", first_name="Ida")
    for i in (done, wait):
        _old(ui, i)
        path = os.path.join(ui.UP, st.get(i)["image"])
        os.utime(path, (1, 1))
    st.update(wait, status="pending")
    photos = {i: st.get(i)["image"] for i in (done, wait)}
    clean_up()
    assert photos[done] not in os.listdir(ui.UP) and st.get(done)["image"] == ""
    assert photos[wait] in os.listdir(ui.UP) and st.get(wait)["image"] == photos[wait]
    assert ui.history(done)[-1]["action"] == "photo_deleted" and st.get(done)["fields"]["first_name"] == "Orla"


def test_the_clean_up_takes_every_file_of_an_old_export(p, clean_up):
    ui = p["ui"]
    for tag, first, last in (("pdf1", "Una", "Reed"), ("pdf2", "Vera", "Stone")):
        mail = [f"{first.lower()}@{last.lower()}-pdf.example.com"]
        a = person(p, tag, first_name=first, last_name=last, company=f"{last} Mill", emails=mail)
        save(p, a, status="approved", crm_action="create_new")
    old, new = made(p, "pdf1"), made(p, "pdf2")
    names = files_of(p, old)
    assert len(names) > 1 and len(files_of(p, new)) > 1
    with ui.db() as c:
        c.execute("UPDATE exports SET ts=? WHERE id=?", (time.time() - 31 * 86400, old))
    clean_up()
    assert not set(names) & set(os.listdir(ui.EXP)) and len(files_of(p, new)) > 1
    assert p["adm"].get(f"/api/exports/{old}/download").status_code == 404
