"""The pages on a slow or failing network, while somebody goes on working: reload and app update during an upload, leaving a card
while Approve runs, lost answers, late answers, and a phone whose pairing ends. Made-up cards only."""

import contextlib, json, os, re, time
from conftest import ADMIN, _free_port, serve
from playwright.sync_api import expect
from test_flows import CARDS, STATE, card_json, signed_in_admin, wait_card
from test_v045 import CLEAN, _db, _open, _set
from test_v046 import _reviewer


def _person(first, last, n):
    dom = f"{last.lower()}-works.com"
    return dict(
        CLEAN,
        first_name=first,
        last_name=last,
        emails=[f"{first.lower()}@{dom}"],
        website=dom,
        company=f"{last} Works",
        phones=[{"type": "work", "number": f"(330) 555-08{n}"}],
    )


def _cards(page, server, batch, *people, show=True):
    """A batch of cards made straight in the database (nothing here is about reading photos). The first one is open."""
    page.goto("/ui#export")  # any page: the address is needed to ask who is signed in
    me = page.request.get("/api/me").json()
    c, ids, t = _db(server), [], time.time()
    with c:
        for who in people:
            row = (t, "pending", "test", "", json.dumps(who), f"no-photo-{batch}.jpg".replace(" ", "-"))
            q = "INSERT INTO cards(created,status,engine,raw_text,fields,image) VALUES(?,?,?,?,?,?)"
            ids.append(c.execute(q, row).lastrowid)
            q = "INSERT INTO card_meta(card_id,batch,batch_label,filename) VALUES(?,?,?,'')"
            c.execute(q, (ids[-1], batch, batch))
            q = "INSERT INTO card_history(card_id,ts,reviewer,action) VALUES(?,?,?,'scanned')"
            c.execute(q, (ids[-1], t, me["initials"]))
        c.execute("INSERT INTO batch_owners(batch,user_id,ts) VALUES(?,?,?)", (batch, me["id"], t))
    c.close()
    page.evaluate("ids => { sessionStorage.order = JSON.stringify(ids) }", ids)
    if show:
        _open(page, ids[0])
    return ids


class Held:
    """Requests that wait until let_go(): a slow network, without a guess at how long the test needs."""

    def __init__(self, page, url, method=None):
        self.page, self.url, self.waiting, self.open = page, url, [], False

        def on(route):
            if self.open or (method and route.request.method != method):
                return route.continue_()
            self.waiting.append(route)

        self.on = on
        page.route(url, on)

    def arrived(self, n=1):
        for _ in range(100):
            if len(self.waiting) >= n:
                return
            self.page.wait_for_timeout(50)
        raise AssertionError(f"{len(self.waiting)} of {n} requests came")

    def let_go(self):
        self.open = True
        for r in self.waiting:
            r.continue_()
        self.waiting = []


@contextlib.contextmanager
def _offline_ok(browser, server):
    """A signed-in page whose console may hold failed requests (new_page allows none); script errors still count."""
    ctx = browser.new_context(base_url=server["base"], accept_downloads=True)
    ctx.set_default_timeout(20000)
    ctx.add_cookies(STATE["admin"]["cookies"])
    page, errors = ctx.new_page(), []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        yield page
    finally:
        ctx.close()
    assert not errors, errors


def _status(page, cid, want):
    for _ in range(40):
        if card_json(page, cid)["status"] == want:
            return
        page.wait_for_timeout(200)
    assert card_json(page, cid)["status"] == want


# ---------------------------------------------------------------- uploads
def _start_upload(page, names, batch):
    page.goto("/ui#upload")
    page.evaluate("() => { sessionStorage.whoSigned = '1' }")
    page.locator("#upMore > summary").click()
    page.get_by_label("Batch name").fill(batch)
    page.locator("#fPhotos").set_input_files([os.path.join(CARDS, n) for n in names])


FIVE = ["card1_left.jpg", "card2_center.jpg", "card3_dark.jpg", "card1_left.jpg", "card2_center.jpg"]


