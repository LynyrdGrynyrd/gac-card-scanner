"""Cards that still carry a "Check" (2026-12): bulk approve says which ones, the history keeps it, the export counts the same
cards, and a value copied to another card brings its mark along. Made-up people only."""

import csv, io, json

import pytest
from test_dup_export import _check, _co, _ph
from test_speed import _bulk, contact, fresh  # noqa: F401 (fixtures)
from test_app import mk

LOW = {"confidence": {"emails": 0.5}}


# ---- the dry run names the cards
def test_dry_run_names_exactly_the_cards_with_an_open_check(fresh):  # noqa: F811
    ids = [fresh.card("b1", **(LOW if i in (1, 4) else {})) for i in range(6)]
    fresh.ui.set_meta(ids[4], field_sources=json.dumps({"emails": "ai"}))
    r = _bulk(fresh, ids, dry_run=True)
    assert r["would_approve"] == ids  # all of them may still be approved
    assert r["to_check"] == [
        {"id": ids[1], "fields": ["emails"], "ai": False},
        {"id": ids[4], "fields": ["emails"], "ai": True},
    ]
    # a field a person edited has no Check any more
    fresh.ui.set_meta(ids[1], field_sources=json.dumps({"emails": "edited:RR"}))
    assert [x["id"] for x in _bulk(fresh, ids, dry_run=True)["to_check"]] == [ids[4]]


def test_dry_run_names_the_mc_trade_matches_it_would_add_as_new(fresh, contact):  # noqa: F811
    mia, other = fresh.card("b1", **contact), fresh.card("b1")
    r = _bulk(fresh, [mia, other], dry_run=True)
    assert [(x["id"], x["name"]) for x in r["crm_new"]] == [(mia, "Mia Marlowe")] and r["to_check"] == []
    fresh.ui.set_meta(mia, crm_action="create_new")  # somebody chose that: nothing is decided for them
    assert _bulk(fresh, [mia, other], dry_run=True)["crm_new"] == []


# ---- the history says what was open, and who chose
def test_history_keeps_the_open_checks_of_a_bulk_approval(fresh):  # noqa: F811
    a, b = fresh.card("b1", **LOW), fresh.card("b1")
    assert _bulk(fresh, [a, b])["updated"] == [a, b]
    said = {i: fresh.ui.history(i)[-1] for i in (a, b)}
    assert said[a]["detail"] == {"bulk": True, "check": ["emails"]}
    assert said[a]["text"] == "pending → approved (bulk; still marked Check: Email)"
    assert said[b]["detail"] == {"bulk": True} and said[b]["text"] == "pending → approved (bulk)"
    c = fresh.card("b1", **LOW)
    vs = {str(c): fresh.ui.card_version(fresh.store.get(c))}
    fresh.ui.bulk(fresh.req(), {"ids": [c], "status": "rejected", "versions": vs})
    assert fresh.ui.history(c)[-1]["detail"] == {"bulk": True}


@pytest.mark.parametrize("way", ["bulk", "page", "person"])
def test_history_says_when_nobody_chose_add_as_new(fresh, contact, way):  # noqa: F811
    from app import privacy

    ui, mia = fresh.ui, fresh.card("b1", **contact)
    if way == "bulk":
        assert _bulk(fresh, [mia])["updated"] == [mia]
    else:
        body = {"status": "approved", "crm_action": "create_new", "version": ui.card_version(fresh.store.get(mia))}
        ui.update(mia, fresh.req(), body | ({"crm_auto": True} if way == "page" else {}))
    assert ui.meta(mia)["crm_action"] == "create_new" and fresh.store.get(mia)["status"] == "approved"
    h = next(h for h in ui.history(mia) if h["action"] == "mc_trade_choice")
    if way == "person":
        assert h["detail"] == "create_new" and h["text"] == "chose: add as new MC Trade contact"
        return
    assert h["detail"] == {"choice": "create_new", "auto": True}
    assert h["text"] == "added as new MC Trade contact automatically (may already be in MC Trade)"
    assert privacy._redact("mc_trade_choice", json.dumps(h["detail"]))["choice"] == "create_new"
    # the page sends the stored choice again with the next approval: that is not a new choice
    ui.update(mia, fresh.req(), {"status": "pending", "confirm_redecide": True, "version": _v(fresh, mia)})
    again = {"status": "approved", "crm_action": "create_new", "crm_auto": True, "version": _v(fresh, mia)}
    ui.update(mia, fresh.req(), again)
    assert [h["action"] for h in ui.history(mia)].count("mc_trade_choice") == 1


