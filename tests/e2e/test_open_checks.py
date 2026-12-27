"""Bulk approve names the cards that still carry a Check, and the queue names the other batches with cards left. Made-up cards."""

import json, re, time
from playwright.sync_api import expect
from test_flows import ADMIN, answer_dialogs, card_json, signed_in_admin, wait_card
from test_v045 import _db, _set
from test_v046 import _reviewer, _shot


def _add(server, user, batch, n, first, **marks):
    """n pending cards of one batch, straight into the database (no photo to read); marks: {position: {column: value}}."""
    c, ids, now = _db(server), [], time.time()
    names = "Aldo Bess Cleo Dirk Elsa Finn Gwen Hugo".split()
    with c:
        uid, ini = c.execute("SELECT id, initials FROM users WHERE username=?", (user,)).fetchone()
        c.execute("UPDATE users SET must_change=0 WHERE id=?", (uid,))  # no password question after the reload
        c.execute("INSERT INTO batch_owners(batch,user_id,ts) VALUES(?,?,?)", (batch, uid, now))
        for i in range(n):
            more = dict(marks.get(f"c{i}", {}))
            dom = f"{names[i].lower()}-{batch}.example"
            f = dict(
                first_name=names[i], last_name=f"{first}{'abcdefgh'[i]}", company=f"{names[i]} {first}", title="Owner"
            )
            f |= dict(emails=[f"{names[i].lower()}@{dom}"], website=dom, address="", social=[])
            f |= dict(
                phones=[{"type": "work", "number": f"(330) 555-{(uid * 100 + ord(batch[-1]) * 10 + i) % 10000:04d}"}]
            )
            f |= more.pop("person", {})
            f["confidence"] = more.pop("confidence", {})
            cid = c.execute(
                "INSERT INTO cards(created,status,engine,raw_text,fields,image,note) VALUES(?,'pending','test','',?,'','')",
                (now, json.dumps(f)),
            ).lastrowid
            meta = {
                "card_id": cid,
                "batch": batch,
                "batch_label": batch.title(),
                "sha256": f"{batch}{i}",
                "archived": 0,
            } | more
            c.execute(
                f"INSERT INTO card_meta({','.join(meta)}) VALUES({','.join('?' * len(meta))})", list(meta.values())
            )
            c.execute("INSERT INTO card_history(card_id,ts,reviewer,action) VALUES(?,?,?,'scanned')", (cid, now, ini))
            ids.append(cid)
    c.close()
    return ids


def test_jump_to_flagged_fields_and_edit_only_one(new_page, server):
    page = signed_in_admin(new_page)
    hints = {
        "needs_review": ["title", "emails", "phones", "department"],
        "department": "Operations",
        "phone_note": "extension",
        "website": "",
        "boxes": {"emails.0": [0.2, 0.3, 0.35, 0.04], "department": [0.4, 0.5, 0.25, 0.04]},
    }
    (cid,) = _add(server, ADMIN["username"], "jump-checks", 1, "Brook", c0={"person": hints})
    page.goto(f"/ui#review/{cid}")
    wait_card(page, cid)
    expect(page.locator("#x_phone_note")).to_have_count(0)
    summary = page.locator("#rRisk")
    expect(summary).to_contain_text("Check the extension")

    def jump(label):
        return summary.get_by_role("button", name="Go to " + label, exact=True)

    jump("Phone").click()
    expect(page.locator("#phones")).to_be_focused()
    jump("Website").click()
    expect(page.locator("#website")).to_be_focused()
    jump("Department").click()
    expect(page.locator("#x_department")).to_be_focused()
    expect(page.locator("#rImg")).to_have_attribute("data-zoom", "department")
    jump("Job title").click()
    expect(page.locator("#rDirty")).to_be_hidden()
    page.locator("#title").fill("Manager")
    expect(jump("Job title")).to_have_count(0)
    jump("Email").press("Enter")
    expect(page.locator("#emails")).to_be_focused()
    expect(page.locator("#rImg")).to_have_attribute("data-zoom", "emails.0")
    expect(page.locator("#title")).to_have_value("Manager")
    expect(page.locator("#rDirty")).to_be_visible()
    expect(jump("Website")).to_be_visible()
    assert card_json(page, cid)["status"] == "pending"


def _approve_selected(page):
    page.locator("#selAll").check()
    page.locator("#bulkApprove").click()
    dlg = page.locator("#dlg[open]")
    expect(dlg).to_be_visible()
    return dlg