def test_a_reload_during_an_upload_asks_first_and_says_what_is_unsure(new_page):
    page = signed_in_admin(new_page)
    jobs = Held(page, "**/api/jobs", "POST")
    _start_upload(page, FIVE, "E2E reload")
    jobs.arrived(3)
    rows = page.locator("#batchList li")
    expect(rows.filter(has_text="Uploading…")).to_have_count(3)
    asked = []

    def answer(d):
        asked.append(d.type)
        d.accept()  # reload anyway

    page.on("dialog", answer)
    page.goto("/ui#queue?s=pending&batch=all")  # leaving the Scan page doesn't stop the upload
    page.reload()
    assert asked == ["beforeunload"]
    # the photos are gone with the page: the queue doesn't wait for them as if they were still being read
    expect(page.locator("#fBatch")).to_be_enabled(timeout=15000)
    assert "being read" not in page.locator("#v-queue").inner_text()
    page.goto("/ui#upload")
    expect(rows.filter(has_text="This photo may have arrived. Check the queue before adding it again.")).to_have_count(
        3
    )
    expect(rows.filter(has_text="Not sent before the page reloaded. Add this photo again.")).to_have_count(2)
    expect(page.locator("#clearBatch")).to_be_visible()
    page.reload()
    assert asked == ["beforeunload"]  # nothing is waiting any more: no question
    jobs.let_go()  # the end of a test waits for every request it holds


def test_signing_out_during_an_upload_does_not_ask_twice(new_page):
    page = signed_in_admin(new_page)
    # its own sign-in: signing out must not end the one the other tests use
    page.goto("/login")
    page.request.post("/api/auth/login", data={k: ADMIN[k] for k in ("username", "password")}, headers=_origin(page))
    jobs = Held(page, "**/api/jobs", "POST")
    _start_upload(page, FIVE[:2], "E2E sign out")
    jobs.arrived(2)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.type), d.accept()))
    page.locator("#logout").click()
    expect(page).to_have_url(re.compile("/login"))
    assert asked == []
    jobs.let_go()  # as above


def _origin(page):
    return {"Origin": re.match(r"https?://[^/]+", page.url).group(0)}


def test_an_app_update_during_an_upload_keeps_the_waiting_photos(new_page):
    page = signed_in_admin(new_page)
    jobs = Held(page, "**/api/jobs", "POST")
    _start_upload(page, FIVE, "E2E update")
    jobs.arrived(3)

    def newer(route):
        r = route.fetch()
        route.fulfill(response=r, headers={**r.headers, "x-gac-asset": "0123456789ab"})

    page.route("**/api/batches*", newer)
    page.evaluate("() => { window.samePage = true }")
    page.goto("/ui#queue?s=pending&batch=all")
    expect(page.locator("#verWarn")).to_contain_text("The scanner was updated.")
    page.wait_for_timeout(500)
    assert page.evaluate("() => window.samePage === true")
    page.unroute("**/api/batches*")
    jobs.let_go()
    page.goto("/ui#upload")
    # three photos and two copies of them: every one was sent and answered
    expect(page.locator("#batchSummary")).to_contain_text("5 of 5 finished", timeout=180000)


# ---------------------------------------------------------------- leaving a card while Approve runs
def test_leaving_while_the_approval_is_saved(new_page, server):
    page = signed_in_admin(new_page)
    a, b, c = _cards(
        page,
        server,
        "E2E leave save",
        _person("Abel", "Quarry", 10),
        _person("Bess", "Rowan", 11),
        _person("Cleo", "Sutter", 12),
    )
    save = Held(page, f"**/api/cards/{a}", "POST")
    page.locator("#bApprove").click()
    save.arrived()
    page.keyboard.press("j")
    expect(page.locator("#last_name")).to_have_value("Rowan")
    page.keyboard.press("j")
    expect(page.locator("#last_name")).to_have_value("Sutter")
    page.locator("#bReject").click()  # one save at a time, and that is said
    expect(page.locator("#toast")).to_contain_text(f"Card #{a} is still being saved.")
    save.let_go()
    toast = page.locator("#toast")
    expect(toast).to_contain_text(f"#{a} approved")
    page.wait_for_timeout(700)
    assert not page.locator("#dlg[open]").count()
    assert page.url.endswith(f"#review/{c}")  # not pulled to the card after #a
    expect(page.locator("#last_name")).to_have_value("Sutter")
    expect(page.locator("#bApprove")).to_be_enabled()
    expect(page.locator("#rStatus")).to_have_text("pending")
    toast.get_by_role("button", name="Undo").click()
    _status(page, a, "pending")


