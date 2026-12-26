"""Duplicates and the export page: the answer 'reject this copy' for a look-alike in another batch, the question about a shared
mailbox, sending one held card again, and a check that failed. Made-up cards only."""

import json, os, re
from playwright.sync_api import expect
from test_flows import card_json, scan, signed_in_admin, wait_card
from test_v045 import CLEAN, SYN, _db, _open, _scan_one, _set
from test_v046 import _reviewer, _shot


def _who(first, last, dom, n, **kw):
    return dict(
        CLEAN,
        first_name=first,
        last_name=last,
        emails=[f"{first.lower()}@{dom}"],
        website=dom,
        company=kw.pop("company", f"{last} Works"),
        phones=[{"type": "work", "number": f"(330) 555-09{n}"}],
        **kw,
    )


def _status(page, cid, want):
    for _ in range(25):
        if card_json(page, cid)["status"] == want:
            return
        page.wait_for_timeout(300)
    assert card_json(page, cid)["status"] == want


def test_same_person_in_another_batch_can_be_rejected_here(new_page, server):
    adm = signed_in_admin(new_page)
    a = _scan_one(adm, server, "s2_35_left_light_photo.jpg", "E2E dup theirs")
    rv = _reviewer(adm, new_page, user="rhea50")
    b = _scan_one(rv, server, "s2_36_center_light.jpg", "E2E dup mine")
    f = _who("Greta", "Fenn", "fenn-works.com", 71)
    _set(server, a, fields=f, status="approved")
    _set(server, b, fields=f)
    _open(rv, b)
    box = rv.locator("#rDupQ")
    expect(box).to_contain_text("Looks like 1 card in another batch")
    assert f"#{a}" not in box.inner_text()  # still only a count: whose card it is stays private
    expect(rv.locator("#rDupBox")).to_have_class("alert warn")  # an open question, not a note: it blocks Approve
    _shot(rv, "dup_other_batch")
    rv.locator("#bApprove").click()
    expect(rv.locator("#toast")).to_contain_text("Answer first")
    assert card_json(rv, b)["status"] == "pending"
    rv.get_by_role("button", name="Same person: reject this copy").click()
    # Reject asks its usual question
    rv.locator("#dlg[open]").get_by_role("button", name="Reject", exact=True).click()
    _status(rv, b, "rejected")
    assert card_json(adm, a)["status"] == "approved"


