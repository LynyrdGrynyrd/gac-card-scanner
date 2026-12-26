"""Archiving can be taken back (Undo right away, 'Bring back this batch' any time later), and Undo says what it really did."""

import json, time
import pytest
from test_app import mk
from test_v048 import _appr


def _open_actions(ui):
    """The other tests' undo entries would be offered first: closed, so each test sees only its own."""
    with ui.db() as c:
        c.execute("UPDATE actions SET undone=? WHERE undone IS NULL", (time.time(),))


def _batch(ui, st, tag, n=2):
    ids = []
    for k in range(n):
        ids.append(mk(ui, st, first_name="Ada", last_name=f"Arch{'abcdef'[k]}", emails=[f"ada{k}@{tag}.example.com"]))
        ui.set_meta(ids[-1], batch=tag, batch_label="Label " + tag)
    return ids


def _archived(ui, ids):
    return [bool((ui.meta(i) or {}).get("archived")) for i in ids]


@pytest.fixture
def archived_as_before(env):
    """'Archive all test data' reaches every other test's cards: they get their own state back, also when a test fails."""
    ui = env["ui"]
    was = {r[0] for r in ui.db().execute("SELECT card_id FROM card_meta WHERE archived=1")}
    yield
    with ui.db() as c:
        for (i,) in c.execute("SELECT card_id FROM card_meta").fetchall():
            c.execute("UPDATE card_meta SET archived=? WHERE card_id=?", (int(i in was), i))


def test_undo_brings_back_an_archive_of_two_batches(env, archived_as_before):
    """The dialog promises 'Undo brings them back'; with cards from two batches it answered 'Nothing to undo'."""
    ui, st, adm = env["ui"], env["store"], env["adm"]
    a, b = _batch(ui, st, "arc-a"), _batch(ui, st, "arc-b")
    st.update(
        a[0], status="approved", fields=st.get(a[0])["fields"] | {"emails": [], "phones": []}
    )  # approved long ago
    _open_actions(ui)
    r = adm.post("/api/batches/archive", json={"batch": "__all__", "confirm": "CLEAR"})
    assert r.status_code == 200 and r.json()["archived"] >= 4 and all(_archived(ui, a + b))
    # the same answer on every page: all batches, one of the archived ones, or a batch started since
    for q in ("", "?batch=arc-a", "?batch=arc-new"):
        u = adm.get("/api/undo" + q).json()
        assert u.get("label", "").startswith("Archive "), (q, u)
    r = adm.post("/api/undo", json={"id": u["id"], "batch": "arc-new"})
    assert r.status_code == 200, r.text
    assert not any(_archived(ui, a + b))
    # hiding a card and bringing it back decides nothing about it: no approval is taken away on the way
    assert st.get(a[0])["status"] == "approved" and r.json()["moved_to_pending"] == []


def test_undo_of_other_actions_still_stays_in_one_batch(env):
    """Only putting batches away spans batches in Undo: a bulk decision over two batches is not undone from another page."""
    ui, st, adm = env["ui"], env["store"], env["adm"]
    a, b = _batch(ui, st, "arc-c", 1), _batch(ui, st, "arc-d", 1)
    _open_actions(ui)
    with ui.WRITE_LOCK, st.tx():
        ui.snapshot(a + b, {"id": 1, "username": "admin"}, "Bulk reject 2 cards")
        for i in a + b:
            st.update(i, status="rejected")
        ui._seal()
    assert adm.get("/api/undo?batch=arc-c").json() == {}


