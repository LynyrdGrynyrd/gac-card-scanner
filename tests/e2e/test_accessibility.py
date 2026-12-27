"""The main screens in the light and the dark theme: axe-core (WCAG 2.2, level A and AA) finds nothing, and what it cannot see
(keyboard focus, uploads without a mouse, sizes on a phone) has its own tests. The cards are made up and written straight to
the data folder, so no photo is read. The colours of buttons that are off and of the focus ring are in
tests/unit/test_v04_screens.py (axe skips them). axe-core comes with axe-playwright-python (requirements-dev.txt), so nothing
is downloaded while the tests run."""

import json, os, re, subprocess, sys
import pytest
from axe_playwright_python.sync_playwright import Axe
from conftest import ADMIN, ROOT, serve
from playwright.sync_api import expect

AXE = Axe()
RULES = {
    "runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]},
    "resultTypes": ["violations"],
}
# runs in its own process: this one must not import the app (it would pick the wrong data folder)
SEED = """
import json, os, shutil
from app import store, ui
pic = os.path.join("tests", "synth2", "s2_02_right_light.jpg")
os.makedirs(ui.UP, exist_ok=True)
ids = {}
# all different: a look-alike blocks the export
NAMES = "Ada Rowe,Bea Lind,Cal Marsh,Dan Ortiz,Eve Stone,Flo Baker,Gus Nolan,Hal Pryor,Ivy Quill".split(",")
def card(key, status="pending", meta=None, **f):
    n = len(ids) + 1
    shutil.copy(pic, os.path.join(ui.UP, f"{key}.jpg"))
    first, last = NAMES[n - 1].split()
    base = {"first_name": first, "last_name": last, "title": "Owner", "company": f"Quill Labs {n}",
            "emails": [f"{first}@quill-labs{n}.example.com".lower()], "phones": [{"type": "work", "number": f"(330) 555-01{n:02d}"}],
            "website": f"quill-labs{n}.example.com", "address": "", "social": [], "confidence": {}, "overall_confidence": 0.9}
    c = ids[key] = store.add("seed", "raw text", base | f, f"{key}.jpg")
    ui.set_meta(c, batch="b1", batch_label="Colours", filename=f"{key}.jpg", sha256=key, **(meta or {}))
    ui.log(c, "EA", "scanned", detail={"file": f"{key}.jpg"})
    if status != "pending":
        with ui.db() as d:
            d.execute("UPDATE cards SET status=?, reviewer='EA' WHERE id=?", (status, c))
card("clean")
card("low", overall_confidence=0.5, confidence={"emails": 0.4, "company": 0.5, "phones": 0.4})
card("blocked", first_name="Morg4n", last_name="Tw4in", emails=["mp@pike"], confidence={"name": 0.7})
twin = {"emails": ["cora@twin.example.com"], "phones": [{"type": "work", "number": "(330) 555-0177"}]}
card("twin", first_name="Cora", last_name="Twin", company="Twin Co", **twin)
card("twin2", first_name="Cora", last_name="Twin", company="Twin Company", title="President", **twin)
card("done", status="approved")
card("no", status="rejected")
card("ai", meta={"ai_status": "suggested", "ai_detail": json.dumps({"finished": 1, "diff": {"title": {"from": "Owner", "to": "Co-owner"}}}),
                 "field_sources": json.dumps({"company": "edited:EA", "emails": "qr", "website": "ocr"})})
card("admin", first_name="H4l", meta={"needs_admin": json.dumps({"by": "RT", "reason": "a digit", "ts": 1})})
print(json.dumps(ids))
"""


@pytest.fixture(scope="module")
def server():
    with serve() as s:
        yield s


