"""Duplicates and the MC Trade export (2026-12): a new person on a shared mailbox is not "already exported", a real repeat
stays held back whatever "Different" says, colleagues on one mailbox in one batch, a merge that keeps every field, the
settings in the sign-off, and including held cards one by one. Made-up people only."""

import csv, io, json
from test_app import mk, sent
from test_v048 import _appr


def _co(tag):
    """A company name of its own per batch ('dxa1' -> 'Alder Tools 1'), so no test meets another one's people."""
    w = dict(zip("abcghijklmtu", "Alder Birch Maple Gumtree Hazel Ivy Juniper Kapok Larch Mango Teak Umber".split()))
    return f"{w[tag[2]]} Tools {tag[3:]}".strip()


def _ph(n):
    return [{"type": "work", "number": f"330-555-{n:04d}"}]


def _names(r):
    """First names in the import file of an export answer (empty when no file was made)."""
    from openpyxl import load_workbook

    assert r.status_code == 200, r.text
    if "json" in r.headers["content-type"]:
        assert r.json()["nothing"], r.text
        return []
    wb = load_workbook(io.BytesIO(r.content))
    hdr, *rows = [[c.value for c in row] for row in wb.active.iter_rows()]
    wb.close()
    return sorted(x[hdr.index("IndFirstName")] for x in rows if any(x))


def _xlsx(cl, batch, **q):
    q = {"status": "approved_new", "batch": batch} | q
    return cl.get("/api/export/xlsx?" + "&".join(f"{k}={v}" for k, v in q.items()))


def _check(cl, batch):
    return cl.get(f"/api/export/check?status=approved_new&batch={batch}").json()


def _first_batch(ui, st, tag, mail, archived=False):
    """An earlier import file with three people; only Ann Lee is on the mailbox."""
    ids = [
        _appr(ui, st, tag, first_name="Ann", last_name="Lee", company=_co(tag), emails=[mail]),
        _appr(
            ui,
            st,
            tag,
            first_name="Vera",
            last_name="Moss",
            company="Moss " + _co(tag),
            emails=[f"vera@{tag}m.example.com"],
        ),
        _appr(
            ui,
            st,
            tag,
            first_name="Otto",
            last_name="Finch",
            company="Finch " + _co(tag),
            emails=[f"otto@{tag}f.example.com"],
        ),
    ]
    sent(ui, *ids)
    if archived:
        for i in ids:
            ui.set_meta(i, archived=1)
    return ids


