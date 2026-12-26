"""A blurred photo, as people see it: the phone says so while the card is still in the hand, and so does the review page."""

import io, os, re, sys
from conftest import ADMIN, _free_port, serve
from PIL import ImageFilter
from playwright.sync_api import expect

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "r18"))
import gen_r18 as G

LINE = "This photo looks blurred. Take it again if you still have the card."


def test_the_phone_and_the_review_page_say_that_a_photo_is_blurred(browser):
    b = io.BytesIO()
    G.card(2).filter(ImageFilter.GaussianBlur(5)).save(b, "JPEG", quality=92)
    with serve(PHONE_HOST="127.0.0.1", PHONE_PORT=str(_free_port())) as s:
        ctx = browser.new_context(viewport={"width": 390, "height": 800})
        page, h = ctx.new_page(), {"Origin": s["base"]}
        r = page.request.post(s["base"] + "/api/auth/setup", data=ADMIN, headers=h)
        assert r.ok, r.text()
        h["X-CSRF-Token"] = next(c["value"] for c in ctx.cookies() if c["name"] == "gac_csrf")
        r = page.request.post(s["base"] + "/api/phone/start", data={"batch_label": "Fair"}, headers=h)
        page.goto(r.json()["url"])
        page.set_input_files("#fFront", {"name": "c.jpg", "mimeType": "image/jpeg", "buffer": b.getvalue()})
        expect(page.locator("#pFront")).to_have_attribute("src", re.compile("."))
        page.get_by_role("button", name="Send card").click()
        row = page.locator("#list li")
        expect(row).to_contain_text(LINE, timeout=60000)
        expect(row).to_contain_text("✓ in review queue")
        # on a line of its own, and the page did not get wider than the phone
        assert row.locator("p").bounding_box()["y"] > row.locator("span").first.bounding_box()["y"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        cid = page.request.get(s["base"] + "/api/cards").json()[0]["id"]
        page.goto(f"{s['base']}/ui#review/{cid}")
        expect(page.locator("#rRisk")).to_contain_text(LINE, timeout=20000)
        ctx.close()