@pytest.fixture(scope="module")
def signed_in(browser, server):
    """First-time setup, the made-up cards, and the admin's sign-in for every test of this file."""
    c = browser.new_context(base_url=server["base"])
    page = c.new_page()
    page.goto("/ui")
    for label, value in (
        ("Your full name", ADMIN["display"]),
        ("Initials", ADMIN["initials"]),
        ("Username", ADMIN["username"]),
        (re.compile(r"^Password"), ADMIN["password"]),
        ("Repeat password", ADMIN["password"]),
    ):
        page.get_by_label(label).fill(value)
    page.get_by_role("button", name="Create admin and sign in").click()
    expect(page.get_by_role("heading", name="Scan business cards")).to_be_visible()
    env = dict(os.environ, GAC_DATA_DIR=server["data"], GAC_DB=os.path.join(server["data"], "cards.db"), GAC_BACKUP="0")
    r = subprocess.run([sys.executable, "-c", SEED], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    cookies = c.cookies()
    c.close()
    return {"cookies": cookies, "ids": json.loads(r.stdout.strip().splitlines()[-1])}


@pytest.fixture
def page(new_page, signed_in):
    p = new_page()
    p.context.add_cookies(signed_in["cookies"])
    p.emulate_media(reduced_motion="reduce")
    p.ids = signed_in["ids"]
    return p


def open_card(page, key):
    page.goto(f"/ui#review/{page.ids[key]}")
    expect(page.get_by_role("heading", name=f"Review card #{page.ids[key]}")).to_be_visible(
        timeout=20000
    )  # slow machines
    expect(page.locator("#rForm")).not_to_have_class(re.compile("loading"))


def open_all(page, where):
    page.evaluate("w => document.querySelectorAll(w + ' details').forEach(d => (d.open = true))", where)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_axe_finds_nothing_on_the_main_screens(page, new_page, theme):
    found = []

    def check(p, where):
        for v in AXE.run(p, options=RULES).response["violations"]:
            for n in v["nodes"]:
                why = "; ".join(x["message"] for x in n["any"] + n["all"] + n["none"])
                found.append(f"{where}: {v['id']} {n['target']} {why}")

    out = new_page()
    for p in (page, out):
        p.emulate_media(color_scheme=theme, reduced_motion="reduce")
    # signed out: sign-in (with an error), the privacy note, both help pages
    out.goto("/login")
    out.get_by_label("Username").fill("nobody")
    out.get_by_label(re.compile("^Password")).fill("wrong")
    out.get_by_role("button", name="Sign in").click()
    expect(out.locator("#err")).not_to_be_empty()
    check(out, "sign-in")
    for f in ("/privacy", "/static/ui/help.html", "/static/ui/help-admin.html"):
        out.goto(f)
        open_all(out, "body")
        check(out, f)
    # Scan: the options open, a file held over the box, the pointer on the main button
    page.goto("/ui#upload")
    expect(page.get_by_role("heading", name="Scan business cards")).to_be_visible()
    open_all(page, "#v-upload")
    page.evaluate("document.querySelector('#drop').classList.add('over')")
    page.locator("#bPhotos").hover()
    check(page, "scan")
    # Review queue: every status, keyboard focus in a row
    page.goto("/ui#queue")
    page.locator("#statusTabs button", has_text="All").click()
    expect(page.locator("#qBody tr")).to_have_count(len(page.ids))
    page.locator("#qBody .sel").first.focus()
    check(page, "queue")
    # Review: shaky fields and an unsaved change, a block, an AI suggestion, a look-alike and its merge dialog
    open_card(page, "low")
    page.locator("#title").fill("Founder")
    check(page, "review, shaky fields")
    page.locator("#title").fill("Owner")
    for key in ("blocked", "ai", "twin2"):
        open_card(page, key)
        open_all(page, "#v-review")
        check(page, "review, " + key)
    page.locator("#dSame").click()
    expect(page.locator("#dlg")).to_be_visible()
    check(page, "merge dialog")
    page.keyboard.press("Escape")
    # Export, then its summary sheet
    page.goto("/ui#export")
    expect(page.locator("#exGo")).to_be_enabled()
    open_all(page, "#v-export")
    check(page, "export")
    page.locator("#exGo").click()
    expect(page.locator("#dlg")).to_be_visible()
    open_all(page, "#dlg")
    check(page, "export sheet")
    page.keyboard.press("Escape")
    # Admin: every tab, the change-password dialog, a message with a button
    page.goto("/ui#admin")
    for tab in ("Reviewers", "Settings", "Audit log", "Quality"):
        page.locator("#adminTabs button", has_text=tab).click()
        if tab == "Quality":
            expect(page.locator("#qualityReport")).to_be_visible()
        open_all(page, "#v-admin")
        expect(page.locator("#adminTabs button", has_text=tab)).to_have_attribute("aria-pressed", "true")
        check(page, "admin, " + tab)
    page.locator("#pwChange").click()
    check(page, "change password")
    page.keyboard.press("Escape")
    page.evaluate("import('/static/ui/ui/toast.js').then(m => m.toast('#4 approved.', 60000, true))")
    expect(page.locator("#toast .toastbtn")).to_be_visible()
    check(page, "message with Undo")
    assert not found, "\n".join(found)


def test_settings_uploads_and_add_back_work_from_the_keyboard(page):
    """The two MC Trade uploads were hidden, so Tab never reached them; Add back took the focus without showing it."""
    page.goto("/ui#admin")
    page.locator("#adminTabs button", has_text="Settings").click()
    expect(page.locator("#sTpl")).not_to_contain_text("Checking")
    page.locator("#sAISkip").focus()
    seen = []
    for _ in range(12):
        page.keyboard.press("Tab")
        seen.append(page.evaluate("document.activeElement.id"))
        if seen[-1] in ("sTplFile", "sCrmFile"):
            ring = f"getComputedStyle(document.querySelector('label[for={seen[-1]}]')).outlineStyle"
            assert page.evaluate(ring) == "solid", seen[-1]
    assert {"sTplFile", "sCrmFile"} <= set(seen), seen
    with page.expect_file_chooser():
        page.locator("#sTplFile").focus()
        page.keyboard.press("Space")
    open_card(page, "clean")
    page.locator("#rawLink").focus()
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "backFile"
    assert page.evaluate("getComputedStyle(document.querySelector('label[for=backFile]')).outlineStyle") == "solid"


def test_letter_keys_can_be_switched_off(page):
    """WCAG 2.1.4: a bare letter approves or rejects, so there is a switch. On by default; Enter, arrows and Ctrl+Z stay."""
    open_card(page, "clean")
    page.locator("#h-r").focus()
    page.keyboard.press("r")
    expect(page.locator("#dlg")).to_be_visible()
    page.keyboard.press("Escape")
    open_all(page, "#v-review")
    page.locator("#keyLetters").uncheck()
    page.reload()
    open_card(page, "clean")
    expect(page.locator("#keyLetters")).not_to_be_checked()
    page.locator("#h-r").focus()
    here = page.url
    for k in ("r", "a", "j", "k", "u"):
        page.keyboard.press(k)
    page.wait_for_timeout(500)
    expect(page.locator("#dlg")).to_be_hidden()
    assert page.url == here and page.locator("#rStatus").inner_text().lower() == "pending"
    page.keyboard.press("ArrowLeft")
    expect(page).not_to_have_url(here)


def test_focus_comes_back_to_a_busy_button(page):
    """The button is off while it works, which dropped the focus to the page; a failed Add reviewer was not announced."""
    open_card(page, "low")
    page.locator("#title").fill("Co-owner")
    page.locator("#bSave").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#toast")).to_contain_text("Changes saved")
    expect(page.locator("#bSave")).to_be_focused()
    # with the mouse it stays free: fix a field, click Save, and Enter approves the card, as the legend under it says
    page.locator("#title").fill("Owner")
    page.locator("#bSave").click()
    expect(page.locator("#bSave")).to_be_enabled()
    expect(page.locator("#rDirty")).to_be_hidden()
    page.wait_for_timeout(700)  # the pause before Enter counts again
    page.keyboard.press("Enter")
    expect(page.locator("#toast")).to_contain_text(f"#{page.ids['low']} approved")
    page.locator("#toast .toastbtn").click()
    expect(page.locator("#toast")).to_contain_text("Undone")
    page.goto("/ui#admin")
    page.locator("#adminTabs button", has_text="Reviewers").click()
    page.locator("#uAdd").focus()
    page.keyboard.press("Enter")
    expect(page.locator("#uErr")).not_to_be_empty()
    expect(page.locator("#uAdd")).to_be_focused()
    assert page.locator("#uErr").get_attribute("role") == "alert"


def test_change_password_dialog_takes_enter_and_keeps_what_was_typed(page):
    page.goto("/ui#queue")
    page.locator("#pwChange").click()
    old, new = page.locator("#pwOld"), page.locator("#dlgInput")
    expect(old).to_be_focused()
    old.fill("not-my-password")
    new.fill("another-pass-22")
    new.press("Enter")
    expect(page.locator("#dlgErr")).to_have_text("Current password is wrong.")
    expect(page.locator("#dlgTitle")).to_have_text("Change password")
    expect(old).to_be_focused()
    expect(old).to_have_value("not-my-password")
    expect(new).to_have_value("another-pass-22")
    # the same password again: this file's other tests stay signed in
    old.fill(ADMIN["password"])
    new.fill(ADMIN["password"])
    old.press("Enter")
    expect(page.locator("#toast")).to_contain_text("Password changed")
    expect(page.locator("#dlg")).to_be_hidden()


def test_first_time_setup_marks_the_field_the_message_is_about(new_page):
    page = new_page()
    state = {"user": None, "needs_setup": True, "setup_allowed": True}
    page.route("**/api/auth/state", lambda r: r.fulfill(json=state))
    refusal = {"error": "Username: letters, numbers, . - _ only."}
    page.route("**/api/auth/setup", lambda r: r.fulfill(status=422, json=refusal))
    page.goto("/login")
    go = page.get_by_role("button", name="Create admin and sign in")
    expect(page.locator("#display")).to_be_focused()

    def marked(fid):
        expect(page.locator("#" + fid)).to_be_focused()
        assert page.evaluate("[...document.querySelectorAll('[aria-invalid=true]')].map(x => x.id)") == [fid]
        assert page.locator("#" + fid).get_attribute("aria-describedby") == "err"

    page.locator("#password").fill("long-enough-1")
    go.click()
    expect(page.locator("#err")).to_have_text("Passwords do not match.")
    marked("password2")
    page.locator("#password2").fill("long-enough-1")
    go.click()
    expect(page.locator("#err")).to_have_text("Please enter your name.")
    marked("display")
    page.locator("#display").fill("Erin Admin")
    page.locator("#username").fill("erin admin")
    go.click()
    expect(page.locator("#err")).to_contain_text("Username:")
    marked("username")


def test_every_field_with_a_problem_points_at_its_message(page):
    """Only first name, email and phone were marked, and what they pointed at was empty."""
    open_card(page, "blocked")
    page.locator("#bApprove").click()
    expect(page.locator("#rErr")).to_be_visible()
    bad = page.evaluate(
        """() => [...document.querySelectorAll("#fields [aria-invalid=true]")].map(e =>
             [e.id, document.getElementById(e.getAttribute("aria-describedby"))?.textContent || ""])"""
    )
    assert {"first_name", "last_name", "emails"} == {b[0] for b in bad}, bad
    assert all(text for _, text in bad), bad
    assert page.locator("#fields .f.err").count() == len(bad)
    # the next card has no marks
    open_card(page, "clean")
    assert page.locator("#fields [aria-invalid]").count() == 0


def test_marks_stay_with_the_card_they_belong_to(page):
    """Approve asks the server first. The answer came after the next card was opened, and marked that one."""
    for path in ("validate", f"cards/{page.ids['blocked']}"):
        open_card(page, "blocked")
        held = []
        page.route(f"**/api/{path}", lambda route: held.append(route))
        with page.expect_request(f"**/api/{path}"):
            page.locator("#bApprove").click()
        open_card(page, "clean")
        for route in held:
            route.continue_()
        page.unroute_all(behavior="wait")
        expect(page.locator("#toast")).to_contain_text("was not approved")
        page.wait_for_load_state("networkidle")
        assert page.locator("#fields [aria-invalid]").count() == 0
        expect(page.locator("#rErr")).to_be_hidden()


def test_leaving_unsaved_settings_asks_first(page):
    """A changed number of days was dropped without a word, and looked as if it was in force."""
    page.goto("/ui#admin")
    page.locator("#adminTabs button", has_text="Settings").click()
    expect(page.locator("#sImg")).not_to_have_value("")
    page.locator("#sImg").fill("77")
    page.locator("nav a", has_text="Export").click()
    expect(page.locator("#dlgTitle")).to_have_text("Leave without saving?")
    page.keyboard.press("Enter")  # Stay
    expect(page.locator("#sImg")).to_have_value("77")
    page.locator("#adminTabs button", has_text="Reviewers").click()
    page.locator("#dlgBtns button", has_text="Stay").click()
    expect(page.locator("#t-settings")).to_be_visible()
    # the other buttons of the page refresh it, but not over what was typed
    page.locator("#sRun").click()
    expect(page.locator("#dlgBody")).to_contain_text("not saved yet")
    with page.expect_response("**/api/admin/backup-status"):  # asked for by the refresh
        page.locator("#dlgBtns button", has_text="Delete now").click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("#sImg")).to_have_value("77")
    page.locator("nav a", has_text="Export").click()
    page.locator("#dlgBtns button", has_text="Leave").click()
    expect(page.locator("#v-export")).to_be_visible()
    # nothing changed: no question
    page.goto("/ui#admin")
    page.locator("#adminTabs button", has_text="Settings").click()
    expect(page.locator("#sImg")).not_to_have_value("77")
    expect(page.locator("#sImg")).not_to_have_value("")
    page.locator("nav a", has_text="Export").click()
    expect(page.locator("#v-export")).to_be_visible()