def test_leaving_while_the_approval_is_prepared(new_page, server):
    page = signed_in_admin(new_page)
    a, b = _cards(page, server, "E2E leave check", _person("Dora", "Tully", 20), _person("Emil", "Upham", 21))
    check = Held(page, "**/api/validate")
    page.locator("#bApprove").click()
    check.arrived()
    page.keyboard.press("j")  # Approve goes on to the next card by itself; J waits for it
    page.wait_for_timeout(400)
    assert page.url.endswith(f"#review/{a}")
    page.locator("nav").get_by_role("link", name="Export").click()
    expect(page.locator("#v-export")).to_be_visible()
    check.let_go()
    expect(page.locator("#toast")).to_contain_text(f"#{a} approved")
    page.wait_for_timeout(700)
    assert page.url.endswith("#export")
    _status(page, a, "approved")
    assert card_json(page, b)["status"] == "pending"


def test_a_card_that_could_not_be_approved_says_so_on_the_next_page(new_page, server):
    page = signed_in_admin(new_page)
    a, b = _cards(page, server, "E2E leave refused", _person("Faye", "Vester", 30), _person("Gene", "Wicker", 31))
    save = Held(page, f"**/api/cards/{a}", "POST")
    page.locator("#bApprove").click()
    save.arrived()
    page.goto(f"/ui#review/{b}")
    expect(page.locator("#last_name")).to_have_value("Wicker")
    _set(server, a, fields=_person("Faye", "Changed", 32))  # somebody else saved the card meanwhile
    save.let_go()
    expect(page.locator("#toast")).to_contain_text(f"Card #{a} was not approved")
    assert not page.locator("#dlg[open]").count()
    expect(page.locator("#last_name")).to_have_value("Wicker")
    assert page.url.endswith(f"#review/{b}") and card_json(page, a)["status"] == "pending"


def test_queue_recovers_after_an_interrupted_ai_refresh(new_page, server, browser):
    signed_in_admin(new_page)
    with _offline_ok(browser, server) as page:
        (cid,) = _cards(page, server, "refresh", _person("Gail", "Walnut", 63), show=False)
        _set(server, cid, ai="checking")
        page.goto("/ui#queue?batch=refresh")
        row = page.locator("#qBody tr").filter(has_text="Walnut")
        expect(row).to_contain_text("AI checking")
        selected = row.get_by_role("checkbox")
        selected.check()
        selected.focus()
        with page.expect_response(lambda r: "/api/cards?batch=refresh" in r.url and r.status == 304, timeout=12000):
            pass
        expect(selected).to_be_focused()
        page.route("**/api/cards?batch=refresh", lambda r: r.abort(), times=1)
        _set(server, cid, ai="checked")
        expect(page.locator("#qStale")).to_be_visible(timeout=12000)
        expect(row).to_contain_text("AI-checked", timeout=15000)
        expect(page.locator("#qStale")).to_be_hidden()
        expect(selected).to_be_checked()
        expect(selected).to_be_focused()


def test_a_single_retrying_card_keeps_the_queue_live(new_page, server):
    page = signed_in_admin(new_page)
    (cid,) = _cards(page, server, "retryone", _person("Mira", "Beech", 65), show=False)
    with contextlib.closing(_db(server)) as conn, conn:
        conn.execute(
            "UPDATE card_meta SET ai_status='failed', ai_detail=? WHERE card_id=?",
            (json.dumps({"retrying": True}), cid),
        )
    page.goto("/ui#queue?batch=retryone")
    row = page.locator("#qBody tr").filter(has_text="Beech")
    expect(row).to_contain_text("AI check failed")
    _set(server, cid, ai="checked")
    expect(row).to_contain_text("AI-checked", timeout=12000)


