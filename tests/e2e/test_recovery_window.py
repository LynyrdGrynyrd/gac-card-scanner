"""2026-12: the desktop app's window "Backups and passwords" (packaging/recovery.html; its functions are tested in
tests/unit/test_recovery.py), and the line about a new version in Admin > Settings. Made-up data only."""

import importlib.util, os
import pytest
from playwright.sync_api import expect
from conftest import ROOT
from test_flows import signed_in_admin

BACKUPS = [
    {"path": "/b/new.tgz", "when": "2026-12-20 02:30", "cards": 312, "size": 48_000_000},
    {"path": "/b/bad.tgz", "when": "2026-12-19 02:30", "cards": None, "size": 900},
]
# pywebview gives the page its functions a moment after it has loaded; each answers with a promise
BRIDGE = """names => setTimeout(() => { window.pywebview = {api: Object.fromEntries(
    names.map(n => [n, (...a) => window.fromPage(n, a)]))} }, 200)"""


@pytest.fixture
def window(new_page):
    """open(note, answers) -> the page; what it asked for is in page.calls."""
    spec = importlib.util.spec_from_file_location("launcher", os.path.join(ROOT, "packaging", "launcher.py"))
    L = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(L)

    def open_(title="Backups and passwords", note="", **answers):
        page = new_page()
        page.calls = []

        def answer(name, args):
            page.calls.append([name, *args])
            if isinstance(answers[name], Exception):
                raise answers[name]
            return answers[name]

        page.expose_function("fromPage", answer)
        page.set_content(L.Recovery("/data").page(title, note))
        expect(page.locator("#tools")).to_be_hidden()  # as in the browser, when there is no native window
        page.evaluate(BRIDGE, list(L.Recovery.FOR_WINDOW))
        expect(page.locator("#tools")).to_be_visible()
        return page

    return open_


def overview(**kw):
    ada = {"username": "ada", "display": "Ada <b>Admin</b>"}
    return {"folder": "C:\\Cards Backups", "backups": BACKUPS, "error": "", "admins": [ada], "admins_error": ""} | kw


def test_a_backup_is_chosen_confirmed_and_the_scanner_closes(window):
    page = window(overview=overview(), restore={"ok": True})
    expect(page.locator("#folder")).to_have_text("C:\\Cards Backups")
    assert page.locator("#bRows tr").all_inner_texts() == [
        "2026-12-20 02:30\t312\t48 MB\tPut back…",
        "2026-12-19 02:30\t\tunder 1 MB\tCan't be read",
    ]
    page.get_by_role("button", name="Put back the backup of 2026-12-20 02:30").click()
    dlg = page.get_by_role("dialog")
    expect(dlg).to_contain_text("312 cards")
    expect(dlg).to_contain_text("kept as a safety copy")
    expect(dlg).to_contain_text("The scanner closes now. Open it again")
    dlg.get_by_role("button", name="Cancel").click()
    expect(dlg).to_be_hidden()
    assert page.calls == [["overview"]]
    page.get_by_role("button", name="Put back the backup of 2026-12-20 02:30").click()
    dlg.get_by_role("button", name="Put it back and close the scanner").click()
    expect(dlg.get_by_role("heading")).to_have_text("The scanner closes now")
    assert page.calls[1:] == [["restore", "/b/new.tgz"]]
    page.keyboard.press("Escape")
    expect(dlg).to_be_visible()


def test_a_backup_that_can_not_be_used(window):
    other = {"path": "D:\\x.tgz", "when": "2026-11-01 09:00", "cards": 1, "size": 5}
    page = window(
        "The scanner could not start",
        "file is not a <i>database</i>",
        overview=overview(admins=[]),
        choose_file=other,
        restore={"error": "This backup is damaged."},
    )
    expect(page.locator("#note")).to_have_text("file is not a <i>database</i>")
    expect(page.locator("#passwords")).to_be_hidden()  # the accounts are in the database that can't be opened
    page.get_by_role("button", name="Choose another file…").click()
    dlg = page.get_by_role("dialog")
    expect(dlg).to_contain_text("the 1 card of that moment")
    dlg.get_by_role("button", name="Put it back and close the scanner").click()
    expect(dlg).to_contain_text("This backup is damaged.")
    dlg.get_by_role("button", name="Close").click()
    expect(dlg).to_be_hidden()
    assert [c[0] for c in page.calls] == ["overview", "choose_file", "restore"]


def test_something_that_can_not_be_read_does_not_leave_the_window_empty(window):
    page = window(overview=overview(admins=[], admins_error="The accounts can't be read (<i>x</i>)."))
    expect(page.locator("#aErr")).to_have_text("The accounts can't be read (<i>x</i>).")
    expect(page.locator("#aErr")).to_be_visible()  # to_have_text also matches a hidden one
    expect(page.locator("#bRows tr")).to_have_count(2)
    page = window(overview=RuntimeError("no luck"), choose_file=BACKUPS[0])
    expect(page.locator("#bErr")).to_contain_text("The backups can't be shown")
    expect(page.locator("#bErr")).to_contain_text("no luck")
    page.get_by_role("button", name="Choose another file…").click()  # still a way out
    expect(page.get_by_role("dialog")).to_contain_text("312 cards")


def test_an_admin_password_is_reset(window):
    page = window(overview=overview(backups=[]), reset_password={"password": "abcd-efgh-2345"})
    expect(page.locator("#bErr")).to_have_text("There are no backups in the backup folder.")
    expect(page.locator("#aRows")).to_contain_text("Ada <b>Admin</b>")  # a name is shown as text
    page.get_by_role("button", name="Reset the password of Ada").click()
    dlg = page.get_by_role("dialog")
    expect(dlg).to_contain_text("everyone signed in with it is signed out")
    assert page.calls == [["overview"]]
    dlg.get_by_role("button", name="Reset password").click()
    expect(page.locator("#pw")).to_have_text("abcd-efgh-2345")
    expect(dlg).to_contain_text("Sign in as ada with:")
    assert page.calls[1:] == [["reset_password", "ada"]]


def test_settings_name_a_new_version(new_page):
    """The scanner asked for new versions at every start and told nobody."""
    page = signed_in_admin(new_page)
    u = {"enabled": True, "current": "0.4.15", "checked": True, "update_available": False, "show_banner": False}
    page.route("**/api/update", lambda r: r.fulfill(json=u))
    line = page.locator("#sVersion")

    def look(**kw):
        u.update(kw)
        page.goto("/ui#admin")
        page.reload()
        page.locator("#adminTabs button[data-t=settings]").click()
        return line

    expect(look()).to_have_text("Version 0.4.15. This is the newest version.")
    expect(look(checked=False)).to_contain_text("Not checked yet")
    expect(look(enabled=False)).to_contain_text("The check for new versions is off.")
    url = "https://github.com/LynyrdGrynyrd/gac-card-scanner/releases/tag/v9.9.9"
    expect(look(enabled=True, checked=True, update_available=True, latest="v9.9.9<i>", url=url)).to_contain_text(
        "Version 9.9.9<i> is available."
    )
    expect(line.get_by_role("link")).to_have_attribute("href", url)
    expect(page.locator("#updBanner")).to_be_hidden()  # no pop-up


def test_the_sign_in_page_leads_to_the_way_out(new_page):
    signed_in_admin(new_page)
    page = new_page()
    page.goto("/login")
    page.get_by_role("link", name="No admin can sign in?").click()
    expect(page.locator("#locked-out")).to_be_in_viewport()
    expect(page.locator("#locked-out")).to_contain_text("File → Backups and passwords")