def test_bulk_approve_says_what_is_left_to_check_and_all_done_is_true(new_page, server):
    adm = signed_in_admin(new_page)
    page = _reviewer(adm, new_page, user="rae24")
    _add(server, "rae24", "after-hours", 2, "Hourly")
    time.sleep(1.1)  # the newest batch is the one the queue opens on
    low = {"confidence": {"emails": 0.5}}
    ids = _add(
        server,
        "rae24",
        "breakfast",
        6,
        "Break",
        c1=low | {"ai_status": "failed"},
        c4={"field_sources": json.dumps({"phones": "ai"}), "ai_status": "checked"},
    )
    page.goto("/ui#queue")
    page.reload()
    expect(page.locator("#qBody tr")).to_have_count(6)
    expect(page.locator(f'#qBody tr[data-id="{ids[1]}"]')).to_contain_text("AI check failed")
    expect(page.get_by_text("AI check failed")).to_have_count(1)
    other = page.locator("#qOther")
    expect(other).to_have_text("2 more to review in your other batches: After-Hours (2).")

    dlg = _approve_selected(page)
    expect(dlg).to_contain_text("2 cards have something to check (1 filled by the AI).")
    dlg.get_by_text("Show 2").click()
    expect(dlg.locator("details[open] li")).to_have_text([f"#{ids[4]}: Phone", f"#{ids[1]}: Email"])
    expect(dlg.get_by_role("button", name="Approve 6", exact=True)).to_be_visible()
    _shot(page, "bulk_open_checks")
    dlg.get_by_role("button", name="Approve the other 4", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Done: 4 cards approved.")
    expect(page.locator("#qBody tr")).to_have_count(2)  # just the cards with something to check
    assert [card_json(page, i)["status"] for i in ids] == ["approved", "pending"] + ["approved"] * 2 + [
        "pending",
        "approved",
    ]

    dlg = _approve_selected(page)  # all of them carry a Check: still allowed
    dlg.get_by_role("button", name="Approve 2", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Done: 2 cards approved.")
    empty, badge = page.locator("#qEmpty"), page.locator("#pendingBadge")
    expect(empty).to_contain_text("This batch is done:")
    expect(other).to_contain_text("2 more to review in your other batches")
    expect(badge).to_have_text("2")
    expect(badge).to_have_attribute("title", "2 to review in your other batches")
    _shot(page, "queue_other_batches")

    other.get_by_role("link", name="After-Hours").click()
    expect(page.locator("#qBody tr")).to_have_count(2)
    expect(other).to_be_hidden()
    dlg = _approve_selected(page)
    expect(dlg).not_to_contain_text("something to check")
    dlg.get_by_role("button", name=re.compile("^Approve 2$")).click()
    expect(empty).to_contain_text("All done:")
    expect(other).to_be_hidden()
    expect(badge).to_be_hidden()

    page.goto(f"/ui#review/{ids[4]}")  # approved in bulk: the card the export points to still shows what to check
    wait_card(page, ids[4])
    expect(page.locator("#fields .f.low")).to_have_count(1)
    expect(page.locator("#fields .f.low")).to_contain_text("Phone")
    expect(page.locator("#legend")).to_be_visible()


def test_the_last_card_of_a_batch_approved_singly(new_page, server):
    adm = signed_in_admin(new_page)
    page = _reviewer(adm, new_page, user="ray24")
    _add(server, "ray24", "older-day", 3, "Older")
    time.sleep(1.1)
    linda = {"person": dict(first_name="Linda", last_name="Park", emails=["linda@akronriverfront.com"])}
    (cid,) = _add(server, "ray24", "latest-day", 1, "Latest", c0=linda)
    page.goto("/ui#queue")
    page.reload()
    page.locator(f'#qBody a[href="#review/{cid}"]').click()
    wait_card(page, cid)
    page.locator("#bApprove").click()
    answer_dialogs(page, timeout=1500)
    expect(page.locator("#toast")).to_contain_text("This batch is done: no pending cards are left in Latest-Day.")
    expect(page.locator("#toast")).to_contain_text("3 more to review in your other batches.")
    said = [h["text"] for h in card_json(page, cid)["history"]]
    assert "approved without an MC Trade choice (may already be in MC Trade)" in said, said


def test_bulk_approve_keeps_lookalikes_checks_and_mc_trade_contacts_apart(new_page, server):
    page = signed_in_admin(new_page)
    twin = {"person": dict(first_name="Orla", last_name="Twinning", emails=["orla@twinning.example"])}
    (old,) = _add(server, ADMIN["username"], "twin-old", 1, "Twin", c0=twin)
    _set(server, old, status="approved")
    time.sleep(1.1)
    sarah = {"person": dict(first_name="Sarah", last_name="Whitman", emails=["sarah.whitman@plcg.net"])}
    ids = _add(server, ADMIN["username"], "twin-new", 5, "Twin", c0=twin, c1={"confidence": {"title": 0.4}}, c2=sarah)
    page.goto("/ui#queue?s=pending&batch=twin-new")
    page.reload()
    expect(page.locator("#qBody tr")).to_have_count(5)
    dlg = _approve_selected(page)
    expect(dlg).to_contain_text("1 card has something to check.")
    expect(dlg).to_contain_text("1 card may be approved in another batch already.")
    expect(dlg).to_contain_text("1 card may already be in MC Trade. Approve adds it as new.")
    expect(dlg).to_contain_text(f"#{ids[2]}: Sarah Whitman (practice contacts)")
    _shot(page, "bulk_three_kinds")
    expect(dlg.get_by_role("button", name="Approve the other 3", exact=True)).to_be_visible()
    expect(dlg.get_by_role("button", name="Approve 5", exact=True)).to_be_visible()
    dlg.get_by_role("button", name="Approve 4, leave the look-alikes pending", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Done: 4 cards approved.")
    assert [card_json(page, i)["status"] for i in ids] == ["pending"] + ["approved"] * 4
