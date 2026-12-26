"""Things people do that no browser test did (2026-12): choose which value a merge keeps and take the merge back, reject
several cards at once, and connect a phone with the button on the Scan page. Made-up cards only."""

import os, re
from conftest import ADMIN, _free_port, serve
from playwright.sync_api import expect
from test_flows import CARDS, card_json, signed_in_admin
from test_lookalikes import _row
from test_v045 import _open
from test_while_working import _cards, _person, _status


def test_a_merge_keeps_the_value_that_was_chosen_and_undo_takes_it_back(new_page, server):
    page = signed_in_admin(new_page)
    f = _person("Nora", "Ostrom", 71)
    kept = f | {"title": "Buyer", "department": ""}
    copy = f | {"title": "Head of Purchasing", "department": "Purchasing"}
    a, b = _cards(page, server, "E2E merge pick", kept, copy, show=False)
    for i in (a, b):
        _row(server, i, sha256="e2e-merge-pick")  # scanned twice
    _open(page, b)
    page.locator("#dSame").click()
    dlg = page.locator("#dlg[open]")
    pick = page.locator('select.mkeep[data-f="title"]')
    other = {"src": "Buyer", "tgt": "Head of Purchasing"}  # the one that goes to the note
    for choice in ("tgt", "src"):
        pick.select_option(choice)
        expect(dlg.locator("tr", has=pick).locator(".mnote")).to_contain_text(other[choice])
    expect(dlg.locator("tr", has_text="Department")).to_contain_text(f"added to #{a}")
    dlg.get_by_role("button", name="Merge", exact=True).click()
    _status(page, b, "rejected")
    now = card_json(page, a)["card"]
    assert (now["fields"]["title"], now["fields"]["department"]) == ("Head of Purchasing", "Purchasing")
    assert "Buyer" in now["note"] and now["status"] == "pending"
    expect(page.locator("#undoBtn")).to_be_visible()
    page.locator("#undoBtn").click()
    _status(page, b, "pending")
    now = card_json(page, a)["card"]
    assert now["fields"]["title"] == "Buyer" and not now["fields"]["department"] and not now["note"]


def test_reject_selected_rejects_those_cards_and_no_other(new_page, server):
    page = signed_in_admin(new_page)
    people = [_person("Otis", "Pruitt", 72), _person("Petra", "Quist", 73), _person("Quincy", "Rourke", 74)]
    a, b, c = _cards(page, server, "E2E bulk reject", *people, show=False)
    page.goto("/ui#queue")
    page.reload()
    rows = page.locator("#qBody tr")
    expect(rows).to_have_count(3)
    for i in (a, c):
        page.locator(f'#qBody tr[data-id="{i}"] input[type="checkbox"]').check()
    dlg = page.locator("#dlg[open]")
    page.locator("#bulkReject").click()
    dlg.get_by_role("button", name="Cancel").click()
    expect(dlg).to_have_count(0)
    assert {card_json(page, i)["status"] for i in (a, b, c)} == {"pending"}
    page.locator("#bulkReject").click()
    dlg.get_by_role("button", name=re.compile("^Reject 2")).click()
    _status(page, a, "rejected")
    _status(page, c, "rejected")
    expect(rows).to_have_count(1)
    expect(page.locator(f'#qBody tr[data-id="{b}"]')).to_be_visible()
    assert card_json(page, b)["status"] == "pending"


def test_a_photo_from_a_phone_that_the_scan_page_connected(browser):
    with serve(PHONE_HOST="127.0.0.1", PHONE_PORT=str(_free_port())) as s:
        errors, desk = [], browser.new_context(base_url=s["base"])
        phone = browser.new_context(viewport={"width": 390, "height": 800})
        for ctx in (desk, phone):
            ctx.set_default_timeout(20000)
            ctx.on("weberror", lambda e: errors.append(str(e.error)))
        r = desk.request.post(s["base"] + "/api/auth/setup", data=ADMIN, headers={"Origin": s["base"]})
        assert r.ok, r.text()
        page = desk.new_page()
        page.goto("/ui#upload")
        page.locator("#upMore > summary").click()
        page.get_by_label("Batch name").fill("Harbour Fair")
        with page.expect_response("**/api/phone/start") as started:
            page.get_by_role("button", name="Scan with phone").click()
        panel = page.locator("#phonePanel")
        expect(panel).to_be_visible()
        expect(page.locator("#phoneQr")).to_have_attribute("src", re.compile("^data:image/"))

        p = phone.new_page()
        p.goto(started.value.json()["url"])  # what the phone's camera reads from the code
        expect(p.locator("#who")).to_contain_text("Connected to")
        p.set_input_files("#fFront", os.path.join(CARDS, "card1_left.jpg"))
        p.get_by_role("button", name="Send card").click()
        expect(p.locator("#list li")).to_contain_text("in review queue", timeout=60000)
        expect(page.locator("#phoneCount")).to_have_text("1", timeout=15000)  # the page asks every 5 seconds
        (card,) = page.request.get("/api/cards").json()
        d = card_json(page, card["id"])
        assert d["card"]["fields"]["last_name"] == "Delgado" and d["batch_label"].startswith("Harbour Fair"), d

        panel.get_by_role("button", name="Stop").click()
        expect(panel).to_be_hidden()
        expect(page.locator("#toast")).to_contain_text("Phone scanning stopped")
        phone.close()
        desk.close()
        assert not errors, errors