def _v(fr, cid):
    return fr.ui.card_version(fr.store.get(cid))


# ---- the export counts the same cards
def _six(env, tag):
    """Six people in one batch; the second and the fifth have an email marked Check."""
    ids = []
    for i, first in enumerate(("Abel", "Bette", "Cyrus", "Doris", "Edwin", "Flora")):
        cid = mk(
            env["ui"],
            env["store"],
            first_name=first,
            last_name="Quarry" + "abcdef"[i],
            company=f"{first} {_co(tag)}",
            emails=[f"{first.lower()}@{first.lower()}-{tag}.example.com"],
            website=f"{first.lower()}-{tag}.example.com",
            phones=_ph(int(tag[3:]) * 10 + i),
            **(LOW if i in (1, 4) else {}),
        )
        env["ui"].set_meta(cid, batch=tag, batch_label=tag, sha256=f"{tag}-{i}")
        ids.append(cid)
    return ids


def _files(env, tag, ids):
    """READ-ME, the CSV that comes with the import file, and the plain CSV, as {card: Check text}."""
    ex, ui = __import__("app.exporting", fromlist=["x"]), env["ui"]
    sel, metas, _ = ex._export_set("approved_new", tag)
    comp = ex.build_export("xlsx", sel, metas, "approved_new", "AA", tag)[3]
    extra = csv.DictReader(io.StringIO(comp["extra.csv"].decode("utf-8-sig")))
    plain = csv.DictReader(
        io.StringIO(ex.build_export("csv", sel, metas, "approved_new", "AA", tag)[0].decode("utf-8-sig"))
    )
    by_mail = {ui.store.get(i)["fields"]["emails"][0]: i for i in ids}
    return (
        comp["readme.txt"].decode(),
        {int(r["ScanCardID"]): r["Check"] for r in extra},
        {by_mail[r["email"]]: r["needs_attention"] for r in plain},
    )


def test_export_counts_the_cards_approved_in_bulk_with_an_open_check(env):
    ids = _six(env, "oca1")
    rev = env["rev"]
    assert rev.post("/api/cards-bulk", json={"ids": ids, "status": "approved"}).json()["updated"] == ids
    r = _check(rev, "oca1")
    assert (r["ready"]["clean"], r["ready"]["to_check"]) == (4, 2), r["ready"]
    assert r["flagged"] == [ids[1], ids[4]]
    readme, extra, plain = _files(env, "oca1", ids)
    line = f"Check: 2 cards were approved in bulk with fields still marked Check: #{ids[1]}, #{ids[4]}."
    assert [x for x in readme.splitlines() if "in bulk" in x] == [
        line + " Compare them with the photo (the CSV says which fields)."
    ]
    want = "Approved in bulk, still marked Check: Email"
    for got in (extra, plain):
        assert {i: want if i in (ids[1], ids[4]) else "" for i in ids} == got