# ---- a new person on a shared mailbox (info@ ...)
def test_new_person_on_a_shared_mailbox_is_exported(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    ann = _first_batch(ui, st, "dxa1", "info@dxa.example.com")[0]
    b = mk(ui, st, first_name="Boris", last_name="Kowal", company=_co("dxa1"), emails=["info@dxa.example.com"])
    ui.set_meta(b, batch="dxa2", batch_label="dxa2")
    d = rev.get(f"/api/cards/{b}").json()
    assert d["exported_elsewhere"] == []  # nobody says "this person will be left out": Boris was never exported
    r = rev.post(f"/api/cards/{b}", json={"keep_apart": "all"})
    assert r.status_code == 200, r.text
    r = rev.post(f"/api/cards/{b}", json={"status": "approved", "crm_action": "create_new"})
    assert r.status_code == 200, r.text
    ck = _check(rev, "dxa2")
    assert ck["rows"] == 1 and ck["held"] == 0 and ck["flagged"] == [b]  # in the file, and to check
    s = json.loads(_xlsx(adm, "dxa2", preview=1).headers["X-Summary"])
    assert s["repeat_ids"] == [] and s["to_check_ids"] == [b]
    txt = _xlsx(adm, "dxa2", preview=1, companion="extra.csv").content.decode("utf-8-sig")
    assert f"same email as #{ann}" in txt.lower() and "already exported" not in txt.lower()
    # the note never names a card of another batch to a reviewer
    rv = _xlsx(rev, "dxa2", preview=1, companion="readme.txt").text
    assert "Same email as 1 card in another batch" in rv and f"#{ann}" not in rv and "Ann" not in rv
    assert _names(_xlsx(adm, "dxa2")) == ["Boris"]


def test_new_person_on_a_shared_mailbox_when_the_earlier_batch_is_archived(env):
    """No look-alike question can be asked then (archived cards are in no list), so the card must not be held for one."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    _first_batch(ui, st, "dxb1", "office@dxb.example.com", archived=True)
    # an own address next to the printed office one, approved in bulk
    h = mk(
        ui,
        st,
        first_name="Hugh",
        last_name="Ives",
        company=_co("dxb1"),
        emails=["hugh@dxb.example.com", "office@dxb.example.com"],
    )
    ui.set_meta(h, batch="dxb2", batch_label="dxb2")
    r = rev.post("/api/cards-bulk", json={"ids": [h], "status": "approved"})
    assert r.status_code == 200 and r.json()["updated"] == [h], r.text
    assert _check(rev, "dxb2")["rows"] == 1
    assert _names(_xlsx(adm, "dxb2")) == ["Hugh"]


def test_a_real_repeat_is_held_back_whatever_different_says(env):
    """The same person scanned at a second event. For a look-alike in another batch 'Different' is what lets the card be
    approved, so it must not be read as 'put this person into MC Trade a second time'."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    for tag, mail, name, co in (
        ("dxc1", "ann@dxc.example.com", ("Ann", "Lee"), _co("dxc1")),  # same name, own address
        ("dxc3", "info@dxd.example.com", ("Ann", "Lee"), "Another Name Co"),  # same name on the shared mailbox
        ("dxc5", "ann@dxe.example.com", ("Anne", "Lee"), _co("dxc5")),  # one letter read differently
    ):
        ann = _first_batch(ui, st, tag, mail)[0]
        b2 = tag[:-1] + str(int(tag[-1]) + 1)
        b = mk(ui, st, first_name=name[0], last_name=name[1], company=co, emails=[mail])
        ui.set_meta(b, batch=b2, batch_label=b2)
        r = rev.post(f"/api/cards/{b}", json={"keep_apart": "all"})
        assert r.status_code == 200 and ann in ui._kept(ui.meta(b)), r.text
        x = rev.get(f"/api/cards/{b}").json()["exported_elsewhere"]
        assert len(x) == 1 and x[0]["ask"] is False, tag  # the page still says it: left out of the next file
        r = rev.post(f"/api/cards/{b}", json={"status": "approved", "crm_action": "create_new"})
        assert r.status_code == 200, r.text
        ck = _check(rev, b2)
        assert ck["rows"] == 0 and ck["held"] == 1, tag
        assert _names(_xlsx(adm, b2)) == [], tag


def test_same_photo_is_the_same_person_whatever_the_names_say(env):
    ui, st, adm = env["ui"], env["store"], env["adm"]
    ann = _first_batch(ui, st, "dxg1", "info@dxg.example.com")[0]
    b = _appr(ui, st, "dxg2", first_name="Tools", last_name="Sales", company="", emails=["info@dxg.example.com"])
    for i in (ann, b):
        ui.set_meta(i, sha256="dxg-photo")
    ui.set_meta(b, kept_apart=json.dumps([ann]), dup_resolution="keep_both")
    assert _check(adm, "dxg2")["rows"] == 0