def test_a_lost_answer_never_says_nothing_changed(new_page, server, browser):
    signed_in_admin(new_page)
    with _offline_ok(browser, server) as page:
        (a,) = _cards(page, server, "E2E lost answer", _person("Hugh", "Yarrow", 40))

        def lost(route):
            if route.request.method != "POST":
                return route.continue_()
            route.fetch()  # the server saves the card, the answer doesn't come back
            route.abort()

        page.route(f"**/api/cards/{a}", lost)
        page.locator("#bApprove").click()
        expect(page.locator("#toast")).to_contain_text(f"#{a} approved")
        assert not page.locator("#dlg[open]").count()
        expect(page.locator("#rStatus")).to_have_text("approved")


def test_j_pressed_twice_while_a_card_loads_moves_two_cards(new_page, server):
    page = signed_in_admin(new_page)
    a, b, c = _cards(
        page,
        server,
        "E2E two steps",
        _person("Ilse", "Zander", 50),
        _person("Joel", "Abbot", 51),
        _person("Kira", "Brand", 52),
    )
    load = Held(page, f"**/api/cards/{b}", "GET")
    page.keyboard.press("j")
    load.arrived()
    page.keyboard.press("j")
    wait_card(page, c)
    load.let_go()
    expect(page.locator("#last_name")).to_have_value("Brand")


# ---------------------------------------------------------------- the export
def test_export_keeps_its_selection_until_save_finishes(new_page, server):
    page = signed_in_admin(new_page)
    (cid,) = _cards(page, server, "quietday", _person("Bo", "Willow", 66), show=False)
    _set(server, cid, status="approved")
    page.goto("/ui#export")
    page.locator("#v-export summary", has_text="Format").click()
    page.get_by_label("Spreadsheet (CSV)").check()
    save = Held(page, "**/api/export/csv?*", "POST")
    page.locator("#exGo").click()
    page.locator("#dlg[open]").get_by_role("button", name="Save", exact=True).click()
    save.arrived()
    for control in ("#exStatus", "#exBatch", 'input[name="exKind"][value="xlsx"]'):
        expect(page.locator(control)).to_be_disabled()
    with page.expect_download():
        save.let_go()
    expect(page.locator("#exDone")).to_contain_text("exported")
    expect(page.locator("#exBatch")).to_be_enabled()
    page.locator("#exStatus").select_option("pending")
    expect(page.locator("#exDone")).to_be_hidden()


def test_an_export_whose_answer_is_lost_points_to_the_file(new_page, server, browser):
    signed_in_admin(new_page)
    with _offline_ok(browser, server) as page:
        (a,) = _cards(page, server, "E2E lost export", _person("Lars", "Colby", 60))
        _set(server, a, status="approved")

        def lost(route):
            route.fetch()
            route.abort()

        def export():
            page.goto("/ui#export")
            page.locator("#v-export details > summary", has_text="Format").click()
            page.get_by_label("Spreadsheet (CSV)").check()
            expect(page.locator("#exGo")).to_be_enabled()
            page.locator("#exGo").click()
            page.locator("#dlg[open]").get_by_role("button", name="Save", exact=True).click()

        page.route("**/api/export/csv?*", lost)
        export()
        done = page.locator("#exDone")
        expect(done).to_have_text("The file was made but did not arrive. Download it below.")
        first = page.locator("#exHist tr").first
        expect(first).to_contain_text("CSV")
        with page.expect_download() as dl:
            first.get_by_role("link", name="Download").click()
        assert "Colby" in open(dl.value.path(), encoding="utf-8-sig").read()


