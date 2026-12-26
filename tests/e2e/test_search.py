"""Finding a card in the review queue among more cards than the first page has: search, filters, the "needs admin" badge, and an
empty list that says what was looked at. Made-up cards only, in a server of their own."""

import json, re, time
import pytest
from conftest import serve
from playwright.sync_api import expect
from test_aifill import admin  # noqa: F401 (fixture: signs in, the first time through the first-run setup)
from test_v045 import _db
from test_v046 import _reviewer, _shot
from test_while_working import Held

OLD = {
    "first_name": "Jürgen",
    "last_name": "O’Quill-Smythe",
    "title": "Extrusion Planner",
    "company": "Müllerhaus Straße 9",
    "emails": ["jq@mullerhaus.example", "home.jq@quillpost.example"],
    "phones": [{"type": "work", "number": "(330) 555-7391 x204"}],
}


@pytest.fixture(scope="module")
def server():
    with serve() as s:
        yield s


@pytest.fixture
def cards(admin, server):  # noqa: F811
    """One old card in a batch of its own, flagged for the admin, and 204 newer ones. -> (page, the old card's number)"""
    c = _db(server)
    old = c.execute("SELECT MIN(id) FROM cards").fetchone()[0]
    if not old:
        me, t = admin.request.get("/api/me").json(), time.time()
        with c:
            for i in range(205):
                f = (
                    OLD
                    if i == 0
                    else {"first_name": "Page", "last_name": f"Filler{i}", "emails": [f"p{i}@filler.example"]}
                )
                q = "INSERT INTO cards(created,status,engine,raw_text,fields,image,note) VALUES(?,?,?,?,?,?,?)"
                row = (t + i, "pending", "test", "", json.dumps(f), f"no-{i}.jpg", "gasket quote" if i == 0 else "")
                cid = c.execute(q, row).lastrowid
                old = old or cid
                b = "old-one" if i == 0 else "new-ones"
                flag = json.dumps({"reason": "check the name", "by": "RR"}) if i == 0 else None
                q = "INSERT INTO card_meta(card_id,batch,batch_label,filename,needs_admin) VALUES(?,?,?,?,?)"
                c.execute(q, (cid, b, b, f"IMG_{9000 + i}.jpg", flag))
                q = "INSERT INTO card_history(card_id,ts,reviewer,action) VALUES(?,?,?,'scanned')"
                c.execute(q, (cid, t, me["initials"]))
    c.close()
    return admin, old


def test_search_in_all_batches_looks_at_every_card(cards, server):
    page, old = cards
    rows, empty, box = page.locator("#qBody tr"), page.locator("#qEmpty"), page.locator("#fText")
    page.goto("/ui#queue?s=pending&batch=all")
    expect(rows).to_have_count(200)
    box.fill("smythe jurgen")
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-id", str(old))
    expect(page.locator("#statusTabs button[data-s=pending]")).to_contain_text("(1)")
    _shot(page, "search_all")
    box.fill("smythe nobody")
    expect(empty).to_have_text("No pending cards match. Try “All”, or clear the filters or search.")
    box.fill("")
    expect(rows).to_have_count(200)
    # these filters look at the cards on the page only, and say so
    page.get_by_label("Duplicates").check()
    expect(empty).to_have_text("No match in the first 200 of 205 cards. Load more to look further.")
    _shot(page, "first_200")
    page.locator("#qMoreBtn").click()
    expect(empty).to_have_text("No pending cards match. Try “All”, or clear the filters or search.")
    page.get_by_label("Duplicates").uncheck()
    expect(rows).to_have_count(205)
    page.locator("#statusTabs button[data-s=approved]").click()
    expect(empty).to_have_text("No approved cards. See “Pending” or “All”.")
    # what was searched is a person's name: not in the server's log
    log = open(server["log"], encoding="utf-8").read()
    assert "GET /api/cards HTTP" in log and "smythe" not in log.lower()


def test_one_batch_and_all_batches_find_the_same(cards):
    """Two searches, one rule: the page's inside one batch, the server's over all of them."""
    page, old = cards
    typed = {
        "JURGEN": 1,
        "müllerhaus": 1,
        "strasse": 1,
        "Straße 9": 1,
        "o'quill": 1,
        "extrusion": 1,
        "quillpost.example": 1,
        "(330) 555-7391": 1,
        "+13305557391": 1,
        "(330) 555-7391 x204": 1,
        "330.555.7391 ext. 204": 1,
        "gasket": 1,
        "img_9000": 1,
        f"#{old}": 1,
        "jurgen sprocket": 0,
        "555-7392": 0,
        f"#{old}999": 0,
    }
    for batch in ("old-one", "all"):
        page.goto(f"/ui#queue?s=&batch={batch}")
        expect(page.locator("#fText")).to_have_value("")
        for q, n in typed.items():
            page.locator("#fText").fill(q)
            page.wait_for_function("q => new URLSearchParams(location.hash.split('?')[1]).get('q') === q", arg=q)
            expect(page.locator("#qLoading")).to_be_hidden()
            assert page.locator("#qBody tr").count() == n, (batch, q)


