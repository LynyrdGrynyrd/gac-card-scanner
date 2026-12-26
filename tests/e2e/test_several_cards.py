"""Several cards on one photo, as people see it: the Scan page lists the leftover as a card of its own, and the phone says
that a back photo was not used."""

import io, os, re, sys
from conftest import ADMIN, _free_port, serve
from playwright.sync_api import expect
from test_flows import signed_in_admin

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "r18"))
import gen_r18 as G
from PIL import Image


def photo(*cards):
    pg = Image.new("RGB", (2550, 1700), (252, 252, 250))
    for k, c in enumerate(cards):
        pg.paste(c, (150 + (k % 2) * 1200, 150 + (k // 2) * 760))
    b = io.BytesIO()
    pg.save(b, "JPEG", quality=92)
    return {"name": "sheet.jpg", "mimeType": "image/jpeg", "buffer": b.getvalue()}


def test_the_scan_page_lists_what_was_left_over(new_page, server):
    page = signed_in_admin(new_page)
    page.goto("/ui#upload")
    white = G.card(2).convert("L").point(lambda v: 20 if v < 60 else 255).convert("RGB")  # black print on white
    white.paste((252, 252, 250), (0, 0, 1050, 90))
    white = white.crop((10, 90, 1040, 590))  # no frame either: nothing to outline
    page.set_input_files("#fPhotos", photo(G.card(0), G.card(1), white))
    # a session that was not signed in in this tab is asked who is scanning
    page.get_by_role("dialog", name="Who is scanning?").get_by_role("button", name=re.compile("^Yes, I am")).click()
    expect(page.locator("body")).to_contain_text("3 cards found. Check that none is missing.", timeout=60000)
    expect(page.locator("#batchList li", has_text="(rest of the photo)")).to_have_count(1)


def test_the_phone_says_that_the_back_was_not_used(browser):
    with serve(
        PHONE_HOST="127.0.0.1", PHONE_PORT=str(_free_port()), OCR_TIMEOUT="0.01"
    ) as s:  # reading is not the point
        ctx = browser.new_context()
        page, h = ctx.new_page(), {"Origin": s["base"]}
        r = page.request.post(s["base"] + "/api/auth/setup", data=ADMIN, headers=h)
        assert r.ok, r.text()
        h["X-CSRF-Token"] = next(c["value"] for c in ctx.cookies() if c["name"] == "gac_csrf")
        r = page.request.post(s["base"] + "/api/phone/start", data={"batch_label": "Fair"}, headers=h)
        page.goto(r.json()["url"])
        page.set_input_files("#fFront", photo(G.card(4), G.card(5)))
        page.set_input_files("#fBack", photo(G.back_side(6)))
        for img in ("#pFront", "#pBack"):  # both photos are ready
            expect(page.locator(img)).to_have_attribute("src", re.compile("."))
        page.get_by_role("button", name="Send card").click()
        said = page.get_by_text("2 cards found. The back photo was not used: send a card with a back on its own.")
        expect(said).to_be_visible(timeout=60000)
        ctx.close()