# ---------------------------------------------------------------- late answers
def test_a_late_check_is_not_shown_on_another_card(new_page, server):
    page = signed_in_admin(new_page)
    a, b = _cards(page, server, "E2E late check", _person("Mona", "Dalby", 70), _person("Nils", "Ember", 71))
    check = Held(page, "**/api/validate")
    page.locator("#emails").fill("broken@")
    check.arrived()
    page.goto(f"/ui#review/{b}")
    page.locator("#dlg[open]").get_by_role("button", name="Leave").click()
    wait_card(page, b)
    check.let_go()
    page.wait_for_timeout(800)
    expect(page.locator("#rErr")).to_be_hidden()
    assert a != b


def test_a_draft_on_its_way_does_not_come_back_after_the_save(new_page, server):
    page = signed_in_admin(new_page)
    (a,) = _cards(page, server, "E2E late draft", _person("Olga", "Finch", 80))
    draft = Held(page, f"**/api/cards/{a}/draft")
    page.locator("#title").fill("Vice President")
    draft.arrived()  # sent, but still on its way when Save is pressed
    page.locator("#bSave").click()
    page.wait_for_timeout(1500)  # the save must not overtake it
    draft.let_go()
    expect(page.locator("#toast")).to_contain_text("Changes saved.")
    page.wait_for_timeout(500)
    d = card_json(page, a)
    assert d["card"]["fields"]["title"] == "Vice President" and "my_draft" not in d


def test_approve_is_available_only_when_the_edit_save_finishes(new_page, server):
    page = signed_in_admin(new_page)
    (a,) = _cards(page, server, "E2E save then approve", _person("Lena", "Hills", 89))
    save = Held(page, f"**/api/cards/{a}", "POST")
    page.locator("#title").fill("Editor")
    page.locator("#bSave").click()
    save.arrived()
    try:
        expect(page.locator("#bApprove")).to_be_disabled(timeout=1500)
        expect(page.locator("#bReject")).to_be_disabled()
        page.keyboard.press("r")
    finally:
        save.let_go()
    expect(page.locator("#toast")).to_contain_text("Changes saved.")
    # The server may acknowledge the save before the form finishes refreshing.
    with page.expect_response(lambda r: r.url.endswith(f"/api/cards/{a}") and r.request.method == "POST"):
        page.locator("#bApprove").click()
    result = card_json(page, a)
    assert result["status"] == "approved" and result["card"]["fields"]["title"] == "Editor"


def test_the_cursor_stays_where_it_is_when_the_card_is_read_again(new_page, server):
    page = signed_in_admin(new_page)
    (a,) = _cards(page, server, "E2E cursor", _person("Pete", "Garner", 90))
    save = Held(page, f"**/api/cards/{a}", "POST")
    page.locator("#title").fill("Owner")
    page.locator("#bSave").click()
    save.arrived()
    page.locator("#company").focus()
    page.evaluate("() => document.getElementById('company').setSelectionRange(6, 6)")
    page.keyboard.type("AB")
    save.let_go()
    expect(page.locator("#toast")).to_contain_text("Changes saved.")
    expect(page.locator("#bSave")).to_be_enabled()
    page.wait_for_timeout(500)
    page.keyboard.type("CD")
    expect(page.locator("#company")).to_have_value("GarnerABCD Works")


# ---------------------------------------------------------------- sign-out and Undo
def test_a_failed_sign_out_says_so_and_keeps_the_page_safe(new_page, server):
    page = signed_in_admin(new_page)
    (a,) = _cards(page, server, "E2E sign out", _person("Quin", "Harper", 95))
    busy = '{"error": "The database is busy."}'
    page.route(
        "**/api/auth/logout", lambda r: r.fulfill(status=400, content_type="application/json", body=busy)
    )  # a 5xx is a console error, which no browser test may leave behind
    page.locator("#title").fill("Founder")
    page.wait_for_timeout(600)
    page.locator("#logout").click()
    page.locator("#dlg[open]").get_by_role("button", name="Sign out").click()
    expect(page.locator("#toast")).to_contain_text("You are still signed in. Try again.")
    assert page.evaluate("id => Object.keys(localStorage).some(k => k.endsWith('-' + id))", a)  # the draft is back
    page.goto("/ui#upload")
    expect(page.locator("#dlg[open]").get_by_role("heading")).to_have_text(f"Leave card #{a}?")
    page.locator("#dlg[open]").get_by_role("button", name="Leave").click()
    expect(page.locator("#v-upload")).to_be_visible()  # the page change would close the next question too
    # the same from the question on the Scan page
    page.evaluate("() => { delete sessionStorage.whoSigned; delete sessionStorage.whoOk }")
    page.locator("#fPhotos").set_input_files(os.path.join(CARDS, FIVE[0]))
    page.locator("#dlg[open]").get_by_role("button", name="No, sign out so I can sign in").click()
    expect(page.locator("#toast")).to_contain_text("You are still signed in. Try again.")
    assert page.url.endswith("#upload")


