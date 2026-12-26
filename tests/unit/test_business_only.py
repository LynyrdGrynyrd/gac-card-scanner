"""Cards that name no person (2026-12): "Business only" lets a reviewer approve a shop's card without inventing somebody, the
card stays out of the MC Trade files with its reason, and the reader no longer makes a person of a shop name or a slogan.
Made-up shops and people only."""

import csv, io, json

import pytest
from test_app import mk
from test_dup_export import _names, _ph, _xlsx
from test_speed import _bulk, fresh  # noqa: F401 (fixture)

NOBODY = {"first_name": "", "last_name": "", "title": ""}
WHY = "Business only: no person to import"


def _shop(ui, st, tag, company, **f):
    """A pending card of a shop, read without a name."""
    dom = "".join(company.lower().split()) + ".example"
    cid = mk(ui, st, **(NOBODY | {"company": company, "emails": [f"info@{dom}"], "website": dom} | f))
    ui.set_meta(cid, batch=tag, batch_label=tag.upper())
    return cid


def _save(cl, ui, st, cid, **body):
    return cl.post(f"/api/cards/{cid}", json={"version": ui.card_version(st.get(cid))} | body)


def _tick(cl, ui, st, cid, **body):
    r = _save(cl, ui, st, cid, fields={"no_person": True, "first_name": "", "last_name": ""}, **body)
    assert r.status_code == 200, r.text
    return r.json()


# ---- the value itself
def test_validate_asks_for_no_name_on_a_business_only_card(env):
    ui = env["ui"]
    f = NOBODY | {"company": "Rose Garden", "emails": [], "phones": _ph(9101)}
    assert "name" in ui.validate(f) and "name" in ui.hard_errors(f)
    b = f | {"no_person": True}
    assert ui.validate(b) == {} and ui.hard_errors(b) == {}
    # without a company there is nothing left to call the card by, and that can't be overridden either
    n = b | {"company": " "}
    assert set(ui.validate(n)) == {"company"} and set(ui.hard_errors(n)) == {"company"}
    # everything else is still checked, and a last name alone is a person whose first name is missing
    assert "emails" in ui.hard_errors(b | {"emails": ["not an email"]})
    assert "name" in ui.hard_errors(b | {"last_name": "Whitman"})


