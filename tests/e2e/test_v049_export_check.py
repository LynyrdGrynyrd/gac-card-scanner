"""2026-12: when the check before an export fails, nothing is saved and the page says so (it used to open an empty "Ready to
save" sheet that still exported). Made-up cards only."""

from playwright.sync_api import expect
from test_flows import signed_in_admin
from test_v045 import CLEAN, _db, _scan_one, _set


def test_failed_check_before_export_saves_nothing(new_page, server):
    page = signed_in_admin(new_page)
    a = _scan_one(page, server, "s2_08_center_light.jpg", "E2E failed check")
    f = dict(CLEAN, first_name="Clara", last_name="Check", company="Check Co", website="check-co.com")
    _set(server, a, fields=dict(f, emails=["clara@check-co.com"]), status="approved")
    page.goto("/ui#export")
    expect(page.locator("#exGo")).to_be_enabled(timeout=15000)
    page.route("**/api/export/summary*", lambda r: r.fulfill(status=409, json={"error": "made-up failure"}))
    page.locator("#exGo").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg.get_by_role("heading")).to_have_text("The check before export failed")
    expect(dlg).to_contain_text("Nothing was saved.")
    expect(dlg).to_contain_text("made-up failure")
    dlg.get_by_role("button", name="Cancel").click()
    expect(page.locator("#dlg[open]")).to_have_count(0)
    page.unroute("**/api/export/summary*")
    page.locator("#exGo").click()  # and it works again
    expect(page.locator("#dlg[open]").get_by_role("heading")).to_have_text("Ready to save")
    page.locator("#dlg[open]").get_by_role("button", name="Cancel").click()
    c = _db(server)
    assert not c.execute("SELECT exported FROM card_meta WHERE card_id=?", (a,)).fetchone()[0]
    c.close()
    _set(server, a, status="rejected")  # not left over for a test that counts what is ready