def test_an_update_or_a_lost_sign_in_does_not_nag_about_unsaved_settings(page):
    """The page reloads itself after an update of the scanner; with unsaved settings that was the browser's own "Leave site?"
    box, again at every request. The scanner's notice says it instead."""
    native = []
    page.on("dialog", lambda d: (native.append(d.type), d.dismiss()))
    page.goto("/ui#admin")
    page.locator("#adminTabs button", has_text="Settings").click()
    expect(page.locator("#sImg")).not_to_have_value("")
    page.locator("#sImg").press("End")  # a real key: without one the browser never asks
    page.keyboard.type("7")

    def newer(route):
        r = route.fetch()
        route.fulfill(response=r, headers={**r.headers, "x-gac-asset": "0123456789"})

    page.route("**/api/admin/retention/preview", newer)
    page.locator("#sRun").click()
    expect(page.locator("#verWarn")).to_contain_text("The scanner was updated")
    page.locator("#dlgBtns button", has_text="Cancel").click()
    assert not native
    page.route("**/api/admin/settings", lambda r: r.fulfill(status=401, json={"error": "Please sign in."}))
    page.locator("#sSave").click()
    expect(page).to_have_url(re.compile("/login"))
    assert not native


def test_queue_on_a_narrow_screen_and_the_tick_boxes(page):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/ui#queue")
    expect(page.locator("#qBody tr").first).to_be_visible()
    assert page.locator("#fBatch").bounding_box()["width"] > 200  # was 22 px: only the arrow
    for a in page.locator("nav[aria-label=Main] a:visible").all():
        assert a.bounding_box()["height"] >= 44, a.inner_text()
    page.set_viewport_size({"width": 1366, "height": 900})
    for sel in ("#statusTabs button", "nav[aria-label=Main] a", ".btn", "select", "#fText"):
        for b in page.locator(f"{sel}:visible").all():
            assert b.bounding_box()["height"] >= 44, (sel, b.inner_text())
    # a click beside the small box ticks it; it used to open the card
    row = page.locator("#qBody tr").first
    cell = row.locator("td").first.bounding_box()
    page.mouse.click(cell["x"] + 3, cell["y"] + 3)
    expect(row.locator(".sel")).to_be_checked()
    expect(page.locator("#bulkApprove")).to_be_enabled()
    assert "#queue" in page.url
    row.locator(".sel").click()
    expect(row.locator(".sel")).not_to_be_checked()
    expect(page.locator("#bulkApprove")).to_be_disabled()
