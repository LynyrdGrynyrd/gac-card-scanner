"""'Try again' on a photo that couldn't be read: the server still has it, so it works after a reload, without the photo."""

import json, os, shutil
from conftest import ADMIN, _free_port, serve
from playwright.sync_api import expect
from test_flows import CARDS, signed_in_admin


def test_failed_photo_is_read_again_from_the_servers_copy(new_page, server):
    page = signed_in_admin(new_page)
    page.goto("/ui#upload")
    uid = page.request.get("/api/me").json()["id"]
    jid = "e2e0000000a1"
    box = os.path.join(server["data"], "inbox")
    args = dict(engine="auto", ext=".jpg", batch="e2e-again", label="E2E again", fname="lost.jpg", sha="e2e-again")
    args |= dict(who="EA", uid=uid, skip_ai=True)
    shutil.copy(os.path.join(CARDS, "card1_left.jpg"), os.path.join(box, jid + ".bin"))
    with open(os.path.join(box, jid + ".failed"), "w") as fh:
        json.dump(args, fh)
    with open(os.path.join(server["data"], "jobs_done", jid + ".json"), "w") as fh:
        json.dump(
            {"id": jid, "state": "error", "file": "lost.jpg", "batch": "e2e-again", "error": "Couldn't read it."}, fh
        )
    # the page of a person who sent the photo before the reload: this tab no longer has the photo itself
    row = {"key": "k1", "file": "lost.jpg", "state": "reading", "job": jid}
    batch = {"id": "e2e-again", "label": "E2E again", "rows": [row]}
    page.evaluate("b => { sessionStorage.batch = JSON.stringify(b) }", batch)
    page.reload()
    li = page.locator("#batchList li")
    expect(li).to_contain_text("Failed")
    expect(li).to_contain_text("Couldn't read it.")
    li.get_by_role("button", name="Try again").click()
    expect(li).to_contain_text("Delgado", timeout=120000)  # read by the real OCR
    expect(li.get_by_role("button")).to_have_count(0)
    assert not [n for n in os.listdir(box) if n.startswith(jid)]


def test_failed_photo_can_be_tried_again_on_the_phone(browser):
    """The phone page doesn't keep a photo after sending it, so the button is the only way back to it."""
    with serve(PHONE_HOST="127.0.0.1", PHONE_PORT=str(_free_port()), OCR_TIMEOUT="0.01") as s:  # every read fails
        ctx = browser.new_context()
        page, h = ctx.new_page(), {"Origin": s["base"]}
        r = page.request.post(s["base"] + "/api/auth/setup", data=ADMIN, headers=h)
        assert r.ok, r.text()
        h["X-CSRF-Token"] = next(c["value"] for c in ctx.cookies() if c["name"] == "gac_csrf")
        r = page.request.post(s["base"] + "/api/phone/start", data={"batch_label": "Fair"}, headers=h)
        page.goto(r.json()["url"])
        page.set_input_files("#fFront", os.path.join(CARDS, "card1_left.jpg"))
        page.get_by_role("button", name="Send card").click()
        li = page.locator("#list li")
        expect(li).to_contain_text("not added", timeout=60000)
        with page.expect_response("**/retry") as again:
            li.get_by_role("button", name="Try again").click()
        assert again.value.status == 200
        expect(li.get_by_role("button", name="Try again")).to_be_visible(
            timeout=60000
        )  # it failed again: still offered
        ctx.close()