def test_shared_mailbox_is_asked_once_and_then_exported(new_page, server):
    page = signed_in_admin(new_page)
    a = _scan_one(page, server, "s2_37_right_light_photo.jpg", "E2E mailbox first")
    b = _scan_one(page, server, "s2_38_two-column_light.jpg", "E2E mailbox second")
    fa = _who("Hanna", "Reed", "reed-tools.com", 72, company="Reed Tools") | {"emails": ["office@reed-tools.com"]}
    fb = _who("", "", "reed-tools.com", 73, company="Reed Tools") | {
        "first_name": "Reed",
        "last_name": "Office",
        "emails": ["office@reed-tools.com"],
    }
    _set(server, a, fields=fa, status="approved", exported=True)
    _set(server, b, fields=fb, status="approved")
    c = _db(server)
    with c:  # the first batch is finished and put away: nothing lists it as a look-alike any more
        c.execute("UPDATE card_meta SET archived=1 WHERE card_id=?", (a,))
    c.close()
    page.goto("/ui#export")
    link = page.locator("#exDecide a")
    expect(link).to_have_text(f"#{b}", timeout=15000)
    link.click()
    line = page.locator("#rExported")
    expect(line).to_contain_text("but another name")
    expect(line).to_contain_text("If this is somebody else, press Different.")
    _shot(page, "dup_shared_mailbox")
    line.get_by_role("button", name="Different", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Marked different.")
    expect(line).to_be_hidden()
    page.goto("/ui#export")
    expect(page.locator("#exBigT")).to_have_text("row ready", timeout=15000)


def test_failed_check_stops_the_export_and_can_be_repeated(new_page, server):
    page = signed_in_admin(new_page)
    a = _scan_one(page, server, "s2_39_footer-row_light_photo.jpg", "E2E failed check")
    _set(server, a, fields=_who("Ivo", "Marsh", "marsh-works.com", 74), status="approved")
    page.goto("/ui#export")
    go = page.locator("#exGo")
    expect(go).to_be_enabled(timeout=15000)
    # 400: a 5xx is a console error, which no browser test may leave behind
    broken = lambda route: route.fulfill(
        status=400, content_type="application/json", body=json.dumps({"error": "The disk is <b>busy</b>."})
    )
    dlg = page.locator("#dlg[open]")
    for url in ("**/api/export/summary?*", "**/api/export/xlsx?preview=1*", "**/api/export/check?*"):
        page.route(url, broken)
        go.click()
        expect(dlg.get_by_role("heading")).to_have_text("The check before export failed")
        expect(dlg).to_contain_text("The disk is <b>busy</b>.")  # as text, never as HTML
        expect(dlg.get_by_role("button", name="Save", exact=True)).to_have_count(0)
        _shot(page, "export_check_failed")
        page.unroute(url)
        dlg.get_by_role("button", name="Try again").click()
        expect(dlg.get_by_role("heading")).to_have_text("Ready to save", timeout=15000)
        expect(dlg).to_contain_text("New contacts")
        dlg.get_by_role("button", name="Cancel").click()
        expect(dlg).to_have_count(0)
    assert not card_json(page, a).get("exported")


def test_admin_sends_one_held_card_again_not_all(new_page, server):
    page = signed_in_admin(new_page)
    scan(
        page,
        os.path.join(SYN, "s2_40_vertical_light.jpg"),
        os.path.join(SYN, "s2_41_logo-band_light_photo.jpg"),
        batch="E2E one again",
    )
    c = _db(server)
    a, b = sorted(r[0] for r in c.execute("SELECT id FROM cards ORDER BY id DESC LIMIT 2"))
    c.close()
    _set(server, a, fields=_who("Jonas", "Pell", "pell-works.com", 75), status="approved", exported=True)
    _set(server, b, fields=_who("Klara", "Quist", "quist-works.com", 76), status="approved", exported=True)
    c = _db(server)
    with c:
        c.execute("UPDATE card_meta SET reexport=1 WHERE card_id IN (?,?)", (a, b))
    c.close()
    page.goto("/ui#export")
    expect(page.locator("#exBigT")).to_have_text("Nothing new to import.", timeout=15000)
    page.locator("#exGo").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg.locator("#exIncChg")).to_be_visible()
    dlg.locator("#exIncList summary").click()
    dlg.locator(f'.exInc1[value="{a}"]').check()
    expect(dlg.locator("#exIncChg")).not_to_be_checked()
    _shot(page, "export_include_one")
    with page.expect_request(re.compile(r"/api/export/xlsx\?(?!preview)")) as rq, page.expect_download():
        dlg.get_by_role("button", name="Save", exact=True).click()
    assert f"include_ids={a}" in rq.value.url and "include_changed" not in rq.value.url
    expect(page.locator("#exDone")).to_contain_text("1 card exported")
    c = _db(server)
    ids = json.loads(c.execute("SELECT card_ids FROM exports ORDER BY id DESC LIMIT 1").fetchone()[0])
    c.close()
    assert ids == [a]


def test_archive_warns_and_the_batch_can_be_brought_back(new_page, server):
    page = signed_in_admin(new_page)
    a = _scan_one(page, server, "s2_42_left_light.jpg", "E2E put away")
    _set(server, a, fields=_who("Lars", "Rook", "rook-works.com", 77), status="approved")
    page.goto("/ui#queue?s=all")
    expect(page.locator("#qBody")).to_contain_text("Lars Rook", timeout=15000)
    expect(page.locator("#archBack")).to_be_hidden()
    page.locator("#archiveBatch").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg).to_contain_text("1 approved card not exported yet.")
    dlg.get_by_role("button", name="Archive batch").click()
    expect(page.locator("#toast")).to_contain_text("1 card archived.")
    page.locator("#fArch").check()
    row = page.locator("#archBack li").filter(has_text="E2E put away")
    expect(row).to_contain_text("1 card")
    _shot(page, "archived_batches")
    row.get_by_role("button", name="Bring back").click()
    expect(page.locator("#toast")).to_contain_text("1 card brought back")
    expect(row).to_have_count(0)
    assert not card_json(page, a)["archived"]


def _row(server, cid, **meta):
    c = _db(server)
    with c:
        for k, v in meta.items():
            c.execute(f"UPDATE card_meta SET {k}=? WHERE card_id=?", (v, cid))
    c.close()


