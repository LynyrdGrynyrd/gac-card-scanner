"""Small follow-ups of the 2026-12 reviews, checked in the browser. Made-up data only."""

import os, re, time
from conftest import _chromium_fallback
from playwright.sync_api import expect
from test_flows import signed_in_admin

FAILED = "Couldn't check this now. Reload the page to try again."


def test_admin_settings_say_when_a_check_fails(new_page):
    """A failed AI status request was an uncaught error and left the line empty; the template line stayed 'Checking…'.
    new_page also fails the test on an uncaught error."""
    page = signed_in_admin(new_page)
    for path in ("ai/status", "admin/mctrade-template", "admin/mctrade-contacts"):
        page.route(f"**/api/{path}", lambda r: r.fulfill(status=409, json={"error": "made to fail"}))
    page.goto("/ui#admin")
    page.locator("#adminTabs button[data-t=settings]").click()
    for el in ("#sAIStatus", "#sTpl", "#sCrm"):
        expect(page.locator(el)).to_have_text(FAILED)


def test_admin_settings_ask_for_the_template_once(new_page):
    page = signed_in_admin(new_page)
    asked = []
    page.on("request", lambda r: r.url.endswith("/api/admin/mctrade-template") and asked.append(r.method))
    page.goto("/ui#admin")
    with page.expect_response("**/api/ai/status"):  # the last request of the settings page
        page.locator("#adminTabs button[data-t=settings]").click()
    expect(page.locator("#sTpl")).to_contain_text("Default columns")
    expect(page.locator("#sTplRevert")).to_be_hidden()
    page.wait_for_load_state("networkidle")
    assert asked == ["GET"], asked


def test_privacy_page_without_an_answer_keeps_the_default(new_page):
    page = signed_in_admin(new_page)
    page.route("**/api/auth/policy", lambda r: r.fulfill(status=200, body="not json"))
    with page.expect_response("**/api/auth/policy"):
        page.goto("/privacy")
    expect(page.locator("#d")).to_have_text("30")


def test_undo_button_gives_the_time_that_is_set(new_page):
    """'Works for 1 hours' at 45 minutes, 'for 0 hours' at 15."""
    page = signed_in_admin(new_page)
    act = {"id": 1, "ts": time.time(), "label": "Edit #1", "short": "Edit #1", "batch_label": "B", "batch_short": "B"}
    page.route("**/api/undo*", lambda r: r.fulfill(json=act))
    page.goto("/ui#queue")
    for minutes, words in ((120, "2 hours"), (45, "45 minutes")):
        act["window_min"] = minutes
        page.reload()
        expect(page.locator("#undoBtn")).to_have_attribute("title", re.compile(f"Works for {words}, in this batch"))


def test_an_installed_browser_is_found_in_old_and_new_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert _chromium_fallback() is None
    for rel in (  # each one is preferred to those before it: newer build, then the headless shell
        "chromium-1100/chrome-linux/chrome",
        "chromium-1243/chrome-linux64/chrome",
        "chromium_headless_shell-1100/chrome-linux/headless_shell",
        "chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell",
    ):
        exe = tmp_path / rel
        exe.parent.mkdir(parents=True)
        exe.touch()
        assert _chromium_fallback() == os.path.join(str(tmp_path), *rel.split("/"))
