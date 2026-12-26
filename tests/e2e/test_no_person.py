"""A card that names nobody in the browser: the tick empties the name, a typed name takes it off, the card is approved without a
person, and the Save dialog says why it is in no MC Trade file. Made-up shops only."""

import json

from playwright.sync_api import expect
from test_flows import card_json, signed_in_admin, wait_card
from test_open_checks import _add
from test_v046 import _reviewer, _shot

SHOP = {"first_name": "Rose", "last_name": "Garden", "company": "Rose Garden", "title": "Fine Chinese Dining"}
AI = {
    "ai_status": "suggested",
    "ai_detail": json.dumps({"finished": 1, "diff": {"last_name": {"from": "Garden", "to": "Gardener"}}}),
}


def test_a_shop_card_is_approved_without_a_person_and_left_out_of_the_import(new_page, server):
    page = _reviewer(signed_in_admin(new_page), new_page, user="rae40")
    shop, who = _add(server, "rae40", "shops-a", 2, "Shoproad", c0={"person": SHOP, **AI})
    page.goto(f"/ui#review/{shop}")
    page.reload()
    wait_card(page, shop)
    first, last, tick = page.locator("#first_name"), page.locator("#last_name"), page.locator("#no_person")
    dirty = page.locator("#rDirty")
    expect(tick).not_to_be_checked()

    # a tick by mistake: the name comes back, and nothing is unsaved
    tick.check()
    expect(first).to_have_value("")
    expect(last).to_have_value("")
    expect(dirty).to_contain_text("business only")
    tick.uncheck()
    expect(first).to_have_value("Rose")
    expect(dirty).to_be_hidden()
    # a typed name takes the tick off
    tick.check()
    first.fill("Dana")
    expect(tick).not_to_be_checked()
    # so does a name taken from an AI suggestion, which the page fills in itself
    tick.check()
    page.locator("#rMore > summary").click()
    page.locator('#rAI [data-aik="last_name"][data-aic="accept"]').click()
    expect(last).to_have_value("Gardener")
    expect(tick).not_to_be_checked()
    last.fill("")
    expect(page.locator("#rErr")).to_contain_text("tick Business only")

    tick.check()
    expect(page.locator("#rErr")).to_be_hidden()
    page.locator("#title").fill("")
    _shot(page, "business_only")
    page.locator("#bSave").click()
    expect(dirty).to_be_hidden()
    f = card_json(page, shop)["card"]["fields"]
    assert (f["first_name"], f["last_name"], f["title"], f["no_person"]) == ("", "", "", True)
    page.reload()
    wait_card(page, shop)
    expect(tick).to_be_checked()
    expect(dirty).to_be_hidden()
    for cid in (shop, who):  # approving goes on to the next card
        wait_card(page, cid)
        page.locator("#bApprove").click()
        expect(page.locator("#toast")).to_contain_text(f"#{cid} approved")
        page.wait_for_function(
            "id => fetch('/api/cards/' + id).then(r => r.json()).then(c => c.status === 'approved')", arg=cid
        )

    page.goto("/ui#export")
    page.locator("#exBatch").select_option("shops-a")
    go = page.locator("#exGo")
    expect(go).to_be_enabled(timeout=15000)
    go.click()
    dlg = page.locator("#dlg[open]")
    expect(dlg.locator("#exReady")).to_contain_text("Not in the file: 1 business only.")
    dlg.locator("details.more > summary").first.click()
    expect(dlg).to_contain_text("1 business only: no person to import (not in this file)")
    _shot(page, "business_only_export")