def test_an_archived_batch_can_be_brought_back_later(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    ids = _batch(ui, st, "arc-e")
    _open_actions(ui)
    assert adm.post("/api/batches/archive", json={"batch": "arc-e"}).json()["archived"] == 2
    with ui.db() as c:  # the next day: Undo no longer reaches it
        c.execute("UPDATE actions SET ts=ts-90000 WHERE undone IS NULL")
    r = adm.post(f"/api/cards/{ids[0]}", json={"note": "x", "card_id": ids[0]})
    assert r.status_code == 409 and "Show archived" in r.json()["error"]  # names a button that exists
    row = [x for x in adm.get("/api/batches?archived=1").json() if x["batch"] == "arc-e"][0]
    assert row["n"] == 2 and row["batch_label"] == "Label arc-e"
    assert rev.get("/api/batches?archived=1").status_code == 403
    assert rev.post("/api/batches/unarchive", json={"batch": "arc-e"}).status_code == 403 and all(_archived(ui, ids))
    for bad in ({}, {"batch": {}}, {"batch": ""}):
        assert adm.post("/api/batches/unarchive", json=bad).status_code == 422
    assert adm.post("/api/batches/unarchive", json={"batch": "arc-none"}).status_code == 404
    r = adm.post("/api/batches/unarchive", json={"batch": "arc-e"})
    assert r.status_code == 200 and r.json() == {"brought_back": 2} and not any(_archived(ui, ids))
    assert not [x for x in adm.get("/api/batches?archived=1").json() if x["batch"] == "arc-e"]
    assert "arc-e" in [x["batch"] for x in adm.get("/api/batches").json()]
    assert "brought back from the archive" in [h["text"] for h in adm.get(f"/api/cards/{ids[0]}").json()["history"]]
    # it is an action like any other: Undo puts the batch away again
    u = adm.get("/api/undo?batch=arc-e").json()
    assert u["label"] == "Bring back 2 cards"
    assert adm.post("/api/undo", json={"id": u["id"], "batch": "arc-e"}).status_code == 200 and all(_archived(ui, ids))


def test_cards_without_a_batch_can_be_brought_back(env):
    ui, st, adm = env["ui"], env["store"], env["adm"]
    i = mk(ui, st, first_name="Nora", last_name="Nobatch", emails=["nora@arcn.example.com"])
    ui.set_meta(i, batch=None, batch_label=None, archived=1)
    assert [x for x in adm.get("/api/batches?archived=1").json() if x["batch"] == "__none__"]
    assert adm.post("/api/batches/unarchive", json={"batch": "__none__"}).json()["brought_back"] >= 1
    assert not any(_archived(ui, [i]))


def test_archive_says_first_what_was_not_exported(env):
    """An archived card can't be exported: the question names the approved cards that never were, before it happens."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    ids = _batch(ui, st, "arc-f", 1)
    _appr(ui, st, "arc-f", first_name="Bea", last_name="Ready", emails=["bea@arcf.example.com"])
    done = _appr(ui, st, "arc-f", first_name="Cyd", last_name="Done", emails=["cyd@arcf.example.com"])
    ui.set_meta(done, exported=time.time())
    n0 = ui.db().execute("SELECT COUNT(*) FROM actions").fetchone()[0]
    r = adm.post("/api/batches/archive", json={"batch": "arc-f", "dry_run": True})
    assert r.status_code == 200 and r.json() == {"would_archive": 3, "not_exported": 1, "pending": 1}
    assert not any(_archived(ui, ids + [done]))
    assert ui.db().execute("SELECT COUNT(*) FROM actions").fetchone()[0] == n0
    r = adm.post("/api/batches/archive", json={"batch": "__all__", "dry_run": True})  # asked before CLEAR is typed
    assert r.status_code == 200 and r.json()["would_archive"] >= 3 and not any(_archived(ui, ids))
    assert rev.post("/api/batches/archive", json={"batch": "arc-f", "dry_run": True}).status_code == 403


def test_expired_undo_says_too_old_not_another_batch(env):
    ui, st, adm = env["ui"], env["store"], env["adm"]
    i = _appr(ui, st, "arc-g", first_name="Gil", last_name="Late", emails=["gil@arcg.example.com"])
    _open_actions(ui)
    r = adm.post(f"/api/cards/{i}", json={"status": "pending", "card_id": i, "confirm_redecide": True})
    assert r.status_code == 200, r.text
    with ui.db() as c:
        c.execute("UPDATE actions SET ts=ts-10800 WHERE undone IS NULL")  # three hours ago
    r = adm.post("/api/undo", json={"batch": "arc-g"})
    assert r.status_code == 409 and r.json()["need"] == "too_old", r.text
    assert "Too old to undo" in r.json()["error"] and "another batch" not in r.json()["error"]


def _rejected_then_undone(env, tag, **over):
    """An 'approve anyway' (no email or phone, with a reason) that was rejected by mistake and undone."""
    ui, st, adm = env["ui"], env["store"], env["adm"]
    i = mk(ui, st, first_name="Jo", last_name="Reason", company="Reason Co", emails=[], phones=[])
    ui.set_meta(i, batch=tag, batch_label=tag)
    ap = {"status": "approved", "crm_action": "create_new", "card_id": i, "override_reason": "met in person"}
    r = adm.post(f"/api/cards/{i}", json=ap)
    assert r.status_code == 200 and r.json()["override"]["reason"] == "met in person", r.text
    if over.get("problems") is not None:
        ui.set_meta(i, override=json.dumps({"reason": "met in person", "problems": over["problems"], "by": "AA"}))
    if over.get("fields"):
        st.update(i, fields=st.get(i)["fields"] | over["fields"])
    _open_actions(ui)
    r = adm.post(f"/api/cards/{i}", json={"status": "rejected", "card_id": i, "confirm_redecide": True})
    assert r.status_code == 200, r.text
    r = adm.post("/api/undo", json={"batch": tag})
    assert r.status_code == 200, r.text
    return i, r.json()


def test_undo_gives_an_approval_with_a_reason_back(env):
    i, r = _rejected_then_undone(env, "arc-j")
    d = env["adm"].get(f"/api/cards/{i}").json()
    assert d["status"] == "approved" and d["override"]["reason"] == "met in person"
    assert r["moved_to_pending"] == [] and "notice" not in r


@pytest.mark.parametrize(
    "tag,over",
    [
        ("arc-k", {"problems": []}),  # the reason was given for something else
        (
            "arc-l",
            {
                "fields": {"first_name": ""},
                "problems": ["First name is required.", "Add at least an email or a phone number."],
            },
        ),  # no reason covers a missing name
    ],
)
def test_undo_says_when_a_card_did_not_become_approved_again(env, tag, over):
    i, r = _rejected_then_undone(env, tag, **over)
    assert env["adm"].get(f"/api/cards/{i}").json()["status"] == "pending"
    assert r["moved_to_pending"] == [i]
    assert f"#{i}" in r["notice"] and "pending" in r["notice"]  # the page shows the notice after 'Undone'


def _edited_then_approved(env, tag, old, new):
    """A reviewer corrects a pending card, an admin approves it, the reviewer presses Undo."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    f = {"first_name": "Kay", "last_name": "Later", "company": "Later Co", "emails": [f"kay@{tag}.example.com"]}
    i = mk(ui, st, **(f | old))
    ui.set_meta(i, batch=tag, batch_label=tag)
    _open_actions(ui)
    r = rev.post(f"/api/cards/{i}", json={"card_id": i, "fields": st.get(i)["fields"] | new})
    assert r.status_code == 200, r.text
    assert adm.post(f"/api/cards/{i}", json={"card_id": i, "status": "approved"}).status_code == 200
    r = rev.post("/api/undo", json={"batch": tag})
    assert r.status_code == 200, r.text
    return i, r.json()


@pytest.mark.parametrize(
    "tag,old,new",
    [
        # the old value can't even be approved
        ("arc-m", {"emails": ["kay@@arcm"]}, {"emails": ["kay@arcm.example.com"]}),
        # the old value is a valid one, but not the one that was approved
        (
            "arc-n",
            {"phones": [{"type": "work", "number": "330-555-0701"}]},
            {"phones": [{"type": "work", "number": "330-555-0702"}]},
        ),
    ],
)
def test_undo_under_a_later_approval_asks_for_a_new_one(env, tag, old, new):
    ui, st = env["ui"], env["store"]
    i, r = _edited_then_approved(env, tag, old, new)
    c = st.get(i)
    assert all(c["fields"][k] == v for k, v in old.items())  # the undo itself is done
    assert c["status"] == "pending" and r["moved_to_pending"] == [i]
    assert f"#{i} was approved by AA after that action" in r["notice"], r["notice"]
    h = env["adm"].get(f"/api/cards/{i}").json()["history"]
    assert any("moved back to pending" in x["text"] and "AA" in x["text"] for x in h)


def test_undo_that_gives_nothing_back_leaves_a_later_approval_alone(env):
    """Every value the undone edit wrote was changed again before the approval: nothing the admin approved is different."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    i = mk(
        ui, st, first_name="Kit", last_name="Same", company="Same Co", title="Clerk", emails=["kit@arco.example.com"]
    )
    ui.set_meta(i, batch="arc-o", batch_label="arc-o")
    _open_actions(ui)
    f = st.get(i)["fields"]
    assert rev.post(f"/api/cards/{i}", json={"card_id": i, "fields": f | {"title": "Buyer"}}).status_code == 200
    r = adm.post(f"/api/cards/{i}", json={"card_id": i, "fields": f | {"title": "Head Buyer"}, "status": "approved"})
    assert r.status_code == 200, r.text
    r = rev.post("/api/undo", json={"batch": "arc-o"})
    assert r.status_code == 200, r.text
    assert st.get(i)["status"] == "approved" and st.get(i)["fields"]["title"] == "Head Buyer"
    assert r.json()["moved_to_pending"] == []