def test_unclear_person_waits_for_an_answer_then_goes_with_a_note(env):
    """A personal address under another name: a misread name or somebody else. The card is not silently dropped as 'already
    exported' and not silently sent: it is 'to decide', and 'Different' answers it, also when the earlier batch is archived."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    for n, archived in ((1, False), (3, True)):
        t1, t2 = f"dxh{n}", f"dxh{n + 1}"
        ann = _first_batch(ui, st, t1, f"ann@dxh{n}.example.com", archived)[0]
        b = _appr(
            ui, st, t2, first_name="Milo", last_name="Brandt", company=_co(t1), emails=[f"ann@dxh{n}.example.com"]
        )
        ck = _check(rev, t2)
        assert ck["rows"] == 0 and ck["ready"]["outside"] == 1 and "1 to decide" in ck["why"], ck["why"]
        s = json.loads(_xlsx(adm, t2, preview=1).headers["X-Summary"])
        assert s["decisions"][str(b)] == "review" and s["repeat_ids"] == []
        # "Include all anyway" is about people sent before: this card stays out, and no file says it was put in
        txt = _xlsx(adm, t2, preview=1, include_changed=1, companion="extra.csv").content.decode("utf-8-sig")
        row = next(r for r in csv.DictReader(io.StringIO(txt)) if r["ScanCardID"] == str(b))
        assert row["InImportFile"] == "no" and "added twice" not in txt
        left = dict(_xlsx(adm, t2, preview=1, view=1).json()["left"])
        assert f"same email as #{ann}" in left[b] and "Different" in left[b]
        rep = rev.get(f"/api/export/dryrun?status=approved_new&batch={t2}").text  # a reviewer's report: a count
        assert "same email as 1 card in another batch" in rep and f"#{ann}" not in rep, rep
        # the approved card itself offers the answer, and says so without naming the other card to a reviewer
        x = rev.get(f"/api/cards/{b}").json()["exported_elsewhere"]
        assert len(x) == 1 and x[0]["ask"] is True and "card_id" not in x[0]
        r = rev.post(f"/api/cards/{b}", json={"keep_apart": "all"})
        assert r.status_code == 200 and ann in ui._kept(ui.meta(b)), r.text
        assert rev.get(f"/api/cards/{b}").json()["exported_elsewhere"] == []
        ck = _check(rev, t2)
        assert ck["rows"] == 1 and ck["flagged"] == [b]
        assert _names(_xlsx(adm, t2)) == ["Milo"]


def test_same_name_at_the_same_company_can_be_answered(env):
    """Two Ann Lees at one firm with different addresses: held as before, and 'Different' releases the second one."""
    ui, st, rev = env["ui"], env["store"], env["rev"]
    ann = _first_batch(ui, st, "dxi1", "ann@dxi.example.com")[0]
    b = _appr(
        ui, st, "dxi2", first_name="Ann", last_name="Lee", company=_co("dxi1"), emails=["ann.lee2@dxi.example.com"]
    )
    ck = _check(rev, "dxi2")
    assert ck["rows"] == 0 and ck["held"] == 1 and "already exported" in ck["why"]
    assert rev.post(f"/api/cards/{b}", json={"keep_apart": "all"}).status_code == 200
    assert ann in ui._kept(ui.meta(b))
    ck = _check(rev, "dxi2")
    assert ck["rows"] == 1 and ck["flagged"] == [b]


def test_every_earlier_export_of_a_mailbox_counts(env):
    """Boris went out after Ann on the same mailbox. His third scan is a repeat of his own export, not a stranger to Ann's."""
    ui, st, adm = env["ui"], env["store"], env["adm"]
    _first_batch(ui, st, "dxj1", "info@dxj.example.com")
    b = _appr(
        ui, st, "dxj2", first_name="Boris", last_name="Kowal", company=_co("dxj1"), emails=["info@dxj.example.com"]
    )
    assert _names(_xlsx(adm, "dxj2")) == ["Boris"]
    _appr(
        ui, st, "dxj3", first_name="Boris", last_name="Kowal", company="Junper Tools", emails=["info@dxj.example.com"]
    )
    ck = _check(adm, "dxj3")
    assert ck["rows"] == 0 and ck["held"] == 1, b


