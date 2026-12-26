"""The MC Trade question on the card with a real contacts list: who it may be, what the file does with the card, "add as new"
as a person's choice, also on an approved card, and taking it back; and what a list that can't be read stops. Made-up people."""

import os

import pytest
from playwright.sync_api import expect
from test_flows import ADMIN, card_json, signed_in_admin, wait_card
from test_open_checks import _add, _approve_selected
from test_v045 import _db
from test_v046 import _shot

LIST = """ProfileId,OrgInd,OrgName,FirstName,LastName,MainRelatedProfileName,Email,WorkPhone,Inactive
501,FALSE,,Bob,Stone,Acme Widgets,info@acmewidgets.example,330-555-0301,FALSE
503,FALSE,,Ann,Vale,Vale Co,ann@valeco.example,330-555-0303,FALSE
510,FALSE,,Robert,Kowalski,Lakeview Tool Co,robert.kowalski@lakeview.example,330-555-0101,FALSE
"""
TARA = dict(first_name="Tara", last_name="Quill", company="Acme Widgets", emails=["info@acmewidgets.example"])
ANN = dict(first_name="Ann", last_name="Vale", company="Vale Co", emails=["ann@valeco.example"])
BOB = dict(first_name="Bob", last_name="Kowalski", company="Lakeview Tool", emails=["bob@elsewhere.example"])


@pytest.fixture
def admin(new_page, server):
    """Signed in, with the real list loaded, and everything as before afterwards (the server is shared)."""
    page = signed_in_admin(new_page)
    page.goto("/ui#queue")

    def post(url, how="application/json", body=None):
        r = page.evaluate(
            """async ([url, body, csv]) => {
              const h = {"X-CSRF-Token": (document.cookie.match(/gac_csrf=([^;]+)/) || [])[1] || ""};
              let data = JSON.stringify(body || {});
              if (csv) { data = new FormData(); data.append("image", new File([csv], "list.csv")); }
              else h["Content-Type"] = "application/json";
              const r = await fetch(url, {method: "POST", headers: h, body: data});
              return [r.status, await r.text()];
            }""",
            [url, body, LIST if how == "csv" else None],
        )
        assert r[0] == 200, r

    v = page.request.get("/api/admin/mctrade-contacts").json()["version"]
    post(f"/api/admin/mctrade-contacts?expected_version={v}", "csv")
    page.updates = lambda on: post(
        "/api/admin/settings",
        body={"mctrade_updates_enabled": on, "_seen": page.request.get("/api/admin/settings").json()},
    )
    yield page
    c = _db(server)
    with c:  # the next test has the same people again
        c.execute("UPDATE card_meta SET archived=1 WHERE batch LIKE 'mct-%'")
    c.close()
    page.updates("0")
    v = page.request.get("/api/admin/mctrade-contacts").json()["version"]
    post(f"/api/admin/mctrade-contacts/remove?expected_version={v}")


def _open(page, cid):
    page.goto(f"/ui#review/{cid}")
    page.reload()
    expect(page.get_by_role("heading", name=f"Review card #{cid}")).to_be_visible()
    return page.locator("#rDupC")


def _decision(page, batch, cid):
    r = page.request.get(f"/api/export/xlsx?status=approved&batch={batch}&preview=1&view=1")
    return r.json()["decisions"][str(cid)]


def test_a_colleague_on_the_office_mailbox(admin, server):
    page = admin
    (cid,) = _add(server, ADMIN["username"], "mct-a", 1, "Mct", c0={"person": TARA})
    box = _open(page, cid)
    expect(box).to_contain_text("May already be in MC Trade: Bob Stone (same email")
    expect(box).to_contain_text("MC Trade #501")
    expect(box).to_contain_text("The card says Tara Quill.")
    expect(box).to_contain_text("The MC Trade file leaves this card out until you say who it is.")
    expect(box.get_by_role("button", name="Same person")).to_have_count(0)  # updates are off
    _shot(page, "mctrade_ask")
    page.locator("#bApprove").click()
    expect(page.locator("#toast")).to_contain_text("approved")
    assert card_json(page, cid)["status"] == "approved" and _decision(page, "mct-a", cid) == "review"

    box = _open(page, cid)  # approved: the same question is still there
    box.get_by_role("button", name="Somebody else: add as new").click()
    expect(box).to_contain_text("Decision: add as a new contact")
    expect(box).to_contain_text("It is added as new, marked Check.")
    _shot(page, "mctrade_new_by_choice")
    c = card_json(page, cid)
    assert c["status"] == "approved" and _decision(page, "mct-a", cid) == "new"
    assert "chose: add as new MC Trade contact" in [h["text"] for h in c["history"]]

    box.get_by_role("button", name="Change").click()
    box.get_by_role("button", name="Take the choice back").click()
    expect(box).to_contain_text("until you say who it is")
    assert _decision(page, "mct-a", cid) == "review"


