"""The first sign-in with the password an admin gave: nothing works before the person chose one, and everything after.
Made-up people only."""

import os, re
from playwright.sync_api import expect
from test_flows import own_password, signed_in_admin
from test_v045 import SYN, _db
from test_v046 import _reviewer, _shot


def _login(page, user, pw):
    page.goto("/login")
    page.get_by_label("Username").fill(user)
    page.get_by_label(re.compile(r"^Password")).fill(pw)
    page.get_by_role("button", name="Sign in").click()


def _reset(server, page, user, pw):
    uid = _db(server).execute("SELECT id FROM users WHERE username=?", (user,)).fetchone()[0]
    page.goto("/ui#admin")
    post = """async ([u, pw]) => (await fetch(u, {method: "POST", body: JSON.stringify({password: pw}), headers: {
        "Content-Type": "application/json", "X-CSRF-Token": document.cookie.match(/gac_csrf=([^;]*)/)[1]}})).status"""
    assert page.evaluate(post, [f"/api/admin/users/{uid}", pw]) == 200


def test_the_box_for_a_new_password_can_not_be_put_off(new_page, server):
    adm = signed_in_admin(new_page)
    _reviewer(adm, new_page, user="tess27")
    _reset(server, adm, "tess27", "given-again-27")
    page = new_page()
    _login(page, "tess27", "given-again-27")
    dlg = page.locator("#dlg[open]")
    expect(dlg.get_by_role("heading", name="Change password")).to_be_visible()
    assert dlg.get_by_role("button").all_inner_texts() == ["Change password", "Sign out"]
    _shot(page, "temporary_password")
    # closed with Esc, it is back with the next thing the page asks the server
    page.keyboard.press("Escape")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Export").click()
    expect(dlg.get_by_role("heading", name="Change password")).to_be_visible(timeout=20000)
    assert page.request.get("/api/cards").status == 403
    # the same password is no new one
    dlg.get_by_label("Current password").fill("given-again-27")
    dlg.get_by_label("New password").fill("given-again-27")
    dlg.get_by_role("button", name="Change password").click()
    expect(page.locator("#dlgErr")).to_contain_text("not the temporary one")
    dlg.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(re.compile(r"/login\?out="))
    _login(page, "tess27", "given-again-27")
    own_password(page, "given-again-27", "tess-own-pass-27")
    page.goto("/ui#queue")
    expect(page.locator("#v-queue")).to_be_visible()
    assert page.request.get("/api/cards").ok


def test_photos_wait_until_the_new_password_is_set(new_page, server):
    """An admin resets the password while photos wait in the page: they are sent under the new one, not refused."""
    adm = signed_in_admin(new_page)
    page = _reviewer(adm, new_page, user="tom27")
    page.goto("/ui#upload")
    _reset(server, adm, "tom27", "given-again-28")
    page.locator("#fPhotos").set_input_files(os.path.join(SYN, "s2_28_left_cream.jpg"))
    expect(page.locator("#authPause")).to_be_visible()
    tab = page.context.new_page()
    _login(tab, "tom27", "given-again-28")
    expect(tab.locator("#dlg[open]").get_by_role("heading", name="Change password")).to_be_visible()
    page.wait_for_timeout(4000)  # longer than the page needs to look for the sign-in
    expect(page.locator("#authPause")).to_be_visible()
    own_password(tab, "given-again-28", "tom-own-pass-28")
    tab.close()
    expect(page.locator("#authPause")).to_be_hidden(timeout=15000)
    expect(page.locator("#batchSummary")).to_contain_text("1 of 1 finished", timeout=120000)