def test_two_cards_in_one_row_keep_the_check_of_the_other_card(fresh):  # noqa: F811
    p = dict(first_name="Lena", last_name="Marsh", company="Marsh Mills", emails=["lena@marsh-mills.example"])
    a, b = fresh.card("b1", **p, phones=_ph(9002), confidence={"phones": 0.4}), fresh.card("b2", **p, phones=[])
    assert _bulk(fresh, [a, b], by="AA", confirm_cross_batch=True)["updated"] == [a, b]
    sel, metas, _ = fresh.ex._export_set("approved_new", "")
    r = fresh.ex.counts_for(sel, metas, "approved_new")
    assert r["rows"] == 1 and r["to_check"] == 1  # the phone of the first card is in the row of the second
    readme = fresh.ex.build_export("xlsx", sel, metas, "approved_new", "AA")[3]["readme.txt"].decode()
    assert f"Check: 1 card was approved in bulk with fields still marked Check: #{b}." in readme


def test_the_card_the_export_points_to_shows_what_to_check(fresh):  # noqa: F811
    cid = fresh.card("b1", confidence={"title": 0.5})
    fresh.ui.set_meta(cid, field_sources=json.dumps({"phones": "ai"}))

    def low():
        return sorted(fresh.ui.card_route(cid, fresh.req())["low"])

    assert low() == ["phones", "title"]
    assert _bulk(fresh, [cid])["updated"] == [cid]
    assert low() == ["phones", "title"]  # each once; the mark of the AI used to vanish with the approval
    fresh.ui.update(cid, fresh.req(), {"fields": {"title": "Foreman"}, "version": _v(fresh, cid)})
    assert low() == []


def test_a_card_somebody_looked_at_is_clean_again(env):
    ids = _six(env, "oca2")
    ui, st, rev = env["ui"], env["store"], env["rev"]
    assert rev.post(f"/api/cards/{ids[1]}", json={"status": "approved"}).status_code == 200  # approved one by one
    assert rev.post("/api/cards-bulk", json={"ids": [ids[4]], "status": "approved"}).json()["updated"] == [ids[4]]
    assert _check(rev, "oca2")["flagged"] == [ids[4]]
    assert rev.post(f"/api/cards/{ids[4]}", json={"fields": {"title": "Foreman"}}).status_code == 200  # edited since
    assert _check(rev, "oca2")["flagged"] == []
    assert rev.post("/api/undo", json={"batch": "oca2"}).status_code == 200  # ... and that edit undone
    assert st.get(ids[4])["fields"]["title"] == "CFO" and _check(rev, "oca2")["flagged"] == [ids[4]]
    # opened again and approved one by one
    for s in ("pending", "approved"):
        assert rev.post(f"/api/cards/{ids[4]}", json={"status": s, "confirm_redecide": True}).status_code == 200
    assert _check(rev, "oca2")["flagged"] == []


# ---- a copied value brings its mark and its source
def _twins(fr, a, b):
    """Two photos of one person in one batch: a is kept, b is merged into it."""
    p = dict(first_name="Amber", last_name="Freemont", company="Center Group", phones=_ph(9001))
    p |= {"website": "center-group.example"}
    kept, copy_ = fr.card("b1", **(p | {"emails": []} | a)), fr.card("b1", **(p | b))
    return kept, copy_


def _merge(fr, copy_, kept):
    out = fr.ui.update(copy_, fr.req("RR"), {"merge_into": kept, "version": _v(fr, copy_)})
    assert isinstance(out, dict), out.body
    return fr.ui.card_route(kept, fr.req())


MAIL = {"emails": ["amberfreemont@center-group.example"]}


@pytest.mark.parametrize("src", [None, "ai"])
def test_a_merged_email_keeps_its_check(fresh, src):  # noqa: F811
    kept, copy_ = _twins(fresh, {}, MAIL | (LOW if src is None else {"confidence": {"emails": 0.95}}))
    if src:
        fresh.ui.set_meta(copy_, field_sources=json.dumps({"emails": src}))
    assert fresh.ui.card_route(copy_, fresh.req())["low"] == ["emails"]
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["emails"] == MAIL["emails"] and d["low"] == ["emails"]
    assert d["sources"].get("emails") == src
    assert any("Hard to read: Email" in a["text"] for a in d["attention"])