def test_only_true_or_false_and_a_name_always_wins(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    cid = _shop(ui, st, "bo0", "Rose Garden")
    r = _save(rev, ui, st, cid, fields={"no_person": "yes"})
    assert r.status_code == 422 and "Business only" in r.json()["error"]
    _tick(rev, ui, st, cid)
    assert st.get(cid)["fields"]["no_person"] is True
    # typing a name takes the tick off, also when the form sends both
    r = _save(rev, ui, st, cid, fields={"no_person": True, "first_name": "Dana", "last_name": "Whitman"})
    assert r.status_code == 200 and "no_person" not in st.get(cid)["fields"]
    assert "Business only" in r.json()["history"][-1]["text"]
    # a form that never ticked it changes nothing
    v = ui.card_version(st.get(cid))
    assert _save(rev, ui, st, cid, fields={"no_person": False}).status_code == 200
    assert ui.card_version(st.get(cid)) == v


def test_a_saved_name_can_be_cleared_only_with_the_tick(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    cid = _shop(ui, st, "bo1", "Rose Garden", first_name="Rose", last_name="Garden", title="Fine Chinese Dining")
    r = _save(rev, ui, st, cid, fields={"first_name": "", "last_name": ""})
    assert r.status_code == 422 and "can't be cleared" in r.json()["error"] and "Business only" in r.json()["error"]
    # the tick without a company would leave a card that says nothing
    r = _save(rev, ui, st, cid, fields={"no_person": True, "first_name": "", "last_name": "", "company": ""})
    assert r.status_code == 422 and list(r.json()["errors"]) == ["company"]
    assert st.get(cid)["fields"]["first_name"] == "Rose"
    # the page sends the whole form: the name and the slogan read as a job title go in one save
    whole = {k: st.get(cid)["fields"].get(k) for k in ("company", "website", "address", "emails", "phones", "social")}
    j = _save(rev, ui, st, cid, fields=whole | NOBODY | {"no_person": True})
    assert j.status_code == 200, j.text
    f = st.get(cid)["fields"]
    assert (f["first_name"], f["last_name"], f["title"], f["no_person"]) == ("", "", "", True)
    assert j.json()["save_problems"] == {}
    # and Undo brings the name back
    assert rev.post("/api/undo", json={}).status_code == 200
    assert st.get(cid)["fields"]["first_name"] == "Rose" and "no_person" not in st.get(cid)["fields"]


def test_the_page_checks_the_tick_like_the_save(env):
    f = NOBODY | {"company": "Rose Garden", "phones": _ph(9102), "emails": []}
    post = lambda **x: env["rev"].post("/api/validate", json={"fields": f | x}).json()
    assert post(no_person=True)["hard"] == {} and post(no_person=True)["errors"] == {}
    assert "name" in post(no_person=False)["hard"]


# ---- what the reviewer reads
def test_an_empty_name_with_a_company_says_what_to_do(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    say = "No person found. If the card names nobody, tick Business only."
    cid = _shop(ui, st, "bo2", "Rose Garden", needs_review=["name"], confidence={"name": None, "company": 0.8})
    st.update(cid, fields=st.get(cid)["fields"] | {"overall_confidence": 0.5})
    d = rev.get(f"/api/cards/{cid}").json()
    assert [a["text"] for a in d["attention"]].count(say) == 1
    assert d["errors"]["name"] == say and "name" in d["hard"]
    # nothing to say about a company, or half a name: the old words
    assert ui.validate(NOBODY)["name"] == "Name is required."
    assert ui.validate(NOBODY | {"company": "Rose Garden", "last_name": "Whitman"})["name"] == "First name is required."
    # once ticked, the name is no open question: no Check, no "hard to read", no low number in the queue
    d = _tick(rev, ui, st, cid)
    assert "name" not in d["low"] and "name" not in d["errors"]
    assert not [a for a in d["attention"] if a.get("field") in ("name", "first_name")]
    assert not d["blocked"] and d["conf"] >= 0.6


# ---- approving
def test_a_business_only_card_is_approved_one_by_one_and_in_bulk(fresh):  # noqa: F811
    ui, st = fresh.ui, fresh.store
    a, b, c = (fresh.card("b1", company=x, **NOBODY) for x in ("Rose Garden", "Harbor Orchard", "Jade Palace"))
    for i in (a, b):
        ui.update(i, fresh.req("RR"), {"fields": {"no_person": True}, "version": ui.card_version(st.get(i))})
    out = ui.update(a, fresh.req("RR"), {"status": "approved", "version": ui.card_version(st.get(a))})
    assert out["status"] == "approved" and not out["override"]
    r = _bulk(fresh, [b, c])
    assert r["updated"] == [b]
    assert [(x["id"], "Business only" in x["why"]) for x in r["skipped"]] == [(c, True)]


def test_a_contact_at_the_same_shop_is_no_question_for_a_business_only_card(fresh, monkeypatch):  # noqa: F811
    from app import crm_source

    row = {"profile_id": "990077", "first_name": "Mia", "last_name": "Marlowe", "organization": "Rose Garden"}
    row |= {"email": "info@rosegarden.example", "phone": ""}
    monkeypatch.setattr(crm_source, "rows_for_hints", lambda: ([row], False))
    cid = fresh.card("b1", company="Rose Garden", **NOBODY, emails=["info@rosegarden.example"])
    d = lambda: fresh.ui.dupes(fresh.store.get(cid), *fresh.ui._active())
    assert [x["name"] for x in d()["crm"]] == ["Mia Marlowe"]
    c = fresh.store.get(cid)
    fresh.store.update(cid, fields=c["fields"] | {"no_person": True})
    assert d()["crm"] == []  # it is never imported, so "update or add as new" has no answer


def test_two_businesses_without_a_name_are_not_the_same_person(fresh):  # noqa: F811
    ui, st = fresh.ui, fresh.store
    tick = NOBODY | {"no_person": True}

    def q(cid):
        return {x["card_id"]: x["strong"] for x in ui.dupes(st.get(cid), *ui._active())["queue"]}

    # nothing in common but the empty names
    a, b = fresh.card("b1", company="Rose Garden", **tick), fresh.card("b1", company="Harbor Orchard", **tick)
    assert q(a) == {} and q(b) == {}
    # one owner's mailbox on two shops' cards: a question, never a certain duplicate
    c = fresh.card("b2", company="Rose Garden", emails=["info@whitmanshops.example"], **tick)
    d = fresh.card("b2", company="Harbor Orchard", emails=["info@whitmanshops.example"], **tick)
    assert q(c) == {d: False} and q(d) == {c: False}
    # a shop and somebody who works there
    e = fresh.card("b3", company="Rose Garden", emails=["info@rosegarden.example"], **tick)
    p = fresh.card("b3", company="Rose Garden", emails=["info@rosegarden.example"])
    assert q(e) == {p: False} and q(p) == {e: False}
    # the same card scanned twice is one, ticked on both or on one of them
    g = fresh.card("b4", company="Rose Garden", emails=["info@rosegarden.example"], **tick)
    h = fresh.card("b4", company="Rose Garden", emails=["info@rosegarden.example"], **NOBODY)
    assert q(g)[h] is True and q(h)[g] is True


# ---- the files
def _approved(env, tag, updates=False):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    shop = _shop(ui, st, tag, "Rose Garden " + tag)
    who = mk(ui, st, first_name="Dana", last_name="Whitman", company=f"Whitman {tag}", emails=[f"dana@{tag}.example"])
    ui.set_meta(who, batch=tag, batch_label=tag.upper())
    for cid, more in ((shop, {"fields": {"no_person": True}}), (who, {})):
        r = _save(rev, ui, st, cid, status="approved", **more)
        assert r.status_code == 200, r.text
    return shop, who


def test_a_business_only_card_is_in_no_mc_trade_file_and_listed_there(env):
    rev = env["rev"]
    shop, who = _approved(env, "bo5")
    q = "status=approved_new&batch=bo5"
    v = rev.get(f"/api/export/xlsx?preview=1&view=1&{q}").json()
    assert v["left"] == [[shop, WHY]] and v["decisions"][str(shop)] == "left"
    assert v["updates"] == [] and v["row_ids"] == [who]
    s = rev.get(f"/api/export/summary?{q}").json()
    assert (s["new"], s["to_check"], s["need_decision"]) == (1, 0, 0)
    assert s["ready"]["business"] == 1 and "Not in the file: 1 business only." in s["ready"]["text"]
    assert WHY in rev.get(f"/api/export/dryrun?{q}").text
    r = _xlsx(rev, "bo5")
    assert _names(r) == ["Dana"]
    eid = r.headers["X-Export-Id"]
    comp = {
        k: rev.get(f"/api/exports/{eid}/companion/{k}").content.decode("utf-8-sig") for k in ("readme.txt", "extra.csv")
    }
    assert f"Business only, not in this file: #{shop}." in comp["readme.txt"]
    row = next(x for x in csv.DictReader(io.StringIO(comp["extra.csv"])) if x["ScanCardID"] == str(shop))
    assert (row["InImportFile"], row["Why left out"]) == ("no", WHY)
    assert row["MCTradeAction"] == "not imported (business only)"
    # it did not go out, so it is not marked as sent
    assert not env["ui"].meta(shop).get("exported") and env["ui"].meta(who).get("exported")
    # alone in the batch: nothing to import, and nothing to fix or decide either
    why = rev.get(f"/api/export/summary?{q}").json()["why"]
    assert "business only" in why and "fix or decide" not in why
    # and archiving the batch does not send the admin looking for a card that was never exported
    d = env["adm"].post("/api/batches/archive", json={"batch": "bo5", "dry_run": True}).json()
    assert (d["would_archive"], d["not_exported"]) == (2, 0)
    assert _names(_xlsx(rev, "bo5")) == []


def test_csv_and_contact_file_keep_the_card_under_the_company_name(env):
    rev = env["rev"]
    shop, _ = _approved(env, "bo6")
    rows = list(
        csv.DictReader(
            io.StringIO(rev.get("/api/export/csv?status=approved_new&batch=bo6&preview=1").content.decode("utf-8-sig"))
        )
    )
    row = next(x for x in rows if x["company"] == "Rose Garden bo6")
    assert row["first_name"] == "" and row["mc_trade_action"] == "not imported (business only)"
    assert "CHECK" not in row["needs_attention"]
    vcf = rev.get("/api/export/vcf?status=approved_new&batch=bo6&preview=1").text
    assert "FN:Rose Garden bo6" in vcf and "FN:Dana Whitman" in vcf


def test_a_business_only_card_is_left_out_whatever_was_chosen_before(env):
    """Ticked after the person was exported, or after an 'update' choice: the one reason is still that nobody is on it."""
    from app import mctrade_export as mx

    c = {"id": 1, "fields": NOBODY | {"company": "Rose Garden", "no_person": True}}
    for action in ("", "create_new", "update_existing"):
        for real in (True, False):
            assert mx.classify(c, action, {}, real, True, lambda _: {"email": ["990012"]}) == ("left", WHY, None)
    ui, st, rev = env["ui"], env["store"], env["rev"]
    cid = _shop(ui, st, "bo7", "Rose Garden bo7", first_name="Rose", last_name="Garden")
    assert _save(rev, ui, st, cid, status="approved").status_code == 200
    assert _names(_xlsx(rev, "bo7")) == ["Rose"]
    _tick(rev, ui, st, cid)
    # nothing about importing somebody twice either, also when the card once went out in a CSV or was to update a profile
    csv_ = _shop(ui, st, "bo7", "Harbor Orchard bo7", no_person=True)
    upd = _shop(ui, st, "bo7", "Jade Palace bo7", no_person=True)
    st.update(csv_, status="approved")
    st.update(upd, status="approved")
    ui.set_meta(csv_, exported=1.0)
    ui.set_meta(upd, crm_action="update_existing")
    # approved over a look-alike in another batch
    ui.log(cid, "RR", "cross_batch_confirmed", detail={"cards": [999997]})
    who = mk(ui, st, first_name="Dana", last_name="Whitman", company="Whitman bo7", emails=["dana@bo7.example"])
    ui.set_meta(who, batch="bo7", batch_label="BO7")
    st.update(who, status="approved")
    q = "status=approved_new&batch=bo7"
    v = rev.get(f"/api/export/xlsx?preview=1&view=1&{q}").json()
    assert sorted(v["left"]) == sorted([i, WHY] for i in (cid, csv_, upd))
    s = rev.get(f"/api/export/summary?{q}").json()
    assert s["ready"]["sources"] == v["ready"]["sources"]
    assert {k: v for k, v in s["ready"].items() if v and k not in ("text", "files", "sources")} == {
        "rows": 1,
        "clean": 1,
        "business": 3,
    }
    comp = _xlsx(rev, "bo7").headers["X-Export-Id"]
    readme, extra = (
        rev.get(f"/api/exports/{comp}/companion/{k}").content.decode("utf-8-sig") for k in ("readme.txt", "extra.csv")
    )
    assert [x for x in readme.splitlines() if any(f"#{i}" in x for i in (cid, csv_, upd))] == [
        f"Business only, not in this file: #{cid}, #{csv_}, #{upd}. MC Trade imports people; the CSV has them."
    ]
    assert "More notes" not in readme
    rows = {x["ScanCardID"]: (x["Why left out"], x["Check"]) for x in csv.DictReader(io.StringIO(extra))}
    assert rows[str(csv_)] == rows[str(upd)] == (WHY, "")
    # the same card scanned again: no "exported before" on its page, once it is ticked
    again = _shop(ui, st, "bo8", "Rose Garden bo7", first_name="Rose", last_name="Garden")
    assert rev.get(f"/api/cards/{again}").json()["exported_elsewhere"]
    assert _tick(rev, ui, st, again)["exported_elsewhere"] == []


# ---- reading
A = ["12 Main Street", "Akron, OH 44308", "330-555-0142"]


def _read(*lines):
    from app import consistency, parser, plausibility, surecheck

    text = "\n".join(lines)
    f = consistency.apply(parser.parse(text))
    plausibility.apply(f)
    return surecheck.apply(f, text)


@pytest.mark.parametrize(
    "lines, company",
    [
        (["Rose Garden", "Fine Chinese Dining", *A, "www.rosegarden.example"], "Rose Garden"),
        (["Virginia Bakery", *A, "www.virginiabakery.example"], "Virginia Bakery"),
        (["VIRGINIA BAKERY", "Cakes and Pies", *A], "Virginia Bakery"),
        (["Harbor Orchard", "Fresh Flowers Daily", *A], "Harbor Orchard"),
        (["Jade Palace", "Dine In or Carry Out", *A, "info@jadepalace.example"], "Jade Palace"),
        (["Paris Fashion", "Tailoring and Alterations", *A], "Paris Fashion"),
        (["Highland Books", "New and Used", *A, "hello@highlandbooks.example"], "Highland Books"),
        (["Highland Books", *A, "books@gmail.com"], "Highland Books"),
        (["Rosie's Diner", *A], "Rosie's Diner"),
        (["THE KETTLE GRILL", *A, "www.kettlegrill.example"], "The Kettle Grill"),
        # a slogan with a firm's word in it, below the name the website has too
        (["Jade Palace", "Chinese Restaurant", *A, "www.jadepalace.example"], "Jade Palace"),
        # a name set on two lines
        (["VIRGINIA", "BAKERY", *A], "Virginia Bakery"),
        (["Florence", "Flowers", *A, "www.florenceflowers.example"], "Florence Flowers"),
    ],
)
def test_a_shop_card_gives_no_person_and_the_right_company(lines, company):
    f = _read(*lines)
    assert (f["first_name"], f["last_name"], f["title"], f["company"]) == ("", "", "", company)
    if lines[0] != "THE KETTLE GRILL":  # that one was always read as a company
        assert f["confidence"]["company"] < 0.6 and "company" in f["needs_review"]


@pytest.mark.parametrize(
    "lines, name, marked",
    [
        # nothing but the name says that this is a person: kept, and marked
        (["Dana Whitman", *A], "Dana Whitman", True),
        (["Dana Whitman", *A, "www.danawhitman.example"], "Dana Whitman", True),
        (["Dana Whitman", "Whitman Realty", *A, "www.danawhitman.example"], "Dana Whitman", True),
        # a job, letters after the name or an own mailbox say it: as before
        (["Whitman Realty", "Dana Whitman", "Owner", *A], "Dana Whitman", False),
        (["Dana Whitman, CPA", *A], "Dana Whitman", False),
        (["Dana Whitman", *A, "dana@whitmanrealty.example"], "Dana Whitman", False),
        # somebody whose last name is a shop word
        (["Rose Garden", "Realtor", *A], "Rose Garden", False),
        (["Rose Garden", *A, "rgarden@whitmanhomes.example"], "Rose Garden", False),
        (["Rose Garden", "Whitman Homes", *A], "Rose Garden", True),
    ],
)
def test_a_person_keeps_the_name(lines, name, marked):
    f = _read(*lines)
    assert f"{f['first_name']} {f['last_name']}" == name
    assert ("name" in f["needs_review"]) is marked and (f["confidence"]["name"] < 0.6) is marked


@pytest.mark.parametrize(
    "lines, want",
    [
        (["Hartwell & Sons", "Tom Kitchen", "Fleet Buyer", *A, "office@hartwellsons.example"], "Fleet Buyer"),
        (["Hartwell and Sons", "Tom Kitchen", "Fleet Buyer", *A, "www.hartwellsons.example"], "Fleet Buyer"),
        (["Blooming Buds", "Grace Flowers", "Proprietor", *A, "www.bloomingbuds.example"], "Proprietor"),
        (["Goodyear", "Tom Kitchen", *A, "www.goodyear.example"], ""),
    ],
)
def test_the_company_of_the_website_is_not_replaced_by_a_person(lines, want):
    """The name is a guess (marked), but the card's own website or email says which line is the company."""
    f = _read(*lines)
    assert (f"{f['first_name']} {f['last_name']}", f["title"], f["company"]) == (lines[1], want, lines[0])
    assert "name" in f["needs_review"]


@pytest.mark.parametrize(
    "lines",
    [
        ["Tom Kitchen", "Hartwell & Sons", *A, "www.hartwellsons.example"],
        ["Grace Flowers", "Blooming Buds", *A, "hello@bloomingbuds.example"],
    ],
)
def test_the_company_of_the_website_below_the_name(lines):
    """That line had been read as the job title; name and company were both lost."""
    f = _read(*lines)
    assert (f"{f['first_name']} {f['last_name']}", f["title"], f["company"]) == (lines[0], "", lines[1])
    assert {"name", "company"} <= set(f["needs_review"])


def test_a_shop_card_with_a_person_on_it_reads_the_person():
    f = _read("Rose Garden", "Fine Chinese Dining", "Maria Lopez, Manager", *A, "www.rosegarden.example")
    assert (f["first_name"], f["last_name"], f["title"], f["company"]) == ("Maria", "Lopez", "Manager", "Rose Garden")