def test_the_contact_itself_and_a_possible_one(admin, server):
    page = admin
    ids = _add(server, ADMIN["username"], "mct-b", 3, "Mct", c0={"person": ANN}, c1={"person": BOB})
    box = _open(page, ids[0])
    expect(box).to_contain_text("Already in MC Trade: Ann Vale (same email")
    expect(box).to_contain_text("The MC Trade file leaves this card out. For new details, update the contact")
    expect(box.get_by_role("button")).to_have_count(0)
    box = _open(page, ids[1])
    expect(box).to_contain_text("May already be in MC Trade: Robert Kowalski")
    expect(box).to_contain_text("Approve adds it as new, marked Check.")
    expect(box.get_by_role("button")).to_have_count(0)

    page.goto("/ui#queue?s=pending&batch=mct-b")
    page.reload()
    expect(page.locator("#qBody tr")).to_have_count(3)
    dlg = _approve_selected(page)
    expect(dlg).to_contain_text(
        "1 card may already be in MC Trade. The MC Trade file leaves it out until you say on the card who it is."
    )
    expect(dlg).to_contain_text("1 card may already be in MC Trade. Approve adds it as new.")
    _shot(page, "mctrade_bulk")
    dlg.get_by_role("button", name="Approve 3", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Done: 3 cards approved.")
    assert [_decision(page, "mct-b", i) for i in ids] == ["review", "new", "new"]


def test_updates_on_asks_at_approval_and_keeps_the_contact(admin, server):
    page = admin
    page.updates("1")
    marks = dict(c0={"person": TARA}, c1={"person": ANN}, c2={"person": BOB})
    tara, ann, bob = _add(server, ADMIN["username"], "mct-c", 3, "Mct", **marks)
    _open(page, tara)
    wait_card(page, tara)
    page.locator("#bApprove").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg).to_contain_text("The card says Tara Quill. In MC Trade:")
    expect(dlg.get_by_role("button", name="Same person")).to_have_count(0)  # Bob's profile is never overwritten
    _shot(page, "mctrade_dialog_other_name")
    dlg.get_by_role("button", name="Approve, decide later").click()
    expect(page.locator("#toast")).to_contain_text("approved")
    assert _decision(page, "mct-c", tara) == "review"

    _open(page, ann)
    wait_card(page, ann)
    page.locator("#bApprove").click()
    expect(dlg.get_by_role("button", name="Add as new contact")).to_have_count(0)  # it would be a duplicate
    dlg.get_by_role("button", name="Same person: update their contact").click()
    expect(page.locator("#toast")).to_contain_text("approved")
    assert _decision(page, "mct-c", ann) == "update"
    expect(_open(page, ann)).to_contain_text("Decision: update the existing contact")

    # she is this contact: "Change" doesn't offer "as new" either, the file would leave her out
    c = _db(server)
    with c:
        c.execute("UPDATE cards SET status='pending' WHERE id=?", (ann,))
    c.close()
    page.reload()
    wait_card(page, ann)
    page.locator("#cChange").click()
    expect(page.locator("#cUpd")).to_be_visible()
    expect(page.locator("#cNew")).to_have_count(0)

    # only a possible match: the file would add him as new, so there is no "decide later"
    _open(page, bob)
    wait_card(page, bob)
    page.locator("#bApprove").click()
    expect(dlg).to_contain_text("Robert Kowalski")
    expect(dlg.get_by_role("button")).to_have_text(["Add as new contact", "Cancel"])
    expect(dlg).to_contain_text("If you add it as new, it is marked Check in the MC Trade file.")
    dlg.get_by_role("button", name="Add as new contact").click()
    expect(page.locator("#toast")).to_contain_text("approved")
    assert _decision(page, "mct-c", bob) == "new"
    expect(_open(page, bob)).to_contain_text("Decision: add as a new contact")