# ---- two colleagues on one mailbox in the same batch
def test_two_colleagues_on_one_mailbox_in_one_batch(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    a = _appr(ui, st, "dxk", first_name="Ann", last_name="Lee", company=_co("dxk"), emails=["info@dxk.example.com"])
    b = mk(ui, st, first_name="Boris", last_name="Kowal", company=_co("dxk"), emails=["info@dxk.example.com"])
    ui.set_meta(b, batch="dxk", batch_label="dxk")
    ap = {"status": "approved", "crm_action": "create_new"}
    r = rev.post(f"/api/cards/{b}", json=ap)
    assert r.status_code == 409 and r.json()["need"] == "resolve_duplicate"  # still asked
    r = rev.post(f"/api/cards/{b}", json=ap | {"keep_apart": [a]})
    assert r.status_code == 200, r.text
    assert _names(_xlsx(adm, "dxk")) == ["Ann", "Boris"]


def test_the_same_card_twice_in_one_batch_still_needs_merge_or_reject(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    for n, name in enumerate((("Ann", "Lee"), ("Anne", "Lee"), ("", ""))):
        t = f"dxl{n}"
        a = _appr(ui, st, t, first_name="Ann", last_name="Lee", company=_co(t), emails=[f"info@{t}.example.com"])
        b = mk(ui, st, first_name=name[0], last_name=name[1], company=_co(t), emails=[f"info@{t}.example.com"])
        ui.set_meta(b, batch=t, batch_label=t)
        r = rev.post(f"/api/cards/{b}", json={"keep_apart": [a]})
        assert r.status_code == 409 and r.json()["need"] == "true_duplicate", (name, r.text)
    # the same photo is certain whatever was read from it
    a = _appr(ui, st, "dxl9", first_name="Ann", last_name="Lee", company=_co("dxl9"), emails=["ann@dxl9.example.com"])
    b = mk(ui, st, first_name="Boris", last_name="Kowal", company="", emails=["b@dxl9b.example.com"])
    ui.set_meta(b, batch="dxl9", batch_label="dxl9", sha256="dxl9")
    ui.set_meta(a, sha256="dxl9")
    r = rev.post(f"/api/cards/{b}", json={"keep_apart": [a]})
    assert r.status_code == 409 and r.json()["need"] == "true_duplicate"


# ---- a merge keeps every field
def test_merge_keeps_every_field_or_notes_it(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    full = {
        "first_name": "Rosa",
        "last_name": "Cedar",
        "credentials": "PhD, PE",
        "title": "Director of Research",
        "company": "Cedar Labs",
        "department": "Research",
        "website": "cedarlabs.example.com",
        "address": "1 Main St, Akron, OH 44308",
        "other_address": "PO Box 77, Medina, OH 44256",
        "emails": ["rosa@cedarlabs.example.com"],
        "phones": _ph(9101),
        "social": ["@rosacedar"],
    }
    assert set(ui.TEXT_FIELDS) <= set(full)  # a new text field must be added here, and then survive the merge below
    for n, (have, want) in enumerate(
        (
            ({}, None),  # the kept card is empty there: the value moves over
            (
                {"credentials": "MBA", "other_address": "9 Lake Rd, Hudson, OH 44236"},
                "note",
            ),  # both have one: the other goes to the note
        )
    ):
        tag = f"dxm{n}"
        base = {k: ([] if isinstance(v, list) else "") for k, v in full.items()}
        t = mk(ui, st, **(base | {k: full[k] for k in ("first_name", "last_name", "emails")} | have))
        s = mk(ui, st, **full)
        for i in (t, s):
            ui.set_meta(i, batch=tag, batch_label=tag)
        pv = rev.post(f"/api/cards/{s}/merge-preview", json={"into": t}).json()
        shown = {x["field"]: x for x in pv["rows"]}
        assert {"credentials", "other_address"} <= set(shown), shown
        r = rev.post(f"/api/cards/{s}", json={"merge_into": t})
        assert r.status_code == 200, r.text
        c = st.get(t)
        for k in ui.TEXT_FIELDS:
            v = c["fields"].get(k) or ""
            assert full[k] in v or full[k] in (c.get("note") or ""), (n, k, v, c.get("note"))
        if want == "note":
            assert "PhD, PE" in c["note"] and shown["credentials"]["to_note"] is True
        assert c["fields"]["social"] == ["@rosacedar"] and c["fields"]["phones"] == full["phones"]


def test_merge_preview_says_when_a_value_is_not_carried_over(env):
    """'Nothing is lost' may only be said when it is true: a value that fails a check is not copied, so the preview shows it."""
    ui, st, rev = env["ui"], env["store"], env["rev"]
    t = mk(ui, st, first_name="Rosa", last_name="Cedar", company="Cedar Labs", website="", emails=["r@dxn.example.com"])
    s = mk(
        ui,
        st,
        first_name="Rosa",
        last_name="Cedar",
        company="Cedar Labs",
        website="wwwcedar",
        emails=["r@dxn.example.com"],
    )
    for i in (t, s):
        ui.set_meta(i, batch="dxn", batch_label="dxn")
    pv = rev.post(f"/api/cards/{s}/merge-preview", json={"into": t}).json()
    row = {x["field"]: x for x in pv["rows"]}["website"]
    assert row["keep"] == "none" and row["this"] == "wwwcedar"


# ---- the settings that shape the file are part of the sign-off and of the counts
def test_settings_are_part_of_the_sign_off_and_the_counts(env):
    from app import auth

    ui, st, adm = env["ui"], env["store"], env["adm"]
    _appr(ui, st, "dxs", first_name="Sia", last_name="Setting", company="Set Co", emails=["sia@dxs.example.com"])
    keep = {k: auth.get_setting(k) for k in ("mctrade_affcode", "phone_format", "mctrade_updates_enabled")}
    try:
        for k, v in (("mctrade_affcode", "OTHERGROUP"), ("phone_format", "e164"), ("mctrade_updates_enabled", "0")):
            seen = _check(adm, "dxs")["versions"]
            auth.set_setting(k, v)
            q = "&".join(f"seen_{x}={y}" for x, y in seen.items())
            r = adm.get(f"/api/export/xlsx?status=approved_new&batch=dxs&{q}")
            assert (
                r.status_code == 409 and r.json()["need"] == "stale_review" and r.json()["changed"] == ["settings"]
            ), k
            assert "export settings" in r.json()["error"]
        # an answer without the settings version is refused like any other missing one
        seen = _check(adm, "dxs")["versions"]
        q = "&".join(f"seen_{x}={y}" for x, y in seen.items() if x != "settings")
        assert adm.get(f"/api/export/xlsx?status=approved_new&batch=dxs&{q}").status_code == 428
    finally:
        for k, v in keep.items():
            auth.set_setting(k, v if v is not None else "")


def test_counts_follow_the_updates_switch_at_once(env, monkeypatch):
    """The Export page and the Save dialog said 'Ready to import: 1 row' while Save answered 'Nothing new to import'."""
    from app import auth, crm_source

    ui, st, adm = env["ui"], env["store"], env["adm"]
    a = _appr(ui, st, "dxw", first_name="Uma", last_name="Update", company="Up Co", emails=["uma@dxw.example.com"])
    ui.set_meta(a, crm_action="update_existing", crm_seen='["77"]')
    who = {"profile_id": "77", "first_name": "Uma", "last_name": "Update", "email": "uma@dxw.example.com"}
    rows = [who | {"phone": "", "organization": "Up Co"}]
    info = crm_source.info() | {"real": True, "source": "made-up contacts"}
    monkeypatch.setattr(crm_source, "info", lambda: info)
    monkeypatch.setattr(crm_source, "real", lambda: rows)
    keep = auth.get_setting("mctrade_updates_enabled")
    try:
        auth.set_setting("mctrade_updates_enabled", "1")
        assert _check(adm, "dxw")["rows"] == 1
        auth.set_setting("mctrade_updates_enabled", "0")
        assert _check(adm, "dxw")["rows"] == 0
        r = adm.get("/api/export/summary?status=approved_new&batch=dxw").json()
        assert r["rows"] == 0 and "1 to decide" in r["ready"]["text"]
    finally:
        auth.set_setting("mctrade_updates_enabled", keep)


# ---- including held cards one by one
def test_include_one_held_card_not_all(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    ids = _first_batch(ui, st, "dxt1", "ann@dxt.example.com")
    a2 = _appr(ui, st, "dxt2", first_name="Ann", last_name="Lee", company=_co("dxt1"), emails=["ann@dxt.example.com"])
    v2 = _appr(
        ui,
        st,
        "dxt2",
        first_name="Vera",
        last_name="Moss",
        company="Moss " + _co("dxt1"),
        emails=["vera@dxt1m.example.com"],
    )
    assert _check(adm, "dxt2")["held"] == 2
    s = json.loads(_xlsx(adm, "dxt2", preview=1, include_ids=a2).headers["X-Summary"])
    assert s["decisions"][str(a2)] == "new" and s["repeat_ids"] == [v2]
    rd = _xlsx(adm, "dxt2", preview=1, include_ids=a2, companion="readme.txt").text
    assert f"Check #{a2}: Already exported: may be added twice" in rd
    assert _xlsx(rev, "dxt2", preview=1, include_ids=a2).headers["X-Summary"] != json.dumps(s)  # admins only
    assert json.loads(_xlsx(rev, "dxt2", preview=1, include_ids=a2).headers["X-Summary"])["repeat_ids"] == sorted(
        [a2, v2]
    )
    # numbers that aren't card numbers are ignored, never a 500
    assert json.loads(_xlsx(adm, "dxt2", preview=1, include_ids="x,²,,99999999999999").headers["X-Summary"])[
        "repeat_ids"
    ]
    r = _xlsx(adm, "dxt2", include_ids=a2)
    assert _names(r) == ["Ann"]
    assert ids[1] not in json.loads(r.headers["X-Summary"])["in_file_ids"]


# ---- an exported card stays: also when it was moved back to Pending first
def test_exported_card_cannot_be_rejected_from_pending(env):
    ui, st, adm = env["ui"], env["store"], env["adm"]
    a = _appr(ui, st, "dxr", first_name="Rex", last_name="Stay", company="Stay Co", emails=["rex@dxr.example.com"])
    o = _appr(ui, st, "dxr", first_name="Rex", last_name="Stay", company="Stay Co", emails=["rex@dxr.example.com"])
    ui.set_meta(o, kept_apart=json.dumps([a]))
    sent(ui, a)
    assert adm.post(f"/api/cards/{a}", json={"status": "pending", "confirm_redecide": True}).status_code == 200
    r = adm.post(f"/api/cards/{a}", json={"status": "rejected"})
    assert r.status_code == 409 and r.json()["need"] == "exported_reject", r.text
    r = adm.post(f"/api/cards/{a}", json={"merge_into": o})
    assert r.status_code == 409 and r.json()["need"] == "exported_reject", r.text
    r = adm.post("/api/cards-bulk", json={"ids": [a], "status": "rejected"}).json()
    assert r["updated"] == [] and r["skipped"][0]["need"] == "exported_reject"
    assert st.get(a)["status"] == "pending"
    # a contacts list (CSV) is not MC Trade, and the page can tell the two apart
    assert adm.get(f"/api/cards/{a}").json()["exported"]


def test_csv_text_reader_sees_the_note(env):
    """The CSV's Check column holds the note for a released card, so the person importing sees it there too."""
    ui, st, adm = env["ui"], env["store"], env["adm"]
    ann = _first_batch(ui, st, "dxu1", "sales@dxu.example.com")[0]
    b = _appr(
        ui, st, "dxu2", first_name="Noor", last_name="Haddad", company=_co("dxu1"), emails=["sales@dxu.example.com"]
    )
    txt = _xlsx(adm, "dxu2", preview=1, companion="extra.csv").content.decode("utf-8-sig")
    row = next(r for r in csv.DictReader(io.StringIO(txt)) if r["ScanCardID"] == str(b))
    assert row["InImportFile"] == "yes" and f"Same email as #{ann}, exported" in row["Check"]


# ---- a rejected look-alike is a hint only: the good rescan of a card whose bad photo was rejected goes through
def _pair(ui, st, tag, **f):
    """Two scans of one card in one batch (same scanner, same photo)."""
    f = {"first_name": "Rhea", "last_name": "Scan", "company": "Scan Co", "emails": [f"rhea@{tag}.example.com"]} | f
    ids = [mk(ui, st, **f), mk(ui, st, **f)]
    for i in ids:
        ui.set_meta(i, batch=tag, batch_label=tag, sha256=tag + "-photo")
    return ids


def test_a_rejected_scan_is_never_the_card_to_merge_into(env):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    bad, good = _pair(ui, st, "dxaa")
    look = lambda: {x["card_id"]: x for x in rev.get(f"/api/cards/{good}").json()["dupes"]["queue"]}
    assert look()[bad]["can_same"]
    assert rev.post(f"/api/cards/{bad}", json={"status": "rejected"}).status_code == 200
    assert not look()[bad]["can_same"] and not look()[bad]["blocking"]
    r = rev.post(f"/api/cards/{good}", json={"merge_into": bad})  # it would leave both cards rejected
    assert r.status_code == 422 and r.json()["need"] == "merge_rejected", r.text
    assert f"#{bad} was rejected" in r.json()["error"] and st.get(good)["status"] == "pending"
    # with a live twin too, that one can still be merged into
    live = mk(ui, st, **{k: st.get(good)["fields"][k] for k in ("first_name", "last_name", "company", "emails")})
    ui.set_meta(live, batch="dxaa", batch_label="dxaa", sha256="dxaa-photo")
    assert look()[live]["can_same"] and not look()[bad]["can_same"]
    assert rev.post(f"/api/cards/{good}", json={"merge_into": live}).status_code == 200
    assert rev.post(f"/api/cards/{live}", json={"status": "approved"}).status_code == 200


# ---- bulk approve leaves rejected cards and merged copies alone
def test_bulk_approve_never_brings_back_rejected_cards_or_merged_copies(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    kept, copy_ = _pair(ui, st, "dxab")
    no = mk(ui, st, first_name="Nia", last_name="Nocontact", company="Nia Co", emails=["nia@dxab.example.com"])
    new = mk(ui, st, first_name="Pia", last_name="Pending", company="Pia Co", emails=["pia@dxab.example.com"])
    for i in (no, new):
        ui.set_meta(i, batch="dxab", batch_label="dxab")
    assert rev.post(f"/api/cards/{copy_}", json={"merge_into": kept}).status_code == 200
    r = rev.post(f"/api/cards/{no}", json={"status": "rejected", "note": "asked us not to be contacted"})
    assert r.status_code == 200
    body = {"ids": [kept, copy_, no, new], "status": "approved", "confirm_redecide": True}
    dry = adm.post("/api/cards-bulk", json=body | {"dry_run": True}).json()
    r = adm.post("/api/cards-bulk", json=body).json()
    assert dry["would_approve"] == r["updated"] == [kept, new]  # the button's number is what happens
    why = {x["id"]: x["why"] for x in r["skipped"]}
    assert "merged into another card" in why[copy_] and "was rejected" in why[no]
    assert [st.get(i)["status"] for i in (copy_, no)] == ["rejected"] * 2
    assert ui.meta(copy_)["dup_resolution"] == f"merged_into:{kept}"
    # one by one, on purpose, still works; a merged copy stays out of a bulk approve while it is only back in Pending
    for i in (copy_, no):
        assert rev.post(f"/api/cards/{i}", json={"status": "pending", "confirm_redecide": True}).status_code == 200
    r = adm.post("/api/cards-bulk", json={"ids": [copy_, no], "status": "approved"}).json()
    assert r["updated"] == [no] and [x["id"] for x in r["skipped"]] == [copy_]


# ---- delete on request of a card that was merged into another one
def _delete(adm, i):
    r = adm.post(f"/api/admin/cards/{i}/delete", json={"confirm": i})
    assert r.status_code == 200, r.text
    return r.json()


def _merge_pair(env, tag, kept, copy_):
    ui, st, rev = env["ui"], env["store"], env["rev"]
    a, b = _pair(ui, st, tag)
    st.update(a, fields=st.get(a)["fields"] | kept)
    st.update(b, fields=st.get(b)["fields"] | copy_)
    r = rev.post(f"/api/cards/{b}", json={"merge_into": a})
    assert r.status_code == 200, r.text
    return a, b


def test_deleting_a_merged_copy_says_and_checks_what_it_takes_from_the_kept_card(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    mail = "rhea@dxac.example.com"
    a, b = _merge_pair(env, "dxac", {"emails": [], "phones": []}, {})
    assert rev.post(f"/api/cards/{a}", json={"status": "approved"}).status_code == 200
    sent(ui, a)
    r = _delete(adm, b)
    assert r["merged_into"] == [a] and r["moved_to_pending"] == [a]
    c = adm.get(f"/api/cards/{a}").json()
    assert c["card"]["fields"]["emails"] == [] and c["status"] == "pending"  # nothing left to contact this person with
    assert ui.meta(a).get("reexport")  # the import file it was in says something else now
    texts = [h["text"] for h in c["history"]]
    row = next(t for t in texts if "removed" in t and "Email" in t)
    assert f"#{b}" in row and "Phone" in row
    assert mail not in json.dumps(ui.history(a))
    # a kept card with details of its own stays approved
    a, b = _merge_pair(env, "dxad", {}, {"emails": ["rhea.scan@dxad.example.com"]})
    assert rev.post(f"/api/cards/{a}", json={"status": "approved"}).status_code == 200
    r = _delete(adm, b)
    assert r["merged_into"] == [a] and r["moved_to_pending"] == [] and st.get(a)["status"] == "approved"
    assert st.get(a)["fields"]["emails"] == ["rhea@dxad.example.com"]


def test_deleting_a_copy_whose_merge_was_undone_leaves_the_other_card_alone(env):
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    num = [{"type": "work", "number": "330-555-0777"}]
    a, b = _merge_pair(env, "dxae", {"phones": []}, {"phones": num, "title": ""})
    assert rev.post("/api/undo", json={"batch": "dxae"}).status_code == 200
    assert st.get(a)["fields"]["phones"] == []
    f = st.get(a)["fields"] | {"phones": num}  # typed in by hand, from the paper card
    assert rev.post(f"/api/cards/{a}", json={"fields": f, "status": "approved", "keep_apart": "all"}).status_code in (
        200,
        409,
    )
    st.update(a, fields=f)
    n0 = len(ui.history(a))
    r = _delete(adm, b)
    assert r["merged_into"] == [] and r["merged_details_removed"] == 0
    assert st.get(a)["fields"]["phones"] == num and len(ui.history(a)) == n0


def test_details_an_undo_could_not_take_back_are_still_deleted(env):
    """The kept card's emails were edited after the merge, so Undo left them, the merged one included."""
    ui, st, adm, rev = env["ui"], env["store"], env["adm"], env["rev"]
    a, b = _merge_pair(env, "dxaf", {}, {"emails": ["rhea.private@dxaf.example.com"], "title": "Buyer"})
    f = st.get(a)["fields"]
    assert "rhea.private@dxaf.example.com" in f["emails"]
    act = ui.db().execute("SELECT id FROM actions ORDER BY id DESC LIMIT 1").fetchone()[0]
    f = f | {"emails": f["emails"] + ["rhea@new.example.com"]}
    assert rev.post(f"/api/cards/{a}", json={"fields": f}).status_code == 200
    r = rev.post("/api/undo", json={"id": act, "batch": "dxaf"})
    assert r.status_code == 200 and "emails" in r.json()["kept_later_changes"][str(a)], r.text
    assert _delete(adm, b)["merged_into"] == [a]
    assert st.get(a)["fields"]["emails"] == ["rhea@dxaf.example.com", "rhea@new.example.com"]


def test_deleting_a_copy_never_puts_an_email_back_twice(env):
    from app import privacy

    ui, st = env["ui"], env["store"]
    a = mk(ui, st, emails=["ann@dxag.example.com", "ann2@dxag.example.com"])
    with ui.db() as x:
        privacy._unmerge(
            x, a, {"emails": ["ann2@dxag.example.com"]}, 0, {"emails": ["ann@dxag.example.com", "am@dxag.example.com"]}
        )
    assert st.get(a)["fields"]["emails"] == ["am@dxag.example.com", "ann@dxag.example.com"]
