"""The extra reads are choices in the current review, never a second card or a save."""

import shutil
from pathlib import Path

from axe_playwright_python.sync_playwright import Axe
from conftest import ADMIN, ROOT
from playwright.sync_api import expect
from test_flows import card_json, signed_in_admin, wait_card
from test_open_checks import _add
from test_v045 import _db
from test_v046 import _shot


def test_compare_front_review_then_edit(new_page, server):
    page = signed_in_admin(new_page)
    first, second = _add(server, ADMIN["username"], "compare-front-ui", 2, "Pines")
    src = Path(ROOT) / "tests/cards/card1_left.jpg"
    filename = f"comparison{first}.jpg"
    shutil.copyfile(src, Path(server["data"]) / "uploads" / filename)
    db = _db(server)
    try:
        with db:
            db.execute("UPDATE cards SET image=? WHERE id=?", (filename, first))
    finally:
        db.close()
    page.route("**/api/reading-languages", lambda r: r.fulfill(json={"languages": ["jpn"]}))
    page.goto(f"/ui#review/{first}")
    wait_card(page, first)
    before = card_json(page, first)

    def answer(items, agreed=()):
        page.route(
            f"**/api/cards/{first}/compare",
            lambda r: r.fulfill(json={"suggestions": items, "agreed": agreed, "version": before["version"]}),
            times=1,
        )

    page.locator("#compareFront summary").click()
    go = page.locator("#compareGo")
    expect(go).to_be_disabled()
    page.locator("#compareFiles").set_input_files([src, src.with_name("card2_center.jpg")])
    expect(page.locator("#comparePreviews img")).to_have_count(2)
    expect(page.locator("#rDirty")).to_be_hidden()
    answer(
        [
            {
                "field": "title",
                "value": "Senior Director",
                "photos": [2, 3],
                "crops": [{"photo": 2, "box": [0.1, 0.3, 0.45, 0.08]}],
            }
        ]
    )
    go.click()
    expect(page.locator("#compareResults")).to_contain_text("Photos 2 and 3 agree")
    expect(page.locator("#title")).to_have_value("Owner")
    expect(page.locator("#compareResults canvas")).to_be_visible()
    _shot(page, "compare-views")
    # The main screen audit opens the panel without photos. Check the populated
    # panel too, including the proposed value and its source on the result card.
    for theme in ("dark", "light"):
        page.emulate_media(color_scheme=theme, reduced_motion="reduce")
        result = Axe().run(
            page,
            context="#compareFront",
            options={"runOnly": ["color-contrast"], "resultTypes": ["violations"]},
        )
        assert not result.response["violations"], (theme, result.response["violations"])
    page.locator("#title").fill("My edit")
    expect(page.locator("#compareResults button")).to_have_count(0)
    answer(
        [
            {"field": "company", "value": "Pines Inc", "photos": [2]},
            {"field": "emails", "value": "single@example.com", "photos": [3]},
        ],
        agreed=["company"],
    )
    go.click()
    expect(page.locator("#compareResults")).to_contain_text("Photo 2 only. The other photo supports the current value.")
    expect(page.locator("#compareResults")).to_contain_text("Photo 3 only. Check the original")
    page.locator("#compareMethod").select_option("alternatives")
    expect(page.locator("#comparePreviews img")).to_have_count(0)
    answer(
        [
            {
                "field": "emails",
                "value": "aldob@example.com",
                "box": [0.1, 0.3, 0.45, 0.08],
                "reason": "Check the spelling",
            }
        ]
    )
    go.click()
    expect(page.locator("#compareResults canvas")).to_be_visible()
    page.get_by_role("button", name="Use email", exact=True).click()
    expect(page.locator("#emails")).to_have_value("aldob@example.com")
    expect(page.locator("#title")).to_have_value("My edit")
    expect(page.locator("#rDirty")).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#compareMethod").select_option("jpn")
    answer([{"field": "company", "value": "株式会社青葉", "source": "Japanese"}])
    go.click()
    expect(page.locator("#compareResults")).to_contain_text("株式会社青葉")
    page.locator("#compareFront").scroll_into_view_if_needed()
    _shot(page, "compare-japanese")
    assert page.locator("#compareFront").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    page.get_by_role("button", name="Use company", exact=True).click()
    expect(page.locator("#company")).to_have_value("株式会社青葉")
    assert card_json(page, first)["version"] == before["version"]
    page.locator("#bSave").click()
    expect(page.locator("#rDirty")).to_be_hidden()
    assert card_json(page, first)["card"]["fields"]["company"] == "株式会社青葉"
    page.evaluate("id=>location.hash='review/'+id", second)
    wait_card(page, second)
    expect(page.locator("#compareFront")).to_be_hidden()
    expect(page.locator("#compareResults")).to_be_empty()
