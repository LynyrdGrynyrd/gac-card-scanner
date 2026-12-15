"""Knots untangled in 2026-12 (docs/knots.md), checked in the browser. Made-up data only."""

from playwright.sync_api import expect
from test_flows import signed_in_admin
from test_v045 import _open, _scan_one


def test_expired_sign_in_pauses_waiting_uploads(new_page):
    """Knot 7: core/api.js no longer imports the Scan page; the Scan page registers the pause. A 401 while a photo waits
    must still pause the uploads (and keep the photo) instead of leaving for /login."""
    page = signed_in_admin(new_page)
    page.goto("/ui#upload")
    expect(page.get_by_role("heading", name="Scan business cards")).to_be_visible()
    # a photo waits first, so any request that meets the expired session pauses (backoff keeps the watchdog from sending it)
    page.evaluate("""async () => { const {S} = await import("/static/ui/core/state.js");
        S.B = {id: "knot7", label: "Knot 7", rows: [{k: "k7", file: "card.jpg", state: "wait", msg: "", backoff: 1, blob: new Blob(["x"], {type: "image/jpeg"})}]}; }""")
    page.context.clear_cookies()  # the session has expired
    msg = page.evaluate("""async () => { const {fetchOk} = await import("/static/ui/core/api.js");
        try { await fetchOk("/api/me"); return "no error"; } catch (e) { return e.message; } }""")
    assert msg.startswith("Your sign-in expired"), msg
    expect(page.locator("#authPause")).to_be_visible()
    assert "/ui" in page.url


def test_review_draft_keeps_what_was_typed(new_page, server):
    """Knot 7: core/store.js no longer imports the Review page; the Review page registers how its fields are read. A
    draft must still hold what was typed."""
    page = signed_in_admin(new_page)
    cid = _scan_one(
        page, server, "s2_30_right_light.jpg", "E2E knot7 draft"
    )  # a photo no other test scans: the same photo is a look-alike
    _open(page, cid)
    page.locator("#title").fill("Knot Seven")
    vals = page.evaluate(
        """async id => { const {keepDraft} = await import("/static/ui/core/store.js"); keepDraft();
        const k = Object.keys(localStorage).find(k => k.startsWith("gac-draft-") && k.endsWith("-" + id));
        return k && JSON.parse(localStorage.getItem(k)).vals; }""",
        cid,
    )
    assert vals and vals.get("title") == "Knot Seven", vals
