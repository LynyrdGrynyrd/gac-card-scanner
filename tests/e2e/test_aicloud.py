"""AICLOUD (2026-11-20): the Settings page. "Where cards are read" is "On this computer" until an admin picks the cloud service,
reads the notice, ticks the box and enters a key. A stand-in HTTP server plays the provider; nothing real is called."""

import json, os, re, sqlite3, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest
from playwright.sync_api import expect
from conftest import ADMIN, serve
from test_flows import scan

KEY = "sk-e2e-0123456789abcdef"
SEEN = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        SEEN.append((self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
        b = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


@pytest.fixture(scope="module")
def server():  # its own app, so the shared first-run test of test_flows still finds a fresh one
    with serve() as s:
        yield s


@pytest.fixture
def admin(new_page):
    page = new_page()
    page.goto("/ui")
    if "/setup" in page.url:
        page.get_by_label("Your full name").fill(ADMIN["display"])
        page.get_by_label("Initials").fill(ADMIN["initials"])
        page.get_by_label("Username").fill(ADMIN["username"])
        page.get_by_label(re.compile(r"^Password")).fill(ADMIN["password"])
        page.get_by_label("Repeat password").fill(ADMIN["password"])
        page.get_by_role("button", name="Create admin and sign in").click()
    elif "/login" in page.url:
        page.get_by_label("Username").fill(ADMIN["username"])
        page.get_by_label(re.compile(r"^Password")).fill(ADMIN["password"])
        page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Scan business cards")).to_be_visible()
    return page


def settings(page):
    page.goto("/ui#admin")
    page.reload()
    page.locator(
        "#adminTabs button[data-t=settings]"
    ).click()  # (a fresh page: its values are filled in once, after a short load)
    expect(page.locator("#sSrc")).to_be_visible()
    expect(page.locator("#sCBase")).not_to_have_value("")  # the page has filled its values


def test_settings_page_cloud_flow(admin, server):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        page = admin
        settings(page)
        src = page.locator("#sSrc")
        expect(src).to_have_value("local")
        expect(page.locator("#cloudFields")).to_be_hidden()  # off by default
        src.select_option("cloud")
        expect(page.locator("#cloudNotice")).to_contain_text("sent to this service")
        expect(page.locator("#cloudNotice")).to_contain_text("free tier")
        expect(page.locator("#sCConsent")).not_to_be_checked()
        page.locator("#sCBase").fill(base)
        page.locator("#sCKey").fill(KEY)
        page.locator("#sSave").click()  # no tick: refused, nothing sent
        expect(page.locator("#toast")).to_contain_text("Tick the box")
        assert not SEEN
        settings(page)
        expect(page.locator("#sSrc")).to_have_value("local")
        page.locator("#sSrc").select_option("cloud")
        page.locator("#sCBase").fill(base)
        page.locator("#sCKey").fill(KEY)
        page.locator("#sCConsent").check()
        page.locator("#sSave").click()
        expect(page.locator("#toast")).to_contain_text("Cloud service: OK", timeout=20000)
        assert len(SEEN) == 1 and b"image_url" not in SEEN[0][1]
        settings(page)
        expect(page.locator("#sSrc")).to_have_value("cloud")
        expect(page.locator("#sCKey")).to_have_value("")
        expect(page.locator("#sCKeyNote")).to_contain_text("A key is saved")  # the key is never shown again
        assert KEY not in page.content()
        page.locator("#sSrc").select_option("local")  # back to the default (other tests share this server)
        with page.expect_response(
            lambda r: r.url.endswith("/api/admin/settings") and r.request.method == "POST"
        ) as done:
            page.locator("#sSave").click()
        assert done.value.status == 200
        settings(page)
        expect(page.locator("#sSrc")).to_have_value("local")
        page.locator("#sSrc").select_option("cloud")
        page.locator("#sCKeyClear").click()  # (shown with the cloud fields)
        expect(page.locator("#toast")).to_contain_text("Saved key removed")
    finally:
        srv.shutdown()


def test_going_back_to_this_computer_leaves_the_cloud_fields_out(admin):
    """What was typed in fields that are hidden again neither blocks the save nor is saved: nobody can see it."""
    page = admin
    settings(page)
    preset = page.locator("#sCBase").input_value()
    page.locator("#sSrc").select_option("cloud")
    page.locator("#sCBase").fill("https://api.example.com/v1")
    page.locator("#sCKey").fill(KEY)
    page.locator("#sSrc").select_option("local")
    page.locator("#sImg").fill("45")
    page.locator("#sSave").click()
    expect(page.locator("#toast")).to_have_text("Settings saved.")
    settings(page)
    expect(page.locator("#sImg")).to_have_value("45")
    expect(page.locator("#sCBase")).to_have_value(preset)
    expect(page.locator("#sCKeyNote")).to_have_text("No key saved.")


def switch(server, source, base="http://127.0.0.1:9/v1"):
    """Cloud reading on or off as an admin left it. Nothing listens on that address, and no card is scanned here."""
    with sqlite3.connect(os.path.join(server["data"], "cards.db")) as c:
        for k, v in (("read_source", source), ("cloud_base_url", base)):
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v))
    c.close()
    os.makedirs(os.path.join(server["data"], "cloud"), exist_ok=True)
    with open(os.path.join(server["data"], "cloud", "api-key"), "w") as f:
        f.write(KEY)