def test_a_merged_email_nobody_doubts_brings_no_check(fresh):  # noqa: F811
    kept, copy_ = _twins(fresh, {"confidence": {"title": 0.9}}, MAIL | LOW)
    fresh.ui.set_meta(copy_, field_sources=json.dumps({"emails": "edited:RR"}))
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["emails"] == MAIL["emails"] and d["low"] == []


def test_a_merged_email_the_ai_read_the_same_brings_no_check(fresh):  # noqa: F811
    kept, copy_ = _twins(fresh, {}, MAIL | LOW)
    fresh.ui.set_meta(copy_, ai_status="checked", ai_detail=json.dumps({"finished": 1}))
    assert fresh.ui.card_route(copy_, fresh.req())["low"] == []
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["emails"] == MAIL["emails"] and d["low"] == []


def test_a_merged_title_and_phone_keep_their_check(fresh):  # noqa: F811
    kept, copy_ = _twins(
        fresh, {"title": "", "phones": []}, MAIL | {"title": "Buyer", "confidence": {"title": 0.5, "phones": 0.4}}
    )
    d = _merge(fresh, copy_, kept)
    assert d["card"]["fields"]["title"] == "Buyer" and d["card"]["fields"]["phones"] == _ph(9001)
    assert sorted(d["low"]) == ["phones", "title"]


def test_a_doubtful_second_email_marks_a_field_somebody_had_edited(fresh):  # noqa: F811
    kept, copy_ = _twins(fresh, {"emails": ["office@center-group.example"]}, MAIL | LOW)
    fresh.ui.set_meta(kept, field_sources=json.dumps({"emails": "edited:RR", "title": "edited:RR"}))
    d = _merge(fresh, copy_, kept)
    assert len(d["card"]["fields"]["emails"]) == 2 and d["low"] == ["emails"]
    assert d["sources"] == {"title": "edited:RR"}


def test_a_clear_second_email_leaves_the_mark_of_the_first(fresh):  # noqa: F811
    kept, copy_ = _twins(
        fresh, {"emails": ["office@center-group.example"]} | LOW, MAIL | {"confidence": {"emails": 0.95}}
    )
    d = _merge(fresh, copy_, kept)
    assert len(d["card"]["fields"]["emails"]) == 2 and d["low"] == ["emails"]


def test_a_clear_second_email_leaves_an_edited_field_alone(fresh):  # noqa: F811
    kept, copy_ = _twins(
        fresh, {"emails": ["office@center-group.example"]} | LOW, MAIL | {"confidence": {"emails": 0.95}}
    )
    fresh.ui.set_meta(kept, field_sources=json.dumps({"emails": "edited:RR"}))
    d = _merge(fresh, copy_, kept)
    assert len(d["card"]["fields"]["emails"]) == 2 and d["low"] == [] and d["sources"] == {"emails": "edited:RR"}


def test_the_back_of_a_card_brings_its_check(fresh):  # noqa: F811
    ui, store = fresh.ui, fresh.store
    cid, second = fresh.card("b1"), "sales@mill-street.example"
    back = {"address": "88 Mill St, Akron", "confidence": {"address": 0.5, "title": 0.95, "emails": 0.4}}
    back |= {"title": "Buyer", "first_name": "", "last_name": "", "emails": [second], "phones": []}
    back["needs_review"] = ["address", "emails"]
    store.update(cid, fields=store.get(cid)["fields"] | {"title": ""})
    r = {"fields": back, "text": f"Buyer 88 Mill St, Akron {second}"}
    out = ui._attach_back_write(cid, store.get(cid), r, "x_back.jpg", "AA", fresh.users["AA"])
    assert sorted(out["filled"]) == ["address", "emails", "title"]
    assert sorted(out["card"]["low"]) == ["address", "emails"]
    assert out["card"]["sources"] == {"address": "back", "title": "back", "emails": "back"}