def test_a_rejected_bad_scan_does_not_hold_up_the_good_one(new_page, server):
    page = signed_in_admin(new_page)
    scan(
        page,
        os.path.join(SYN, "s2_43_center_light_photo.jpg"),
        os.path.join(SYN, "s2_44_right_light.jpg"),
        os.path.join(SYN, "s2_45_two-column_light_photo.jpg"),
        batch="E2E rescan",
    )
    c = _db(server)
    bad, live, good = sorted(r[0] for r in c.execute("SELECT id FROM cards ORDER BY id DESC LIMIT 3"))
    c.close()
    f = _who("Mona", "Tarn", "tarn-works.com", 78)
    for i in (bad, live, good):
        _set(server, i, fields=f)
        _row(server, i, sha256="e2e-rescan")  # the same photo
    _set(server, bad, status="rejected")
    box = page.locator("#rDupQ")
    # a rejected and a live twin: Same goes to the live one, also from the Decision menu
    _open(page, good)
    expect(page.locator("#dSame")).to_have_attribute("aria-label", f"Same person: merge into #{live}")
    options = page.locator("#dDecide option").evaluate_all("xs => xs.map(x => x.value)")
    assert f"merge:{live}" in options and f"merge:{bad}" not in options
    page.locator("#bApprove").click()
    expect(page.locator("#toast")).to_contain_text("Answer Same or Different first")
    assert card_json(page, good)["status"] == "pending"
    # only the rejected one left: a hint, and Approve works
    _set(server, live, fields=_who("Olaf", "Unger", "unger-works.com", 79))
    _row(server, live, sha256="e2e-other")
    page.reload()
    wait_card(page, good)
    expect(box).to_contain_text(f"Looks like #{bad} (rejected)")
    expect(page.locator("#dSame")).to_have_count(0)
    expect(page.locator("#rDupBox")).to_have_class("dupdone small")
    _shot(page, "dup_rejected_scan")
    page.locator("#bApprove").click()
    _status(page, good, "approved")


def test_delete_message_names_the_card_that_lost_the_merged_details(new_page, server):
    page = signed_in_admin(new_page)
    scan(
        page,
        os.path.join(SYN, "s2_46_footer-row_light.jpg"),
        os.path.join(SYN, "s2_47_vertical_light_photo.jpg"),
        batch="E2E delete merged",
    )
    c = _db(server)
    a, b = sorted(r[0] for r in c.execute("SELECT id FROM cards ORDER BY id DESC LIMIT 2"))
    c.close()
    f = _who("Pia", "Vogt", "vogt-works.com", 80)
    _set(server, a, fields=f | {"emails": [], "phones": []})
    _set(server, b, fields=f)
    for i in (a, b):
        _row(server, i, sha256="e2e-merged")
    _open(page, b)
    page.locator("#dSame").click()
    page.locator("#dlg[open]").get_by_role("button", name="Merge", exact=True).click()
    _status(page, b, "rejected")
    _open(page, a)
    page.locator("#bApprove").click()
    expect(page.locator("#toast")).to_contain_text("no pending cards are left")  # the page has moved on by itself
    # the copy is a card of its own: deleting the other one leaves its photo and details here
    dlg = page.locator("#dlg[open]")
    _open(page, a)
    page.locator("#rMore > summary").click()
    page.locator("#bDelete").click()
    expect(dlg).to_contain_text(f"Copies of this card stay, with the photo and the details: #{b}.")
    _shot(page, "delete_copies")
    dlg.get_by_role("button", name="Cancel").click()
    page.locator("#rMore > summary").click()  # close the menu again
    _open(page, b)
    page.locator("#rMore > summary").click()
    page.locator("#bDelete").click()
    expect(dlg).to_contain_text("For removal requests")
    expect(dlg).not_to_contain_text("Copies of this card stay")
    dlg.get_by_role("button", name="Delete permanently").click()
    toast = page.locator("#toast")
    expect(toast).to_contain_text(f"Card #{b} deleted. The details it had given to #{a} are deleted there too.")
    expect(toast).to_contain_text(f"Back in pending: #{a}.")
    _open(page, a)
    assert card_json(page, a)["status"] == "pending" and not card_json(page, a)["card"]["fields"]["emails"]