def test_undo_on_the_export_page_undoes_what_the_button_names(new_page, server):
    adm = signed_in_admin(new_page)
    page = _reviewer(adm, new_page, user="wanda25")
    (old,) = _cards(page, server, "E2E undo older", _person("Rolf", "Ibsen", 97), show=False)
    _cards(page, server, "E2E undo newer", _person("Sven", "Jarvis", 98), show=False)
    _open(page, old)
    page.locator("#bApprove").click()
    _status(page, old, "approved")
    expect(page.locator("#undoBtn")).to_contain_text(f"#{old}")
    page.locator("nav").get_by_role("link", name="Export").click()
    expect(page.locator("#v-export")).to_be_visible()
    page.locator("#undoBtn").click()
    _status(page, old, "pending")


# ---------------------------------------------------------------- the phone
@contextlib.contextmanager
def _paired(browser):
    """An app of its own with a phone connected to it: (the phone's page, a function that makes a new code, one that stops it)."""
    with serve(PHONE_HOST="127.0.0.1", PHONE_PORT=str(_free_port())) as s:
        desk, h = browser.new_context(), {"Origin": s["base"]}
        r = desk.request.post(s["base"] + "/api/auth/setup", data=ADMIN, headers=h)
        assert r.ok, r.text()
        h["X-CSRF-Token"] = next(c["value"] for c in desk.cookies() if c["name"] == "gac_csrf")

        def code(name="Fair"):
            return desk.request.post(s["base"] + "/api/phone/start", data={"batch_label": name}, headers=h).json()

        def stop():
            assert desk.request.post(s["base"] + "/api/phone/stop", data={}, headers=h).ok

        ctx = browser.new_context()
        ctx.set_default_timeout(20000)
        page, errors = ctx.new_page(), []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(code()["url"])
        expect(page.locator("#who")).to_contain_text("Connected to")
        try:
            yield page, code, stop
        finally:
            ctx.close()
            desk.close()
        assert not errors, errors


AGAIN = "Scan a new code, then come back to this page and press Send again."


def test_a_photo_is_kept_when_the_pairing_has_ended(browser):
    with _paired(browser) as (page, code, stop):
        send, msg = page.get_by_role("button", name="Send card"), page.locator("#msg")
        page.set_input_files("#fFront", os.path.join(CARDS, "card1_left.jpg"))
        code()  # a new code ends the one this phone has
        send.click()
        expect(msg).to_contain_text(AGAIN)
        expect(page.locator("#exp")).to_have_text("Code ended")
        assert page.locator("#pFront").get_attribute("src") and send.is_enabled()
        # the camera app opens the new code in a page of its own
        other = page.context.new_page()
        other.goto(code()["url"])
        expect(other.locator("#who")).to_contain_text("Connected to")
        send.click()
        expect(msg).to_contain_text("Card 1 sent")
        expect(page.locator("#exp")).to_have_text("15 min left")

        # the code is stopped and nothing answers any more: no "Failed to fetch"
        page.set_input_files("#fFront", os.path.join(CARDS, "card2_center.jpg"))
        stop()
        page.wait_for_timeout(1000)
        send.click()
        expect(msg).to_contain_text("Can't reach the computer. Check the Wi-Fi.")
        expect(msg).to_contain_text("scan a new one, then come back to this page and press Send again.")
        assert page.locator("#pFront").get_attribute("src") and send.is_enabled()
        other.goto(code()["url"])
        send.click()
        expect(msg).to_contain_text("Card 2 sent")
        # the new code knows nothing about the first photo, so the page doesn't wait for it for ever
        expect(page.locator("#list li")).to_have_count(2)
        expect(page.locator("#list")).not_to_contain_text("waiting", timeout=60000)


