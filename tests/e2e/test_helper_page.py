"""The AI helper on the Admin page (the server's answers are made up: the helper itself needs Windows or macOS and 3 GB), and
the cards the AI did not read. (After test_flows in the alphabet: that one tests the first set-up of the shared server.)"""

import json
from playwright.sync_api import expect
from test_flows import signed_in_admin
from test_v045 import _db, _scan_one

IDLE = {
    "phase": "idle",
    "file": "",
    "done": 0,
    "total": 0,
    "error": "",
    "note": "",
    "installed": False,
    "files": False,
    "running": False,
    "leftover": False,
    "port_taken": False,
    "update": False,
    "port": 8090,
    "supported": True,
    "size_gb": 3.0,
    "desktop": True,
    "warning": "",
}
BUTTONS = {"Dl": "Download", "Start": "Start", "Stop": "Stop", "Rm": "Remove"}


def test_admin_page_offers_the_right_buttons_and_warns_first(new_page, server):
    page = signed_in_admin(new_page)
    now = {}
    page.route("**/api/admin/ai-helper", lambda r: r.fulfill(status=200, body=json.dumps(IDLE | now)))

    def shows(text, *buttons, warning="", **state):
        now.clear()
        now.update({"warning": warning} | state)
        page.goto("/ui#admin")
        page.reload()
        page.locator("#adminTabs button", has_text="Settings").click()
        expect(page.locator("#aiHelperMsg")).to_contain_text(text)
        seen = [b for b in BUTTONS if page.locator("#aiHelper" + b).is_visible()]
        assert seen == list(buttons), (text, seen)
        w = page.locator("#aiHelperWarn")
        expect(w).to_have_text(warning) if warning else expect(w).to_be_hidden()

    small = "This computer has 8 GB of memory."
    shows("needs 5 GB of free disk space and works best with 16 GB of memory", "Dl", warning=small)
    expect(page.locator("#aiHelperDl")).to_have_text("Download AI helper (3 GB)")
    ready = {"installed": True, "files": True, "phase": "installed"}
    shows("installed but stopped", "Start", "Rm", warning=small, **ready)
    shows("installed and running", "Stop", "Rm", **ready | {"running": True, "warning": small})
    shows("left over from an earlier start", "Stop", "Rm", **ready | {"leftover": True})
    shows("Another program uses", "Start", "Rm", **ready | {"port_taken": True})
    shows("newer version", "Dl", "Start", "Rm", **ready | {"update": True})
    expect(page.locator("#aiHelperDl")).to_have_text("Update AI helper")
    shows(
        "Connection lost, continuing", phase="downloading", file="model", note="Connection lost, continuing", files=True
    )
    shows("Download failed: gone", "Dl", "Rm", phase="error", error="gone", files=True)  # Remove: was missing here


def test_cards_the_ai_did_not_read_say_so(new_page, server):
    page = signed_in_admin(new_page)
    cid = _scan_one(page, server, "s2_00_left_light.jpg", "E2E unread")
    ai = {"enabled": True, "available": True, "queue": {}}
    page.route("**/api/ai/status", lambda r: r.fulfill(status=200, body=json.dumps(ai)))
    pill = page.locator(f'#qBody tr[data-id="{cid}"] .pill.ai')

    def card(status, **detail):
        c = _db(server)
        c.execute("UPDATE card_meta SET ai_status=?, ai_detail=? WHERE card_id=?", (status, json.dumps(detail), cid))
        c.commit()
        c.close()
        page.goto("/ui#queue?s=pending&batch=all")
        page.reload()
        expect(page.locator(f'#qBody tr[data-id="{cid}"]')).to_be_visible()

    ai["queue"] = {"waiting": 100, "running": 0, "eta_seconds": None}
    card("queued")
    expect(page.locator("#aiQueue")).to_have_attribute(
        "title", "100 AI checks left. Estimating time. You can review the cards now."
    )
    page.goto(f"/ui#review/{cid}")
    expect(page.locator("#rAI")).to_contain_text("AI check queued. Estimating time.")
    expect(page.locator("#rAI .progress")).to_have_count(0)
    ai["queue"]["wait_limit_seconds"] = 14400
    page.reload()
    expect(page.locator("#aiQueue")).to_have_attribute(
        "title",
        "100 AI checks left. Automatic checks may be skipped after 4 hours in line. You can review the cards now.",
    )
    ai["queue"] = {}
    for status, detail, text in (
        ("failed", {"error": "The AI check hit a problem."}, "AI check failed: it didn't finish"),
        ("busy", {"error": "The AI was too busy to answer."}, "AI check failed: The AI was too busy"),
        ("skipped", {"note": "AI check skipped by an admin (busy event)"}, "AI check skipped: by an admin"),
        ("unavailable", {}, "Not read by the AI: it was off when this card was scanned"),
        ("checked", {"not_applied": "bad_answer"}, "the AI gave no usable answer"),
    ):
        card(status, **detail)
        last = {"unavailable": "Not read by the AI", "skipped": "AI check skipped"}
        expect(pill).to_have_text(last.get(status, "AI check failed"))
        page.goto(f"/ui#review/{cid}")
        expect(page.locator("#rAI")).to_contain_text(text)
    card("checked")
    expect(pill).to_have_text("AI-checked")
    # a scanner without the AI: the mark would be on every card and say nothing
    ai["available"] = False
    card("unavailable")
    expect(page.locator("#aiQueue")).to_have_text("AI check paused")
    expect(pill).to_be_hidden()
    card("failed", error="The AI check hit a problem.")
    expect(pill).to_be_visible()
    # an approved card has nothing left to check
    c = _db(server)
    c.execute("UPDATE card_meta SET ai_status='unavailable', ai_detail='{}' WHERE card_id=?", (cid,))
    c.execute("UPDATE cards SET status='approved' WHERE id=?", (cid,))
    c.commit()
    c.close()
    page.goto(f"/ui#review/{cid}")
    page.reload()
    expect(page.locator("#rForm.loading")).to_have_count(0)
    expect(page.locator("#rAI")).to_have_attribute("hidden", "")  # not only under the closed "More"


def test_waiting_for_a_check_does_not_finish_when_it_starts(new_page, server):
    from test_v045 import _open, _set
    from test_while_working import _cards, _person

    page = signed_in_admin(new_page)
    (cid,) = _cards(page, server, "wait-ai", _person("Gina", "Maple", 72), show=False)
    _set(server, cid, ai="queued")
    _open(page, cid)
    page.locator("#bApprove").click()
    expect(page.locator("#dlg")).to_contain_text("up to 15 minutes")
    page.get_by_role("button", name="Wait for the AI").click()
    expect(page.locator("#aiWait")).to_contain_text("Waiting")
    _set(server, cid, ai="checking")
    expect(page.locator("#rAI")).to_contain_text("AI check running", timeout=12000)
    expect(page.locator("#aiWait")).to_contain_text("Waiting")
    _set(server, cid, ai="skipped")
    expect(page.locator("#toast")).to_contain_text("AI check was skipped", timeout=12000)
    expect(page.locator("#aiWait")).to_have_count(0)
    assert page.request.get(f"/api/cards/{cid}").json()["status"] == "pending"
