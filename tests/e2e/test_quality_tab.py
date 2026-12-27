"""Review a fictional archived event and calculate a rate locally."""

import json
import time
from playwright.sync_api import expect
from test_flows import ADMIN, signed_in_admin
from test_open_checks import _add
from test_v045 import _db


def test_review_totals_and_staff_time_for_an_archived_batch(server, new_page):
    page = signed_in_admin(new_page)
    batch = "quality-walkthrough"
    (cid,) = _add(server, ADMIN["username"], batch, 1, "Quality", c0={"archived": 1})
    db = _db(server)
    try:
        with db:
            db.execute("UPDATE cards SET status='approved' WHERE id=?", (cid,))
            db.execute(
                "INSERT INTO card_history(card_id,ts,reviewer,action,to_status,detail) VALUES(?,?,?,'decision','approved',?)",
                (cid, time.time(), ADMIN["initials"], json.dumps({"review_ms": 6500})),
            )
    finally:
        db.close()
    page.goto("/ui#admin")
    page.get_by_role("button", name="Quality", exact=True).click()
    page.locator("#qualityScope").select_option("1")
    page.locator("#qualityBatch").select_option(batch)
    expect(page.locator("#qualityTotals dd")).to_have_text(["1", "0", "1", "0"])
    expect(page.locator("#qualityReport dd")).to_have_text(["6.5 s", "6.5 s"])
    page.locator("#qualityRate summary").click()
    page.locator("#qualityContacts").fill("18")
    page.locator("#qualityMinutes").fill("0")
    expect(page.locator("#qualityResult")).to_contain_text("above zero")
    page.locator("#qualityMinutes").fill("45")
    expect(page.locator("#qualityResult")).to_have_text("24.0 verified contacts per staff-hour")
    page.locator("#qualityScope").select_option("0")
    expect(page.locator("#qualityMinutes")).to_be_empty()
    expect(page.locator("#qualityResult")).to_be_empty()


def test_slow_previous_batch_cannot_replace_new_selection(new_page):
    page = signed_in_admin(new_page)
    page.goto("/ui#admin")
    page.route(
        "**/api/admin/quality/batches?archived=0",
        lambda route: route.fulfill(json=[{"batch": "latest", "batch_label": "New batch"}]),
    )
    delayed = []
    page.route("**/api/admin/quality?batch=latest&*", lambda route: delayed.append(route))
    page.route("**/api/admin/quality/batches?archived=1", lambda route: route.fulfill(json=[]))
    page.route(
        "**/api/admin/quality?batch=&archived=1",
        lambda route: route.fulfill(json={"pending": 3, "approved": 0, "rejected": 0}),
    )
    page.get_by_role("button", name="Quality", exact=True).click()
    with page.expect_request("**/api/admin/quality?batch=latest&*"):
        page.locator("#qualityBatch").select_option("latest")
    with page.expect_response("**/api/admin/quality?batch=&archived=1"):
        page.locator("#qualityScope").select_option("1")
    expect(page.locator("#qualityBatch option")).to_have_text(["All archived batches"])
    expect(page.locator("#qualityTotals dd")).to_have_text(["3", "3", "0", "0"])
    with page.expect_response("**/api/admin/quality?batch=latest&*") as old:
        delayed.pop().fulfill(json={"pending": 791, "approved": 0, "rejected": 0})
    old.value.finished()
    expect(page.locator("#qualityTotals dd")).to_have_text(["3", "3", "0", "0"])


def test_batch_picker_retries_after_failure_and_distinguishes_duplicate_labels(new_page):
    page = signed_in_admin(new_page)
    page.goto("/ui#admin")
    batches = [
        {"batch": "one", "batch_label": "Spring"},
        {"batch": "two", "batch_label": "Spring"},
        {"batch": "__none__", "batch_label": None},
    ]
    url = "**/api/admin/quality/batches?archived=0"
    page.route(url, lambda route: route.fulfill(json=batches))
    page.route(url, lambda route: route.fulfill(status=408), times=1)
    page.get_by_role("button", name="Quality", exact=True).click()
    expect(page.locator("#qualityStatus")).to_contain_text("Refresh")
    expect(page.locator("#qualityBatch")).to_be_disabled()
    page.locator("#qualityRefresh").click()
    expect(page.locator("#qualityBatch")).to_be_enabled()
    expect(page.locator("#qualityBatch option")).to_have_text(
        ["All active batches", "Spring · one", "Spring · two", "Earlier cards (no batch)"]
    )