def test_send_waits_for_the_new_photo(browser):
    with _paired(browser) as (page, code, stop):
        send = page.get_by_role("button", name="Send card")
        page.set_input_files("#fFront", os.path.join(CARDS, "card1_left.jpg"))
        expect(send).to_be_enabled()
        page.evaluate(
            """() => { const real = window.createImageBitmap;
                       window.createImageBitmap = async (...a) => { await new Promise(r => (window.goOn = r)); return real(...a) } }"""
        )
        page.set_input_files("#fFront", os.path.join(CARDS, "card2_center.jpg"))
        page.wait_for_timeout(300)
        assert send.is_disabled() and not page.locator("#pFront").get_attribute("src")
        page.evaluate("() => goOn()")
        expect(send).to_be_enabled()


def test_a_card_that_could_not_be_sent_stays_complete(browser):
    """The front of the next card could be taken during the upload: when that failed, Send put it together with the old back."""
    with _paired(browser) as (page, code, stop):
        send, msg = page.get_by_role("button", name="Send card"), page.locator("#msg")
        page.set_input_files("#fFront", os.path.join(CARDS, "card1_left.jpg"))
        page.set_input_files("#fBack", os.path.join(CARDS, "card2_center.jpg"))
        expect(page.locator("#pBack")).to_have_attribute("src", re.compile("blob:"))
        expect(send).to_be_enabled()
        shown = [page.locator(i).get_attribute("src") for i in ("#pFront", "#pBack")]
        up = Held(page, "**/m/api/upload")
        send.click()
        up.arrived()
        photo = [page.locator(i) for i in ("#bFront", "#bBack", "#bFile", "#snap", "#camApp")]
        for b in photo:
            expect(b).to_be_disabled()
        expect(send).to_be_disabled()
        up.waiting.pop().abort()
        expect(msg).to_contain_text("Can't reach the computer")
        assert [page.locator(i).get_attribute("src") for i in ("#pFront", "#pBack")] == shown
        for b in photo:
            expect(b).to_be_enabled()
        up.let_go()
        send.click()
        expect(msg).to_contain_text("Card 1 sent")
        expect(page.locator("#list li")).to_contain_text("Card 1 (front + back)")
        expect(photo[0]).to_be_enabled()
        assert send.is_disabled() and not page.locator("#pBack").get_attribute("src")


def test_a_name_typed_for_an_earlier_event_does_not_replace_the_new_one(browser):
    """The phone remembers the name typed on it: at the next event its cards went into the batch of the one before."""
    with _paired(browser) as (page, code, stop):

        def scan(name):
            p = page.context.new_page()
            p.goto(code(name)["url"])
            expect(p.locator("#who")).to_contain_text("Connected to")
            return p.locator("#batch")

        def type_(field, name):
            field.fill(name)
            field.press("Tab")

        first = page.locator("#batch")
        expect(first).to_have_value("Fair")
        type_(first, "Morning Fair")
        expect(scan("fair ")).to_have_value("Morning Fair")  # the same event goes on
        expect(scan("")).to_have_value("Morning Fair")  # the computer gave no name
        dinner = scan("Evening Dinner")
        expect(dinner).to_have_value("Evening Dinner")
        expect(first).to_have_value("Morning Fair")  # a card kept on the first page still belongs to that event
        dinner.page.reload()
        expect(dinner).to_have_value("Evening Dinner")
        # typed for a code without a name, so it says nothing about the event that has one
        type_(scan(""), "Garden Gala")
        expect(scan("Evening Dinner")).to_have_value("Evening Dinner")
