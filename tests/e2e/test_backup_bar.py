"""Audit 2026-12: an admin sees a backup problem on every page, not only in Admin > Settings; a reviewer never does. The
failure is the one the scanner wrote down before it was restarted. Made-up data only."""

import json, os, re, time
import pytest
from playwright.sync_api import expect
from conftest import ADMIN, serve


@pytest.fixture(scope="module")
def server():
    with serve(GAC_BACKUP="1") as s:  # its first backup would be made after 10 minutes
        failed = {"last_error": "the backup folder E:\\<b>gac</b> can't be used", "last_error_at": time.time()}
        with open(os.path.join(s["data"], "backup-status.json"), "w") as fh:
            json.dump(failed, fh)
        yield s


def sign_in(page, username, password):
    page.goto("/login")
    page.get_by_label("Username").fill(username)
    page.get_by_label(re.compile(r"^Password")).fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page.locator("#whoText")).not_to_be_empty()


def test_a_failed_backup_is_shown_to_admins_on_every_page(new_page, server):
    page = new_page()
    page.goto("/setup")
    page.get_by_label("Your full name").fill(ADMIN["display"])
    page.get_by_label("Initials").fill(ADMIN["initials"])
    page.get_by_label("Username").fill(ADMIN["username"])
    page.get_by_label(re.compile(r"^Password")).fill(ADMIN["password"])
    page.get_by_label("Repeat password").fill(ADMIN["password"])
    page.get_by_role("button", name="Create admin and sign in").click()
    expect(page.get_by_role("heading", name="Scan business cards")).to_be_visible()
    bar = page.locator("#backupBar")
    for view in ("upload", "queue", "export", "admin"):
        page.goto("/ui#" + view)
        expect(bar).to_be_visible()
    expect(bar).to_contain_text("The last backup failed")
    expect(bar).to_contain_text("E:\\<b>gac</b>")  # shown as text
    page.get_by_role("button", name="Settings").click()
    expect(page.locator("#sBackupWarn")).to_contain_text("The last backup failed")

    bar.get_by_role("button", name="Dismiss").click()
    expect(bar).to_be_hidden()
    with page.expect_response("**/api/admin/backup-status"):
        page.reload()
    expect(bar).to_be_hidden()  # until tomorrow
    page.evaluate("localStorage.setItem('gacBackupDismiss', 'failed 2026-01-01')")
    page.reload()
    expect(bar).to_be_visible()

    r = page.evaluate(
        """async () => (await fetch('/api/admin/users', {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-CSRF-Token': document.cookie.match(/gac_csrf=([^;]+)/)[1]}, body: JSON.stringify(
        {username: 'rae', display: 'Rae Reviewer', password: 'e2e-rev-pass-1', role: 'reviewer'})})).status"""
    )
    assert r == 200
    rev = new_page()
    asked = []
    rev.on("request", lambda q: "backup-status" in q.url and asked.append(q.url))
    sign_in(rev, "rae", "e2e-rev-pass-1")
    rev.goto("/ui#queue")
    rev.wait_for_load_state("networkidle")
    expect(rev.locator("#backupBar")).to_be_hidden()
    assert not asked