def test_update_only_export_recovers_a_cancelled_save_without_a_second_export(admin, server):
    page = admin
    page.updates("1")
    (cid,) = _add(
        server,
        ADMIN["username"],
        "mct-updates",
        1,
        "Mct",
        c0={"person": ANN, "crm_action": "update_existing", "crm_seen": '["503"]'},
    )
    db = _db(server)
    with db:
        db.execute("UPDATE cards SET status='approved' WHERE id=?", (cid,))
    db.close()
    # The desktop user cancels the UPDATES file, then picks another name on retry.
    page.evaluate("""() => {
        let first = true;
        window.gacSaveBlob = async (_, name) => {
            if (name.startsWith("IMPORT-ME-UPDATES_")) {
                if (first) { first = false; return {name, cancelled: true}; }
                return {name, saved: "/saved/corrected.xlsx"};
            }
            return {name, saved: "/saved/" + name};
        };
    }""")
    page.goto("/ui#export")
    expect(page.locator("#exBatch")).to_have_value("mct-updates")
    expect(page.locator("#exSources")).to_contain_text("3 people in the contacts file")
    page.locator("#exGo").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg).to_contain_text("3 people in the contacts file")
    expect(dlg).to_contain_text("In the file: 1 row")
    before = page.request.get("/api/exports").json()
    dlg.get_by_role("button", name="Save", exact=True).click()
    result = page.locator("#exDone")
    expect(result).to_contain_text("cancelled")
    expect(result).to_contain_text("Nothing was sent to MC Trade")
    expect(result.locator("#exNext")).to_have_count(0)
    result.get_by_role("button", name="Retry Updates").click()
    expect(result.locator("#exNext")).to_contain_text("Skip the empty new contacts file")
    expect(result.locator("#exNext li b")).to_have_text(["/saved/corrected.xlsx"])
    expect(result).to_contain_text("without flags")
    expect(result).to_contain_text("3 people in the contacts file")
    assert len(page.request.get("/api/exports").json()) == len(before) + 1


def test_a_damaged_list_stops_only_the_mc_trade_file(admin, server):
    page = admin
    (cid,) = _add(server, ADMIN["username"], "mct-d", 1, "Mct")
    c = _db(server)
    with c:
        c.execute("UPDATE cards SET status='approved' WHERE id=?", (cid,))
    c.close()
    with open(os.path.join(server["data"], "mctrade_contacts.csv"), "w") as fh:
        fh.write("damaged")
    page.goto("/ui#export")
    page.reload()
    page.locator("#exBatch").select_option("mct-d")
    expect(page.locator("#exWhy")).to_contain_text("The MC Trade contacts file can't be read right now")
    expect(page.locator("#exGo")).to_be_disabled()
    page.locator("summary", has_text="Format").click()
    page.get_by_label("Spreadsheet (CSV)").check()
    expect(page.locator("#exGo")).to_be_enabled()
    expect(page.locator("#exWhy")).to_have_count(0)
    page.locator("#exGo").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg.get_by_role("heading")).to_have_text("Ready to save")
    expect(dlg).to_contain_text("Cards1")
    expect(dlg).not_to_contain_text("To check")
    with page.expect_download() as dl:
        dlg.get_by_role("button", name="Save").click()
    with open(dl.value.path(), encoding="utf-8-sig") as fh:
        assert "aldo@aldo-mct-d.example" in fh.read()

    page.goto("/ui#admin")  # and the damaged file can be deleted there
    page.get_by_role("button", name="Settings", exact=True).click()
    expect(page.locator("#sCrm")).to_contain_text("Can't be read")
    expect(page.locator("#sCrm")).not_to_contain_text("SAMPLE data")
    page.locator("#sCrmRemove").click()
    dlg.get_by_role("button", name="Remove and delete it").click()
    expect(page.locator("#sCrm")).to_contain_text("SAMPLE data")
    assert not os.path.exists(os.path.join(server["data"], "mctrade_contacts.csv"))