OPEN_PAGES = ("/privacy", "/static/ui/help.html", "/static/ui/help-admin.html")


def test_every_page_says_what_is_sent_and_to_whom(admin, new_page, server):
    out = new_page()  # the privacy note and the guides are read without signing in too
    for on in (False, True, False):
        switch(server, "cloud" if on else "local")
        for path in ("/ui",) + OPEN_PAGES:
            p = admin if path == "/ui" else out
            with p.expect_response(re.compile("/api/(ai/status|auth/policy)$")):
                p.goto(path)
                p.reload()
            foot = p.locator("body" if path == "/privacy" else "footer")
            if on:
                expect(foot).to_contain_text(
                    re.compile("its photo and the text read from it are sent .*to 127.0.0.1"), use_inner_text=True
                )
                expect(foot).not_to_contain_text("Data stays on this computer", use_inner_text=True)
            else:
                if path != "/privacy":
                    expect(foot).to_contain_text("Data stays on this computer · Privacy", use_inner_text=True)
                expect(p.locator("main").last).not_to_contain_text("loud reading is", use_inner_text=True)
        badge = admin.locator("#aiQueue")
        expect(badge).to_have_text("AI check: cloud" if on else "AI check paused")
        if on:
            expect(badge).to_have_attribute("title", re.compile("are sent to 127.0.0.1"))
        out.goto("/privacy")
        note = out.locator("main")
        denies = "does not send card photos or contact details to any cloud service"
        says = "its photo and the text read from it are sent over the internet to 127.0.0.1"
        expect(note).to_contain_text(says if on else denies, use_inner_text=True)
        expect(note).not_to_contain_text(denies if on else "sent over the internet", use_inner_text=True)
        asked = expect(note.locator("b", has_text="The cloud service has to be asked too"))
        asked.to_be_visible() if on else asked.to_be_hidden()


def test_a_page_that_gets_no_answer_does_not_promise_that_nothing_is_sent(new_page):
    page = new_page()
    page.route("**/api/auth/policy", lambda r: r.fulfill(status=409, body="{}"))
    page.goto("/privacy")
    expect(page.locator("main")).to_contain_text("Unless an admin has switched on cloud reading", use_inner_text=True)


def test_the_badge_says_that_the_service_is_limiting_requests(admin):
    queue = {"waiting": 3, "running": 0, "typical_seconds": 5, "eta_seconds": 75, "paused_seconds": 60}
    status = {"enabled": True, "available": True, "queue": queue, "cloud_service": "example.com"}
    admin.route("**/api/ai/status", lambda r: r.fulfill(json=status))
    admin.reload()
    badge = admin.locator("#aiQueue")
    expect(badge).to_have_text("AI check: cloud, waiting")
    expect(badge).to_have_attribute("title", re.compile("limiting requests: the next try is in about 60 s"))


def test_the_settings_page_says_that_the_saved_key_can_not_be_read(admin, server):
    switch(server, "cloud")
    with open(os.path.join(server["data"], "cloud", "api-key"), "wb") as f:
        f.write(b"\xff\xfe")
    settings(admin)
    expect(admin.locator("#sCKeyNote")).to_contain_text("can't be read on this computer. Enter it again")
    admin.locator("#sCKeyClear").click()
    expect(admin.locator("#sCKeyNote")).to_have_text("No key saved.")
    assert not os.path.exists(os.path.join(server["data"], "cloud", "api-key"))
    switch(server, "local")


def test_the_question_before_a_delete_names_the_service(admin, server):
    scan(admin, "card1_left.jpg", batch="delete")
    with sqlite3.connect(os.path.join(server["data"], "cards.db")) as c:
        cid = c.execute("SELECT MAX(id) FROM cards").fetchone()[0]
    c.close()

    def question():
        admin.goto(f"/ui#review/{cid}")
        admin.reload()
        expect(admin.get_by_role("heading", name=f"Review card #{cid}")).to_be_visible(timeout=20000)
        expect(admin.locator("#rForm")).not_to_have_class(re.compile("loading"))
        admin.locator("details:has(#bDelete) > summary").click()
        admin.locator("#bDelete").click()
        dialog = admin.get_by_role("dialog")
        expect(dialog).to_contain_text("For removal requests")
        text = dialog.inner_text()
        dialog.get_by_role("button", name="Cancel").click()
        return text

    assert "was sent to" not in question()
    with sqlite3.connect(os.path.join(server["data"], "cards.db")) as c:
        c.execute(
            "INSERT INTO card_history(card_id,ts,reviewer,action,detail) VALUES(?,?,?,?,?)",
            (cid, 1.0, "AI", "ai_checked", json.dumps({"changed": {}, "failed": True, "service": "<i>ai.example.com"})),
        )
    c.close()
    assert "This card was sent to <i>ai.example.com. Ask that service to delete" in question()  # also with cloud off