def test_a_newer_search_does_not_wait_for_an_older_one(cards):
    page, old = cards
    rows = page.locator("#qBody tr")
    page.goto("/ui#queue?s=pending&batch=all")
    expect(rows).to_have_count(200)
    slow = Held(page, "**/api/cards?*q=filler&*")
    page.locator("#fText").fill("filler")
    try:
        slow.arrived()
        page.locator("#fText").fill("quill")
        expect(rows).to_have_count(1)
    finally:
        slow.let_go()  # also when this fails: closing the browser waits for held requests
    page.wait_for_timeout(300)
    expect(rows).to_have_count(1)  # the late answer is about another search
    expect(rows.first).to_have_attribute("data-id", str(old))


def test_a_slip_corrected_while_the_list_loads(cards):
    """The list of batches comes first, and the cards are asked for with what is typed by then: here the slip."""
    page, old = cards
    rows, box = page.locator("#qBody tr"), page.locator("#fText")
    page.goto("/ui#queue?s=pending&batch=all")
    expect(rows).to_have_count(200)
    batches, slip = Held(page, "**/api/batches"), Held(page, "**/api/cards?*q=quillx&*")
    try:
        box.fill("quill")
        batches.arrived()
        box.fill("quillx")
        batches.let_go()
        slip.arrived()
        box.fill("quill")
        expect(rows).to_have_count(1)
    finally:
        batches.let_go()
        slip.let_go()
    page.wait_for_timeout(300)
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-id", str(old))


def test_review_queue_clicked_twice_shows_the_cards(cards):
    page, _ = cards
    page.goto("/ui#upload")
    slow = Held(page, "**/api/cards?*")
    link = page.get_by_role("link", name=re.compile("^Review queue"))
    try:
        link.click()
        slow.arrived()
        link.click()
        page.wait_for_timeout(200)
    finally:
        slow.let_go()
    expect(page.locator("#qBody tr").first).to_be_visible()


def test_a_csv_only_card_is_not_in_an_mc_trade_file(cards, server):
    """The page's filter goes by the MC Trade file, not by the "exported" mark, which a CSV also sets. A card that names no
    person will never be in one, so it is not listed as still to do."""
    page, _ = cards
    c, now, ids = _db(server), time.time(), []
    with c:
        for i, name in enumerate(("Csvonly", "Filed", "")):
            q = "INSERT INTO cards(created,status,engine,raw_text,fields,image,note) VALUES(?,'approved','test','',?,?,'')"
            who = (
                {"first_name": name, "last_name": "Export"} if name else {"no_person": True, "company": "Export Bakery"}
            )
            f = json.dumps(who | {"emails": [f"{name.lower() or 'shop'}@export.example"]})
            ids.append(c.execute(q, (now + i, f, f"x-{i}.jpg")).lastrowid)
            q = "INSERT INTO card_meta(card_id,batch,batch_label,filename,exported) VALUES(?,'files','files',?,?)"
            c.execute(q, (ids[i], f"x-{i}.jpg", now))
        q = "INSERT INTO exports(ts,username,initials,kind,filter,count,filename,card_ids) VALUES(?,?,?,?,?,?,?,?)"
        c.execute(q, (now, "admin", "AD", "csv", "approved", 3, "cards.csv", json.dumps(ids)))
        c.execute(q, (now, "admin", "AD", "xlsx", "approved", 1, "IMPORT-ME_test.xlsx", json.dumps(ids[1:2])))
    c.close()
    rows = page.locator("#qBody tr")
    page.goto("/ui#queue?s=approved&batch=files")
    expect(rows).to_have_count(3)
    page.get_by_label("Not in an MC Trade file yet").check()
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-id", str(ids[0]))


def test_the_needs_admin_badge_opens_those_cards(cards):
    page, old = cards
    page.goto("/ui#upload")
    page.reload()
    badge = page.get_by_role("link", name="1 needs admin")
    badge.click()
    rows = page.locator("#qBody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_have_attribute("data-id", str(old))
    expect(page.locator("#fNa")).to_be_checked()
    _shot(page, "needs_admin")
    # also while a batch of your own is being read, which otherwise takes the place of "All batches"
    page.goto("/ui#upload")
    page.evaluate("""async () => { const {S} = await import("/static/ui/core/state.js");
        S.B = {id: "new-ones", label: "new-ones", rows: [{k: "k39", file: "card.jpg", state: "reading", msg: ""}]}; }""")
    badge.click()
    expect(rows).to_have_count(1)
    expect(page.locator("#fBatch")).to_have_value("")
    page.reload()
    # inside a batch without such cards it is not "all done"
    page.goto("/ui#queue?s=pending&batch=new-ones&na=1")
    expect(page.locator("#qEmpty")).to_have_text(re.compile("^No pending cards in this batch match"))
    page.get_by_role("link", name=re.compile("^Review queue")).click()
    expect(page.locator("#fNa")).not_to_be_checked()


def test_only_an_admin_gets_show_archived(cards, new_page):
    page, _ = cards
    page.goto("/ui#queue")
    expect(page.get_by_label("Show archived")).to_be_visible()
    rv = _reviewer(page, new_page, user="rhea39")
    rv.goto("/ui#queue?s=pending&arch=1")
    expect(rv.locator("#qEmpty")).to_be_visible()
    expect(rv.get_by_label("Show archived")).to_be_hidden()
    expect(rv.locator("#naBadge")).to_be_hidden()
    _shot(rv, "reviewer")
